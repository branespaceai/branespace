-- Bounded canonical OAuth lookups and an atomic, rebuildable selection pointer.
ALTER TABLE events ADD COLUMN oauth_slot_digest TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published', 'kernel.connection_authorization.oauth.client_registration.retired', 'kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared') AND json_type(payload_json, '$.slot_digest')='text' AND length(json_extract(payload_json, '$.slot_digest'))<=71 THEN json_extract(payload_json, '$.slot_digest') END) VIRTUAL;

CREATE INDEX oauth_slot_head_idx ON events (oauth_slot_digest, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_registration_id TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published') AND json_type(payload_json, '$.registration_id')='text' AND length(json_extract(payload_json, '$.registration_id'))<=36 THEN json_extract(payload_json, '$.registration_id') END) VIRTUAL;

CREATE INDEX oauth_registration_lookup_idx ON events (oauth_registration_id, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_selection_id TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published') AND json_type(payload_json, '$.selection_id')='text' AND length(json_extract(payload_json, '$.selection_id'))<=36 THEN json_extract(payload_json, '$.selection_id') END) VIRTUAL;

CREATE INDEX oauth_selection_lookup_idx ON events (oauth_selection_id, sequence DESC);

ALTER TABLE events ADD COLUMN remote_source_id TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated', 'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted') AND json_type(payload_json, '$.source_brane_id')='text' AND length(json_extract(payload_json, '$.source_brane_id'))<=36 THEN json_extract(payload_json, '$.source_brane_id') END) VIRTUAL;

CREATE INDEX oauth_source_head_idx ON events (remote_source_id, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_connection_id TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection.created', 'kernel.connection.updated', 'kernel.connection.disabled', 'kernel.connection.deleted') AND json_type(payload_json, '$.connection_id')='text' AND length(json_extract(payload_json, '$.connection_id'))<=512 THEN json_extract(payload_json, '$.connection_id') END) VIRTUAL;

CREATE INDEX oauth_connection_head_idx ON events (oauth_connection_id, sequence DESC);

CREATE TABLE external_authorization_registration_selection_slots (
    slot_digest TEXT COLLATE BINARY PRIMARY KEY,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    selection_id TEXT,
    record_digest TEXT,
    last_event_id TEXT NOT NULL REFERENCES events(id),
    CHECK ((selection_id IS NULL AND record_digest IS NULL)
        OR (selection_id IS NOT NULL AND record_digest IS NOT NULL))
);

INSERT INTO external_authorization_registration_selection_slots
    (slot_digest, revision, selection_id, record_digest, last_event_id)
SELECT oauth_slot_digest, json_extract(payload_json, '$.expected_slot_revision') + 1,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN oauth_selection_id END,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN json_extract(payload_json, '$.record_digest') END,
    id
FROM (
    SELECT events.*, ROW_NUMBER() OVER (
        PARTITION BY oauth_slot_digest ORDER BY sequence DESC
    ) AS slot_position
    FROM events
    WHERE event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared')
        AND oauth_slot_digest IS NOT NULL
) latest WHERE slot_position=1;

