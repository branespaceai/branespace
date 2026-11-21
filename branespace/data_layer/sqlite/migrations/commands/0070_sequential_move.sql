-- Append the next Move of a running Run or advance the caller's current Move.
CREATE VIEW sequential_move_commands (command) AS SELECT NULL WHERE 0;
CREATE TRIGGER sequential_move_command INSTEAD OF INSERT ON sequential_move_commands
BEGIN
    INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
    SELECT NEW.command->>'$.move_id', r.id, NEW.command->>'$.ordinal',
           NEW.command->>'$.move_type', 'pending', NEW.command->>'$.move_payload'
    FROM runs r WHERE NEW.command->>'$.prior'='pending' AND r.state='running'
      AND r.id=NEW.command->>'$.run_id' AND r.job_id=NEW.command->>'$.job_id'
      AND NEW.command->>'$.ordinal'=(SELECT COALESCE(MAX(sequence),0)+1 FROM moves WHERE run_id=r.id);
    SELECT CASE WHEN changes()<>(NEW.command->>'$.prior'='pending')
                THEN RAISE(ABORT,'Move allocation changed') END;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.command,'$.events') WHERE NEW.command->>'$.prior'='pending' AND key=0;

    UPDATE moves SET state=NEW.command->>'$.target', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE id=NEW.command->>'$.move_id' AND run_id=NEW.command->>'$.run_id'
      AND sequence=NEW.command->>'$.ordinal' AND state=NEW.command->>'$.prior'
      AND EXISTS (SELECT 1 FROM runs WHERE id=moves.run_id AND job_id=NEW.command->>'$.job_id' AND state='running');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Move transition changed') END;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.command,'$.events') WHERE key=(NEW.command->>'$.prior'='pending');
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Move event changed') END;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.command,'$.events') WHERE NEW.command->>'$.prior'='pending' AND key>1 ORDER BY key;
END;
