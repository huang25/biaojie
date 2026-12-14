-- Run in the annotation database and application schema after the existing base,
-- storage and inference tables have been installed. Safe to repeat.
BEGIN;

CREATE TABLE IF NOT EXISTS portal_storage_profiles (
    fingerprint VARCHAR(64) PRIMARY KEY,
    storage_id INTEGER NOT NULL UNIQUE REFERENCES storage_configs(id)
);

CREATE TABLE IF NOT EXISTS portal_identities (
    enterprise_id VARCHAR(80) NOT NULL,
    actor_id VARCHAR(80) NOT NULL,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    PRIMARY KEY (enterprise_id, actor_id)
);

CREATE TABLE IF NOT EXISTS portal_projects (
    id VARCHAR(36) PRIMARY KEY,
    enterprise_id VARCHAR(80) NOT NULL,
    project_id INTEGER NOT NULL UNIQUE REFERENCES projects(id),
    storage_id INTEGER NOT NULL REFERENCES storage_configs(id),
    prefix VARCHAR(900) NOT NULL,
    request_digest VARCHAR(64) NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_portal_projects_enterprise_id ON portal_projects (enterprise_id);

CREATE TABLE IF NOT EXISTS portal_trial_keys (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    key_id INTEGER NOT NULL UNIQUE REFERENCES inference_keys(id)
);

COMMIT;
