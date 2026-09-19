-- Rebuildable registration-slot acceleration. Canonical records live in events.
CREATE TABLE external_authorization_registration_slots (
    slot_digest TEXT PRIMARY KEY,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    registration_id TEXT,
    record_digest TEXT,
    last_event_id TEXT NOT NULL REFERENCES events(id),
    CHECK ((registration_id IS NULL AND record_digest IS NULL)
        OR (registration_id IS NOT NULL AND record_digest IS NOT NULL))
);
