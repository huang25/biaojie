-- Execute with psql -v ON_ERROR_STOP=1 -q on the Python schema; redirect stdout to a protected CSV.
BEGIN READ ONLY;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM portal_projects old
        LEFT JOIN projects p ON p.id = old.project_id
        LEFT JOIN portal_identities actor ON actor.user_id = p.owner_id
            AND actor.enterprise_id = old.enterprise_id
        WHERE p.id IS NULL OR actor.actor_id IS NULL
           OR actor.actor_id !~ '^[A-Za-z0-9_-]{1,80}$'
           OR old.enterprise_id !~ '^[A-Za-z0-9_-]{1,80}$'
    ) THEN
        RAISE EXCEPTION 'Existing portal projects have missing or invalid owners; resolve before import';
    END IF;
END $$;

COPY (
    SELECT old.project_id, old.enterprise_id, actor.actor_id AS user_id
    FROM portal_projects old
    JOIN projects p ON p.id = old.project_id
    JOIN portal_identities actor ON actor.user_id = p.owner_id AND actor.enterprise_id = old.enterprise_id
    ORDER BY old.project_id
) TO STDOUT WITH (FORMAT CSV, HEADER TRUE);

COMMIT;
