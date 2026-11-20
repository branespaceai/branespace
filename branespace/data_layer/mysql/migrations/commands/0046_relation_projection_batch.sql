-- Writes only the caller's existing tables, inside the caller's transaction.
CREATE PROCEDURE core_project_relations(IN entries JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    DECLARE event_count INT;
    DECLARE member_count INT;
    IF entries IS NULL OR CAST(JSON_TYPE(entries) AS BINARY) <> _binary'ARRAY' OR JSON_LENGTH(entries) NOT BETWEEN 1 AND 100 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid relation projection batch';
    END IF;
    SELECT SUM(r.has_event), SUM(JSON_LENGTH(JSON_EXTRACT(entries, CONCAT('$[', r.ord-1, '].participants'))))
      INTO event_count, member_count
    FROM JSON_TABLE(entries, '$[*]' COLUMNS (ord FOR ORDINALITY, has_event INT EXISTS PATH '$.event_payload')) AS r;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT r.event_id,'kernel.relation.created',r.actor,'kernel.relations',r.event_payload
    FROM JSON_TABLE(entries, '$[*]' COLUMNS (
        ord FOR ORDINALITY, event_id LONGTEXT PATH '$.source_event_id' ERROR ON EMPTY,
        actor LONGTEXT PATH '$.actor', event_payload LONGTEXT PATH '$.event_payload'
    )) AS r WHERE r.event_payload IS NOT NULL ORDER BY r.ord;
    IF ROW_COUNT() <> event_count THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete relation events';
    END IF;
    INSERT INTO relations (id,relation_type,source_event_id,weight,schema_version)
    SELECT r.id,r.relation_type,r.source_event_id,r.weight,r.schema_version
    FROM JSON_TABLE(entries, '$[*]' COLUMNS (
        ord FOR ORDINALITY, id LONGTEXT PATH '$.id' ERROR ON EMPTY,
        relation_type LONGTEXT PATH '$.relation_type' ERROR ON EMPTY,
        source_event_id LONGTEXT PATH '$.source_event_id' ERROR ON EMPTY,
        weight DOUBLE PATH '$.weight' ERROR ON EMPTY, schema_version BIGINT PATH '$.schema_version' ERROR ON EMPTY
    )) AS r ORDER BY r.ord;
    IF ROW_COUNT() <> JSON_LENGTH(entries) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete relation headers';
    END IF;
    INSERT INTO relation_participants (relation_id,position,role,target_type,target_id)
    SELECT r.id,r.pos,r.participant_role,r.target_type,r.target_id
    FROM JSON_TABLE(entries, '$[*]' COLUMNS (
        ord FOR ORDINALITY, id LONGTEXT PATH '$.id' ERROR ON EMPTY,
        NESTED PATH '$.participants[*]' COLUMNS (
            pos BIGINT PATH '$.position' ERROR ON EMPTY, participant_role LONGTEXT PATH '$.role' ERROR ON EMPTY,
            target_type LONGTEXT PATH '$.target_type' ERROR ON EMPTY, target_id LONGTEXT PATH '$.target_id' ERROR ON EMPTY
        )
    )) AS r ORDER BY r.ord,r.pos;
    IF ROW_COUNT() <> member_count THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete relation participants';
    END IF;
END
/
