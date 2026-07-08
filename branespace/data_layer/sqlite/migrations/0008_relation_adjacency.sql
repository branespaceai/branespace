CREATE TABLE relation_adjacency (
    anchor_target_type TEXT NOT NULL CHECK (
        anchor_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    anchor_target_id TEXT NOT NULL CHECK (
        length(trim(anchor_target_id)) > 0
        AND anchor_target_id = trim(anchor_target_id)
    ),
    relation_type TEXT NOT NULL CHECK (
        length(trim(relation_type)) > 0
        AND relation_type = trim(relation_type)
    ),
    source_event_sequence INTEGER NOT NULL CHECK (source_event_sequence > 0),
    relation_id TEXT NOT NULL CHECK (
        length(trim(relation_id)) > 0
        AND relation_id = trim(relation_id)
    ),
    peer_role TEXT NOT NULL CHECK (length(trim(peer_role)) > 0 AND peer_role = trim(peer_role)),
    peer_target_type TEXT NOT NULL CHECK (
        peer_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    peer_target_id TEXT NOT NULL CHECK (
        length(trim(peer_target_id)) > 0
        AND peer_target_id = trim(peer_target_id)
    ),
    relation_created_at TEXT NOT NULL CHECK (
        length(trim(relation_created_at)) > 0
        AND relation_created_at = trim(relation_created_at)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    PRIMARY KEY (
        anchor_target_type,
        anchor_target_id,
        relation_type,
        source_event_sequence,
        relation_id,
        peer_role,
        peer_target_type,
        peer_target_id
    ),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

INSERT INTO relation_adjacency (
    anchor_target_type,
    anchor_target_id,
    relation_type,
    source_event_sequence,
    relation_id,
    peer_role,
    peer_target_type,
    peer_target_id,
    relation_created_at,
    source_event_id
)
SELECT
    anchor.target_type AS anchor_target_type,
    anchor.target_id AS anchor_target_id,
    relation.relation_type AS relation_type,
    event.sequence AS source_event_sequence,
    relation.id AS relation_id,
    peer.role AS peer_role,
    peer.target_type AS peer_target_type,
    peer.target_id AS peer_target_id,
    relation.created_at AS relation_created_at,
    relation.source_event_id AS source_event_id
FROM relations AS relation
JOIN events AS event
    ON event.id = relation.source_event_id
JOIN relation_participants AS anchor
    ON anchor.relation_id = relation.id
JOIN relation_participants AS peer
    ON peer.relation_id = relation.id
    AND peer.position <> anchor.position;

CREATE INDEX relation_adjacency_anchor_cursor_idx
ON relation_adjacency (
    anchor_target_type,
    anchor_target_id,
    relation_type,
    source_event_sequence,
    relation_id
);
