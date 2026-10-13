-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE external_authorization_registration_slots (
    slot_digest VARCHAR(71) PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>=1),
    registration_id VARCHAR(36),
    record_digest VARCHAR(71),
    last_event_id VARCHAR(36) NOT NULL,
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE UNIQUE INDEX authorization_registration_identity ON events ((CAST((CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.registration_id')) COLLATE utf8mb4_0900_bin) END END) END) AS CHAR(36))))
/
