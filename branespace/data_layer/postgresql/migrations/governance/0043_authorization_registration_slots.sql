-- Current registration pointers accelerate the canonical immutable event history.
CREATE TABLE external_authorization_registration_slots (
    slot_digest TEXT COLLATE "C" PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision >= 1),
    registration_id TEXT COLLATE "C",
    record_digest TEXT COLLATE "C",
    last_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
);

CREATE INDEX external_authorization_registration_lineage
    ON events(((payload_json::jsonb ->> 'slot_digest') COLLATE "C"), sequence)
    WHERE event_type IN (
        'kernel.connection_authorization.oauth.client_registration.published',
        'kernel.connection_authorization.oauth.client_registration.retired'
    );

CREATE UNIQUE INDEX external_authorization_registration_identity
    ON events(((payload_json::jsonb ->> 'registration_id') COLLATE "C"))
    WHERE event_type = 'kernel.connection_authorization.oauth.client_registration.published';
