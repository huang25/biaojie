-- Run in the annotation application's PostgreSQL schema before deploying the new API.
BEGIN;
CREATE TABLE IF NOT EXISTS portal_task_requests (
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    actor_id VARCHAR(80) NOT NULL,
    operation VARCHAR(16) NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    result_ids JSON NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (project_id, actor_id, operation, request_id)
);
COMMIT;
