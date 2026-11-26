-- The message rows and their exact content reference share one graph write.
CREATE VIEW message_graph_publications (facts,nodes,links,owners,brane_id,object_id,schema_id,size_bytes,body)
AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER publish_message_graph INSTEAD OF INSERT ON message_graph_publications
BEGIN
    INSERT INTO ordered_graph_commands (facts,nodes,links,owners)
        VALUES (NEW.facts,NEW.nodes,NEW.links,NEW.owners);
    INSERT INTO structured_content_objects (object_id,size_bytes,payload_text)
        SELECT NEW.object_id,NEW.size_bytes,NEW.body
        WHERE NOT EXISTS (SELECT 1 FROM structured_content_objects WHERE object_id=NEW.object_id);
    INSERT INTO structured_content_references (brane_id,object_id,schema_id)
        VALUES (NEW.brane_id,NEW.object_id,NEW.schema_id);
END;
