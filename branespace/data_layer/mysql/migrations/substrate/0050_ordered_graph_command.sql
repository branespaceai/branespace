CREATE PROCEDURE core_write_ordered_graph(IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    IF facts IS NULL OR JSON_LENGTH(facts) NOT BETWEEN 1 AND 32 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Invalid ordered graph';
    END IF;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT d.id,d.kind,d.actor,d.src,d.payload FROM JSON_TABLE(facts,'$[*]' COLUMNS (
        ord FOR ORDINALITY, id LONGTEXT PATH '$[0]' ERROR ON EMPTY, kind LONGTEXT PATH '$[1]' ERROR ON EMPTY,
        actor LONGTEXT PATH '$[2]', src LONGTEXT PATH '$[3]' ERROR ON EMPTY, payload LONGTEXT PATH '$[4]' ERROR ON EMPTY
    )) d ORDER BY d.ord;
    IF ROW_COUNT()<>JSON_LENGTH(facts) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete graph facts'; END IF;
    INSERT INTO branes (id,brane_type,source_event_id)
    SELECT d.id,d.kind,d.event_id FROM JSON_TABLE(nodes,'$[*]' COLUMNS (
        ord FOR ORDINALITY, id LONGTEXT PATH '$[0]', kind LONGTEXT PATH '$[1]', event_id LONGTEXT PATH '$[2]'
    )) d ORDER BY d.ord;
    IF ROW_COUNT()<>JSON_LENGTH(nodes) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete graph branes'; END IF;
    IF JSON_LENGTH(links)>0 THEN CALL core_project_relations(links); END IF;
    INSERT INTO resource_ownerships (resource_id,principal_id,private_space_id,ownership_relation_id,source_event_id)
    SELECT d.resource_id,d.principal_id,d.space_id,d.link_id,d.event_id FROM JSON_TABLE(owners,'$[*]' COLUMNS (
        ord FOR ORDINALITY, resource_id LONGTEXT PATH '$[0]', principal_id LONGTEXT PATH '$[1]',
        space_id LONGTEXT PATH '$[2]', link_id LONGTEXT PATH '$[3]', event_id LONGTEXT PATH '$[4]'
    )) d ORDER BY d.ord;
    IF ROW_COUNT()<>JSON_LENGTH(owners) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Incomplete graph ownership'; END IF;
END
/
