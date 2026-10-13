-- Current registration pointer, reconciled against immutable event history.
CREATE TABLE external_authorization_registration_slots (
    slot_digest VARCHAR2(71 BYTE) PRIMARY KEY,
    revision NUMBER(19) NOT NULL CHECK (revision>=1),
    registration_id VARCHAR2(36 BYTE),
    record_digest VARCHAR2(71 BYTE),
    last_event_id VARCHAR2(36 BYTE) NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
)
/
CREATE UNIQUE INDEX authorization_registration_identity ON events (
    CASE WHEN event_type='kernel.connection_authorization.oauth.client_registration.published'
        THEN JSON_VALUE(payload_json, '$.registration_id.stringOnly()' RETURNING VARCHAR2(36)) END
)
/
