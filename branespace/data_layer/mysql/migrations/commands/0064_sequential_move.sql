CREATE PROCEDURE core_sequential_move(IN command_doc JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    DECLARE prior_state VARCHAR(32) DEFAULT JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior'));
    DECLARE target_state VARCHAR(32) DEFAULT JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target'));
    DECLARE wanted_run VARCHAR(36) DEFAULT JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id'));
    DECLARE wanted_job VARCHAR(36) DEFAULT JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id'));
    DECLARE wanted_move VARCHAR(36) DEFAULT JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_id'));
    DECLARE wanted_ordinal INT DEFAULT CAST(JSON_EXTRACT(command_doc,'$.ordinal') AS UNSIGNED);
    DECLARE lifecycle_event JSON;
    IF prior_state='pending' THEN
        INSERT INTO moves (id,run_id,sequence,move_type,state,payload_json)
        SELECT wanted_move,r.id,wanted_ordinal,JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_type')),
               'pending',JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_payload'))
        FROM runs r WHERE r.id=wanted_run AND r.job_id=wanted_job AND r.state='running'
          AND wanted_ordinal=(SELECT COALESCE(MAX(sequence),0)+1 FROM moves WHERE run_id=r.id);
        IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Move allocation changed'; END IF;
        SET lifecycle_event=JSON_EXTRACT(command_doc,'$.events[0]');
        INSERT INTO events (id,event_type,actor_id,source,payload_json)
        SELECT e.eid,e.kind,e.actor,e.source_name,e.payload_text FROM JSON_TABLE(lifecycle_event,'$'
            COLUMNS (eid LONGTEXT PATH '$[0]',kind LONGTEXT PATH '$[1]',actor LONGTEXT PATH '$[2]',
                     source_name LONGTEXT PATH '$[3]',payload_text LONGTEXT PATH '$[4]')) e;
    END IF;
    UPDATE moves SET state=target_state, updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z')
    WHERE id=wanted_move AND run_id=wanted_run AND sequence=wanted_ordinal AND state=prior_state
      AND EXISTS (SELECT 1 FROM runs WHERE id=wanted_run AND job_id=wanted_job AND state='running');
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Move transition changed'; END IF;
    SET lifecycle_event=JSON_EXTRACT(command_doc,IF(prior_state='pending','$.events[1]','$.events[0]'));
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT e.eid,e.kind,e.actor,e.source_name,e.payload_text FROM JSON_TABLE(lifecycle_event,'$'
        COLUMNS (eid LONGTEXT PATH '$[0]',kind LONGTEXT PATH '$[1]',actor LONGTEXT PATH '$[2]',
                 source_name LONGTEXT PATH '$[3]',payload_text LONGTEXT PATH '$[4]')) e;
    IF prior_state='pending' AND JSON_LENGTH(command_doc,'$.events')>2 THEN
        INSERT INTO events (id,event_type,actor_id,source,payload_json)
        SELECT e.eid,e.kind,e.actor,e.source_name,e.payload_text
        FROM JSON_TABLE(command_doc,'$.events[*]' COLUMNS (ord FOR ORDINALITY,
             eid LONGTEXT PATH '$[0]',kind LONGTEXT PATH '$[1]',actor LONGTEXT PATH '$[2]',
             source_name LONGTEXT PATH '$[3]',payload_text LONGTEXT PATH '$[4]')) e WHERE e.ord>2 ORDER BY e.ord;
    END IF;
END
/
