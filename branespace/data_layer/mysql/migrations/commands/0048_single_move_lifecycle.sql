-- The runtime login retains its original table privileges and transaction ownership.
CREATE PROCEDURE core_single_move(IN phase_name VARCHAR(12), IN command_doc JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    IF phase_name='allocate' THEN
        INSERT INTO jobs (id,job_type,job_type_key,state,payload_json) VALUES (JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id')),JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_type')),UNHEX(JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_type_key'))),'queued',JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_payload')));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    INSERT INTO runs (id,job_id,state) VALUES (JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id')),JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id')),'queued');
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    INSERT INTO moves (id,run_id,sequence,move_type,state,payload_json) VALUES (JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_id')),JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id')),1,JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_type')),'pending',JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_payload')));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    ELSE
        IF phase_name='start' THEN
            UPDATE jobs SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_job'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    UPDATE runs SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_run')) AND job_id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    UPDATE moves SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_move')) AND run_id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
        ELSEIF phase_name='finish' THEN
            UPDATE moves SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.move_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_move')) AND run_id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    UPDATE runs SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.run_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_run')) AND job_id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
    UPDATE jobs SET state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.target')), updated_at=CONCAT(REPLACE(CAST(UTC_TIMESTAMP(3) AS CHAR),' ','T'),'Z') WHERE id=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.job_id')) AND state=JSON_UNQUOTE(JSON_EXTRACT(command_doc,'$.prior_job'));
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle receipt changed'; END IF;
        ELSE
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Unknown runtime phase';
        END IF;
        INSERT INTO events (id,event_type,actor_id,source,payload_json)
        SELECT e.eid,e.kind,e.actor,e.source_name,e.payload_text
        FROM JSON_TABLE(command_doc, '$.events[*]' COLUMNS (ord FOR ORDINALITY,
            eid LONGTEXT PATH '$[0]',kind LONGTEXT PATH '$[1]',actor LONGTEXT PATH '$[2]',
            source_name LONGTEXT PATH '$[3]',payload_text LONGTEXT PATH '$[4]')) e ORDER BY e.ord;
        IF ROW_COUNT() <> IF(phase_name='start',6,3) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Runtime lifecycle events changed';
        END IF;
    END IF;
END
/
