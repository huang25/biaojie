-- Run against the Python application's schema, before starting the new API or workers.
BEGIN;

ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS portal_storage_prefix VARCHAR(900),
    ADD COLUMN IF NOT EXISTS portal_create_key VARCHAR(36),
    ADD COLUMN IF NOT EXISTS portal_create_digest VARCHAR(64),
    ADD COLUMN IF NOT EXISTS portal_updated_at TIMESTAMP WITHOUT TIME ZONE;

DO $$
BEGIN
    IF to_regclass('portal_projects') IS NOT NULL THEN
        IF EXISTS (
            SELECT 1 FROM portal_projects old
            JOIN projects p ON p.id = old.project_id
            WHERE p.default_storage_id IS DISTINCT FROM old.storage_id
               OR old.prefix IS NULL OR old.prefix = ''
               OR (p.portal_storage_prefix IS NOT NULL AND p.portal_storage_prefix <> old.prefix)
        ) THEN
            RAISE EXCEPTION 'Existing portal project storage differs from legacy binding';
        END IF;

        UPDATE projects p
        SET portal_storage_prefix = old.prefix,
            portal_create_key = old.id,
            portal_create_digest = old.request_digest,
            portal_updated_at = old.updated_at
        FROM portal_projects old
        WHERE p.id = old.project_id AND p.portal_storage_prefix IS NULL;
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_projects_portal_create_key ON projects (portal_create_key);

-- Fresh installations need these service-owned tables, but no legacy authorization tables.
CREATE TABLE IF NOT EXISTS portal_storage_profiles (
    fingerprint VARCHAR(64) PRIMARY KEY,
    storage_id INTEGER NOT NULL UNIQUE REFERENCES storage_configs(id)
);

CREATE TABLE IF NOT EXISTS portal_trial_keys (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    key_id INTEGER NOT NULL UNIQUE REFERENCES inference_keys(id)
);
COMMIT;
