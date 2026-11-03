-- Bounded canonical OAuth lookups and an atomic, rebuildable selection pointer.
ALTER TABLE events ADD COLUMN oauth_slot_digest TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published', 'kernel.connection_authorization.oauth.client_registration.retired', 'kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared') AND jsonb_typeof(payload_json::jsonb -> 'slot_digest')='string' AND length((payload_json::jsonb ->> 'slot_digest'))<=71 THEN (payload_json::jsonb ->> 'slot_digest') END) STORED;

CREATE INDEX oauth_slot_head_idx ON events (oauth_slot_digest, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_registration_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published') AND jsonb_typeof(payload_json::jsonb -> 'registration_id')='string' AND length((payload_json::jsonb ->> 'registration_id'))<=36 THEN (payload_json::jsonb ->> 'registration_id') END) STORED;

CREATE INDEX oauth_registration_lookup_idx ON events (oauth_registration_id, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_selection_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published') AND jsonb_typeof(payload_json::jsonb -> 'selection_id')='string' AND length((payload_json::jsonb ->> 'selection_id'))<=36 THEN (payload_json::jsonb ->> 'selection_id') END) STORED;

CREATE INDEX oauth_selection_lookup_idx ON events (oauth_selection_id, sequence DESC);

ALTER TABLE events ADD COLUMN remote_source_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated', 'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted') AND jsonb_typeof(payload_json::jsonb -> 'source_brane_id')='string' AND length((payload_json::jsonb ->> 'source_brane_id'))<=36 THEN (payload_json::jsonb ->> 'source_brane_id') END) STORED;

CREATE INDEX oauth_source_head_idx ON events (remote_source_id, sequence DESC);

ALTER TABLE events ADD COLUMN oauth_connection_id TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection.created', 'kernel.connection.updated', 'kernel.connection.disabled', 'kernel.connection.deleted') AND jsonb_typeof(payload_json::jsonb -> 'connection_id')='string' AND length((payload_json::jsonb ->> 'connection_id'))<=512 THEN (payload_json::jsonb ->> 'connection_id') END) STORED;

CREATE INDEX oauth_connection_head_idx ON events (oauth_connection_id, sequence DESC);

CREATE TABLE external_authorization_registration_selection_slots (
    slot_digest TEXT COLLATE "C" PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    selection_id TEXT COLLATE "C",
    record_digest TEXT COLLATE "C",
    last_event_id TEXT NOT NULL REFERENCES events(id),
    CHECK ((selection_id IS NULL AND record_digest IS NULL)
        OR (selection_id IS NOT NULL AND record_digest IS NOT NULL))
);

INSERT INTO external_authorization_registration_selection_slots
    (slot_digest, revision, selection_id, record_digest, last_event_id)
SELECT oauth_slot_digest, CAST((payload_json::jsonb ->> 'expected_slot_revision') AS BIGINT) + 1,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN oauth_selection_id END,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN (payload_json::jsonb ->> 'record_digest') END,
    id
FROM (
    SELECT events.*, ROW_NUMBER() OVER (
        PARTITION BY oauth_slot_digest ORDER BY sequence DESC
    ) AS slot_position
    FROM events
    WHERE event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared')
        AND oauth_slot_digest IS NOT NULL
) latest WHERE slot_position=1;

