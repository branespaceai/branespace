CREATE TABLE routing_profiles (
    profile_id TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    record_json TEXT NOT NULL CHECK (json_valid(record_json)),
    CHECK (json_extract(record_json, '$.profile_id') = profile_id),
    CHECK (json_extract(record_json, '$.revision') = revision),
    CHECK (json_extract(record_json, '$.status') = status)
);
CREATE INDEX routing_profile_events ON events(source, json_extract(payload_json, '$.profile_id'), sequence)
WHERE source = 'kernel.profile.routing_presets';
