-- Bounded canonical OAuth lookups and an atomic, rebuildable selection pointer.
ALTER TABLE events ADD oauth_slot_digest AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published', 'kernel.connection_authorization.oauth.client_registration.retired', 'kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared') AND DATALENGTH(JSON_VALUE(payload_json, '$.slot_digest'))<=142 THEN CONVERT(nvarchar(71),JSON_VALUE(payload_json, '$.slot_digest')) END) PERSISTED
/
CREATE INDEX oauth_slot_head_idx ON events (oauth_slot_digest, sequence DESC)
/
ALTER TABLE events ADD oauth_registration_id AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published') AND DATALENGTH(JSON_VALUE(payload_json, '$.registration_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.registration_id')) END) PERSISTED
/
CREATE INDEX oauth_registration_lookup_idx ON events (oauth_registration_id, sequence DESC)
/
ALTER TABLE events ADD oauth_selection_id AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published') AND DATALENGTH(JSON_VALUE(payload_json, '$.selection_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.selection_id')) END) PERSISTED
/
CREATE INDEX oauth_selection_lookup_idx ON events (oauth_selection_id, sequence DESC)
/
ALTER TABLE events ADD remote_source_id AS (CASE WHEN event_type IN ('kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated', 'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted') AND DATALENGTH(JSON_VALUE(payload_json, '$.source_brane_id'))<=72 THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json, '$.source_brane_id')) END) PERSISTED
/
CREATE INDEX oauth_source_head_idx ON events (remote_source_id, sequence DESC)
/
ALTER TABLE events ADD oauth_connection_id AS (CASE WHEN event_type IN ('kernel.connection.created', 'kernel.connection.updated', 'kernel.connection.disabled', 'kernel.connection.deleted') AND DATALENGTH(JSON_VALUE(payload_json, '$.connection_id'))<=1024 THEN CONVERT(nvarchar(512),JSON_VALUE(payload_json, '$.connection_id')) END) PERSISTED
/
CREATE INDEX oauth_connection_head_idx ON events (oauth_connection_id, sequence DESC)
/
CREATE TABLE external_authorization_registration_selection_slots (
    slot_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    selection_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    record_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK ((selection_id IS NULL AND record_digest IS NULL)
        OR (selection_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(last_event_id) <= 72)
)
/
INSERT INTO external_authorization_registration_selection_slots
    (slot_digest, revision, selection_id, record_digest, last_event_id)
SELECT oauth_slot_digest, CONVERT(bigint,JSON_VALUE(payload_json, '$.expected_slot_revision')) + 1,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN oauth_selection_id END,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN JSON_VALUE(payload_json, '$.record_digest') END,
    id
FROM (
    SELECT events.*, ROW_NUMBER() OVER (
        PARTITION BY oauth_slot_digest ORDER BY sequence DESC
    ) AS slot_position
    FROM events
    WHERE event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared')
        AND oauth_slot_digest IS NOT NULL
) latest WHERE slot_position=1
/
CREATE TRIGGER core_changed_776c61ef30dbf335 ON external_authorization_registration_selection_slots AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
