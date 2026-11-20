-- A bounded graph fragment joins the caller's transaction. No staging rows are stored.
CREATE VIEW ordered_graph_commands (facts, nodes, links, owners) AS SELECT NULL,NULL,NULL,NULL WHERE 0;
CREATE TRIGGER write_ordered_graph_command INSTEAD OF INSERT ON ordered_graph_commands BEGIN
    SELECT CASE WHEN json_array_length(NEW.facts) NOT BETWEEN 1 AND 32
        THEN RAISE(ABORT,'invalid ordered graph') END;
    INSERT INTO events (id,event_type,actor_id,source,payload_json)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.facts) ORDER BY key;
    SELECT CASE WHEN changes()<>json_array_length(NEW.facts) THEN RAISE(ABORT,'incomplete graph facts') END;
    INSERT INTO branes (id,brane_type,source_event_id)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]' FROM json_each(NEW.nodes) ORDER BY key;
    SELECT CASE WHEN changes()<>json_array_length(NEW.nodes) THEN RAISE(ABORT,'incomplete graph branes') END;
    INSERT INTO relation_projection_batches (entries) SELECT NEW.links WHERE json_array_length(NEW.links)>0;
    INSERT INTO resource_ownerships (resource_id,principal_id,private_space_id,ownership_relation_id,source_event_id)
    SELECT value->>'$[0]',value->>'$[1]',value->>'$[2]',value->>'$[3]',value->>'$[4]'
    FROM json_each(NEW.owners) ORDER BY key;
    SELECT CASE WHEN changes()<>json_array_length(NEW.owners) THEN RAISE(ABORT,'incomplete graph ownership') END;
END;
