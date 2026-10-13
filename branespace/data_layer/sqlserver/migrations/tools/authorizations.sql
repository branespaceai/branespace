CREATE TABLE external_authorization_registration_slots (
    slot_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision>=1),
    registration_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    record_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8,
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL)),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(last_event_id)<=72)
)
/
