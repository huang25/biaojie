"""Explicit, transactional v1-to-v2 storage binding migration.

Stop API and workers and back up the database before running python -m app.migrate.
The existing environment S3 configuration identifies the original object store.
"""

import argparse

from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from .config import Settings
from .models import Base, DatasetImage, ImportItem, Job, Project, StorageConfig, StorageGrant
from .storage_registry import CredentialCipher, legacy_config, register_models


VERSION = "v2_storage_bindings"


def migrate_database(settings=None):
    settings = settings or Settings()
    settings.validate()
    cipher = CredentialCipher(settings)
    register_models()
    engine = create_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            if engine.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            elif engine.dialect.name == "postgresql":
                connection.execute(text("SELECT pg_advisory_xact_lock(706203260)"))
            else:
                raise ValueError("Migration supports PostgreSQL and SQLite only")
            connection.execute(text(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version VARCHAR(100) PRIMARY KEY)"))
            if connection.scalar(text("SELECT version FROM schema_migrations WHERE version=:version"),
                                 {"version": VERSION}):
                return
            StorageConfig.__table__.create(connection, checkfirst=True)
            inspector = inspect(connection)
            for table, column in (("projects", "default_storage_id"), ("images", "storage_id"),
                                  ("jobs", "storage_id"), ("import_items", "storage_id")):
                if inspector.has_table(table) and column not in {col["name"] for col in inspector.get_columns(table)}:
                    connection.execute(text(
                        f"ALTER TABLE {table} ADD COLUMN {column} INTEGER REFERENCES storage_configs(id)"))
            if inspector.has_table("images"):
                old_unique = [item for item in inspect(connection).get_unique_constraints("images")
                              if set(item["column_names"]) == {"project_id", "storage_key"}]
                if old_unique and engine.dialect.name == "sqlite":
                    # SQLite cannot drop a UNIQUE constraint; preserve all image rows in one transaction.
                    original_columns = {col["name"] for col in inspect(connection).get_columns("images")}
                    ddl = str(CreateTable(DatasetImage.__table__).compile(connection))
                    connection.exec_driver_sql(ddl.replace("CREATE TABLE images", "CREATE TABLE images_v2", 1))
                    names = [column.name for column in DatasetImage.__table__.columns
                             if column.name in original_columns]
                    columns = ", ".join(f'"{name}"' for name in names)
                    connection.exec_driver_sql(f"INSERT INTO images_v2 ({columns}) SELECT {columns} FROM images")
                    connection.exec_driver_sql("DROP TABLE images")
                    connection.exec_driver_sql("ALTER TABLE images_v2 RENAME TO images")
                    for index in DatasetImage.__table__.indexes:
                        index.create(connection)
                elif old_unique:
                    quote = connection.dialect.identifier_preparer.quote
                    for constraint in old_unique:
                        connection.exec_driver_sql(
                            f"ALTER TABLE images DROP CONSTRAINT {quote(constraint['name'])}")
                    connection.exec_driver_sql(
                        "ALTER TABLE images ADD CONSTRAINT uq_images_storage_key "
                        "UNIQUE (project_id, storage_id, storage_key)")
            Base.metadata.create_all(connection)
            with Session(bind=connection) as db:
                legacy = legacy_config(db, settings, cipher)
                for project_id in db.scalars(select(Project.id)):
                    if not db.get(StorageGrant, (legacy.id, project_id)):
                        db.add(StorageGrant(storage_id=legacy.id, project_id=project_id))
                db.execute(update(Project).where(Project.default_storage_id.is_(None)).values(
                    default_storage_id=legacy.id))
                for model in (DatasetImage, ImportItem, Job):
                    db.execute(update(model).where(model.storage_id.is_(None)).values(storage_id=legacy.id))
                for job in db.scalars(select(Job)):
                    payload = dict(job.payload or {})
                    if "images" in payload:
                        payload["images"] = [
                            {**image, "storage_id": image.get("storage_id") or legacy.id}
                            for image in payload["images"]]
                        job.payload = payload
                db.flush()
            connection.execute(text("INSERT INTO schema_migrations(version) VALUES (:version)"), {"version": VERSION})
    finally:
        engine.dispose()


def migrate_inference(settings=None):
    from .inference import register_version
    from .inference_models import INFERENCE_TABLES, ModelVersion
    from .training_models import TrainingRun

    settings = settings or Settings()
    settings.validate()
    engine = create_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            if engine.dialect.name == "postgresql":
                connection.execute(text("SELECT pg_advisory_xact_lock(706203261)"))
            elif engine.dialect.name == "sqlite":
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                raise ValueError("Migration supports PostgreSQL and SQLite only")
            if not inspect(connection).has_table("training_runs"):
                raise ValueError("Existing training schema is required")
            Base.metadata.create_all(connection, tables=INFERENCE_TABLES)
            with Session(bind=connection) as db:
                existing = select(ModelVersion.training_run_id).where(ModelVersion.training_run_id == TrainingRun.id)
                runs = db.scalars(select(TrainingRun).where(
                    TrainingRun.status.in_(("exporting", "completed", "export_failed")),
                    ~existing.exists()).with_for_update().execution_options(yield_per=100))
                for run in runs:
                    register_version(db, run)
                db.flush()
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inference-only", action="store_true")
    if parser.parse_args().inference_only:
        migrate_inference()
        print("Additive model serving schema ready. Existing data and infrastructure preserved.")
    else:
        migrate_database()
        print("V2 storage migration complete. Existing credentials and later edits were preserved.")


if __name__ == "__main__":
    main()
