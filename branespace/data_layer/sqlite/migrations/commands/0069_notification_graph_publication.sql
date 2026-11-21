CREATE VIEW notification_graph_publications (
    facts,nodes,links,owners,event_id,notification_id,source_kind,source_id,source_key,source_scope,
    release_id,title,body,severity,evidence_json,recipient
) AS SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL WHERE 0;

CREATE TRIGGER write_notification_graph_publication INSTEAD OF INSERT ON notification_graph_publications
BEGIN
    INSERT INTO ordered_graph_commands(facts,nodes,links,owners) VALUES (NEW.facts,NEW.nodes,NEW.links,NEW.owners);
    INSERT INTO notification_publications (
        notification_id,source_kind,source_id,source_key,source_scope,release_id,
        title,body,severity,evidence_json,published_event_sequence,recipient
    ) VALUES (NEW.notification_id,NEW.source_kind,NEW.source_id,NEW.source_key,NEW.source_scope,NEW.release_id,
              NEW.title,NEW.body,NEW.severity,NEW.evidence_json,(SELECT sequence FROM events WHERE id=NEW.event_id),
              NEW.recipient);
END;
