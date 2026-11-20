-- A command view has no stored rows. Each invocation writes an already
-- validated relation set through the normal event, graph and projection tables.
CREATE VIEW relation_projection_batches (entries) AS SELECT NULL WHERE 0;

CREATE TRIGGER write_relation_projection_batch
INSTEAD OF INSERT ON relation_projection_batches
BEGIN
    SELECT CASE WHEN json_type(NEW.entries) != 'array'
        OR json_array_length(NEW.entries) NOT BETWEEN 1 AND 100
        THEN RAISE(ABORT, 'invalid relation projection batch') END;

    INSERT INTO events (id, event_type, actor_id, source, payload_json)
    SELECT item.value ->> '$.source_event_id', 'kernel.relation.created',
           item.value ->> '$.actor', 'kernel.relations', item.value ->> '$.event_payload'
    FROM json_each(NEW.entries) AS item
    WHERE json_type(item.value, '$.event_payload') = 'text'
    ORDER BY item.key;
    SELECT CASE WHEN changes() != (SELECT count(*) FROM json_each(NEW.entries)
        WHERE json_type(value, '$.event_payload') = 'text')
        THEN RAISE(ABORT, 'incomplete relation events') END;

    INSERT INTO relations (id, relation_type, source_event_id, weight, schema_version)
    SELECT value ->> '$.id', value ->> '$.relation_type', value ->> '$.source_event_id',
           value ->> '$.weight', value ->> '$.schema_version'
    FROM json_each(NEW.entries) ORDER BY key;
    SELECT CASE WHEN changes() != json_array_length(NEW.entries)
        THEN RAISE(ABORT, 'incomplete relation headers') END;

    INSERT INTO relation_participants (relation_id, position, role, target_type, target_id)
    SELECT item.value ->> '$.id', p.value ->> '$.position', p.value ->> '$.role',
           p.value ->> '$.target_type', p.value ->> '$.target_id'
    FROM json_each(NEW.entries) AS item, json_each(item.value, '$.participants') AS p
    ORDER BY item.key, p.key;
    SELECT CASE WHEN changes() != (SELECT sum(json_array_length(value, '$.participants'))
        FROM json_each(NEW.entries)) THEN RAISE(ABORT, 'incomplete relation participants') END;

    INSERT INTO relation_adjacency (anchor_target_type, anchor_target_id, relation_type,
        source_event_sequence, relation_id, peer_role, peer_target_type, peer_target_id,
        relation_created_at, source_event_id)
    SELECT a.target_type, a.target_id, r.relation_type, e.sequence, r.id,
           b.role, b.target_type, b.target_id, r.created_at, e.id
    FROM json_each(NEW.entries) AS item
    JOIN relations r ON r.id = item.value ->> '$.id'
    JOIN events e ON e.id = r.source_event_id
    JOIN relation_participants a ON a.relation_id = r.id
    JOIN relation_participants b ON b.relation_id = r.id AND b.position != a.position;
    SELECT CASE WHEN changes() != (SELECT sum(n * (n - 1)) FROM
        (SELECT json_array_length(value, '$.participants') AS n FROM json_each(NEW.entries)))
        THEN RAISE(ABORT, 'incomplete relation adjacency') END;
END;
