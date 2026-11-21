CREATE PROCEDURE core_publish_message_graph(IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON,
    IN message_key VARCHAR(512), IN body_key VARCHAR(64), IN body_schema VARCHAR(512),
    IN body_size BIGINT, IN body_text LONGTEXT)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_write_ordered_graph(facts,nodes,links,owners);
    INSERT INTO structured_content_objects (object_id,size_bytes,payload_text)
        SELECT body_key,body_size,body_text WHERE NOT EXISTS
        (SELECT 1 FROM structured_content_objects WHERE object_id=body_key);
    INSERT INTO structured_content_references (brane_id,object_id,schema_id)
        VALUES (message_key,body_key,body_schema);
END
/
