-- Execute a fixed runtime phase in its caller's transaction. The view stores no rows.
CREATE VIEW sequential_parent_commands (action,command) AS SELECT NULL,NULL WHERE 0;
CREATE TRIGGER sequential_parent_allocate INSTEAD OF INSERT ON sequential_parent_commands
WHEN NEW.action='allocate' BEGIN
    INSERT INTO jobs (id,job_type,state,payload_json) VALUES ((NEW.command ->> '$.job_id'),(NEW.command ->> '$.job_type'),'queued',(NEW.command ->> '$.job_payload'));
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'runtime lifecycle receipt changed') END;
    INSERT INTO runs (id,job_id,state) VALUES ((NEW.command ->> '$.run_id'),(NEW.command ->> '$.job_id'),'queued');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'runtime lifecycle receipt changed') END;
END;
CREATE TRIGGER sequential_parent_start INSTEAD OF INSERT ON sequential_parent_commands
WHEN NEW.action='start' BEGIN
    UPDATE jobs SET state=(NEW.command ->> '$.target'), updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=(NEW.command ->> '$.job_id') AND state=(NEW.command ->> '$.prior_job');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'runtime lifecycle receipt changed') END;
    UPDATE runs SET state=(NEW.command ->> '$.target'), updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=(NEW.command ->> '$.run_id') AND state=(NEW.command ->> '$.prior_run') AND job_id=(NEW.command ->> '$.job_id');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'runtime lifecycle receipt changed') END;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.command,'$.events') ORDER BY key;
    SELECT CASE WHEN changes()<>4 THEN RAISE(ABORT,'runtime lifecycle events changed') END;
END;
