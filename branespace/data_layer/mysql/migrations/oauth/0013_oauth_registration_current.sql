-- Bounded canonical OAuth lookups and an atomic, rebuildable selection pointer.
ALTER TABLE events ADD COLUMN oauth_slot_digest VARCHAR(71) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published', 'kernel.connection_authorization.oauth.client_registration.retired', 'kernel.connection_authorization.oauth.client_registration_selection.published', 'kernel.connection_authorization.oauth.client_registration_selection.cleared') AND JSON_TYPE(JSON_EXTRACT(payload_json, '$.slot_digest'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.slot_digest')))<=71 THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.slot_digest')) END) VIRTUAL
/
CREATE INDEX oauth_slot_head_idx ON events (oauth_slot_digest, sequence DESC)
/
ALTER TABLE events ADD COLUMN oauth_registration_id VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration.published') AND JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')))<=36 THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) END) VIRTUAL
/
CREATE INDEX oauth_registration_lookup_idx ON events (oauth_registration_id, sequence DESC)
/
ALTER TABLE events ADD COLUMN oauth_selection_id VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection_authorization.oauth.client_registration_selection.published') AND JSON_TYPE(JSON_EXTRACT(payload_json, '$.selection_id'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.selection_id')))<=36 THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.selection_id')) END) VIRTUAL
/
CREATE INDEX oauth_selection_lookup_idx ON events (oauth_selection_id, sequence DESC)
/
ALTER TABLE events ADD COLUMN remote_source_id VARCHAR(36) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated', 'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted') AND JSON_TYPE(JSON_EXTRACT(payload_json, '$.source_brane_id'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_brane_id')))<=36 THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.source_brane_id')) END) VIRTUAL
/
CREATE INDEX oauth_source_head_idx ON events (remote_source_id, sequence DESC)
/
ALTER TABLE events ADD COLUMN oauth_connection_id VARCHAR(512) COLLATE utf8mb4_0900_bin GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.connection.created', 'kernel.connection.updated', 'kernel.connection.disabled', 'kernel.connection.deleted') AND JSON_TYPE(JSON_EXTRACT(payload_json, '$.connection_id'))='STRING' AND CHAR_LENGTH(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')))<=512 THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.connection_id')) END) VIRTUAL
/
CREATE INDEX oauth_connection_head_idx ON events (oauth_connection_id, sequence DESC)
/
CREATE TABLE external_authorization_registration_selection_slots (
    slot_digest VARCHAR(71) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    selection_id VARCHAR(36),
    record_digest VARCHAR(71),
    last_event_id VARCHAR(36) NOT NULL,
    CHECK ((selection_id IS NULL AND record_digest IS NULL)
        OR (selection_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO external_authorization_registration_selection_slots
    (slot_digest, revision, selection_id, record_digest, last_event_id)
SELECT oauth_slot_digest, CAST(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.expected_slot_revision')) AS SIGNED) + 1,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN oauth_selection_id END,
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration_selection.published' THEN JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.record_digest')) END,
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
CREATE TRIGGER mysql_changed_7b298edea79c1ff7 BEFORE INSERT ON external_authorization_registration_selection_slots FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c52d68a03cc36657 BEFORE UPDATE ON external_authorization_registration_selection_slots FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_fb2fa1e76ce675d4 BEFORE DELETE ON external_authorization_registration_selection_slots FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
