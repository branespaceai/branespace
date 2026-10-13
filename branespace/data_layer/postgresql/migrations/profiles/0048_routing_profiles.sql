CREATE TABLE routing_profiles (
    profile_id TEXT COLLATE "C" PRIMARY KEY,
    revision TEXT COLLATE "C" NOT NULL,
    status TEXT COLLATE "C" NOT NULL CHECK (status IN ('active', 'deleted')),
    record_json TEXT NOT NULL CHECK (jsonb_typeof(record_json::jsonb) = 'object'),
    CHECK ((record_json::jsonb->>'profile_id') IS NOT NULL
        AND (record_json::jsonb->>'profile_id') COLLATE "C" = profile_id),
    CHECK ((record_json::jsonb->>'revision') IS NOT NULL
        AND (record_json::jsonb->>'revision') COLLATE "C" = revision),
    CHECK ((record_json::jsonb->>'status') IS NOT NULL
        AND (record_json::jsonb->>'status') COLLATE "C" = status)
);
CREATE INDEX routing_profile_events ON events (
    source, ((payload_json::jsonb->>'profile_id') COLLATE "C"), sequence
) WHERE source = 'kernel.profile.routing_presets';
