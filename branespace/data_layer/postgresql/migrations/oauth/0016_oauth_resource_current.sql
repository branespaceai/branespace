-- Bounded OAuth resource custody coordinates; canonical events remain authoritative.
-- Only explicit maintenance completes the initial projection; runtime advances its exact head.
ALTER TABLE events ADD COLUMN oauth_use_kind TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (payload_json::jsonb ? 'invocation_id' OR payload_json::jsonb ? 'authorization_binding_digest' OR payload_json::jsonb ? 'receipt_record' OR payload_json::jsonb ? 'receipt_digest'))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND payload_json::jsonb ? 'protected_resource_invocation' THEN 'capability' END) STORED;

ALTER TABLE events ADD COLUMN oauth_use_identity TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{operation_id}')='string' AND length((payload_json::jsonb #>> '{operation_id}') COLLATE "C")<=36 THEN (payload_json::jsonb #>> '{operation_id}') COLLATE "C" END) WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (payload_json::jsonb ? 'invocation_id' OR payload_json::jsonb ? 'authorization_binding_digest' OR payload_json::jsonb ? 'receipt_record' OR payload_json::jsonb ? 'receipt_digest'))) OR (event_type='kernel.capability.invocation.traced' AND payload_json::jsonb ? 'protected_resource_invocation') THEN (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{invocation_id}')='string' AND length((payload_json::jsonb #>> '{invocation_id}') COLLATE "C")<=36 THEN (payload_json::jsonb #>> '{invocation_id}') COLLATE "C" END) END) STORED;

ALTER TABLE events ADD COLUMN oauth_use_binding TEXT COLLATE "C" GENERATED ALWAYS AS (CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{record,authority_scope,authorization_binding_digest}')='string' AND length((payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C")<=71 THEN (payload_json::jsonb #>> '{record,authority_scope,authorization_binding_digest}') COLLATE "C" END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{record,approved_record,authorization_binding_digest}')='string' AND length((payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C")<=71 THEN (payload_json::jsonb #>> '{record,approved_record,authorization_binding_digest}') COLLATE "C" END) WHEN event_type='kernel.capability.invocation.traced' AND payload_json::jsonb ? 'protected_resource_invocation' AND (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{invocation_state}')='string' AND length((payload_json::jsonb #>> '{invocation_state}') COLLATE "C")<=32 THEN (payload_json::jsonb #>> '{invocation_state}') COLLATE "C" END)='reserved' THEN (CASE WHEN jsonb_typeof(payload_json::jsonb #> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}')='string' AND length((payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C")<=71 THEN (payload_json::jsonb #>> '{protected_resource_invocation,reservation,authority_scope,authorization_binding_digest}') COLLATE "C" END) END) STORED;

ALTER TABLE events ADD COLUMN oauth_use_present BIGINT GENERATED ALWAYS AS (CASE WHEN (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (payload_json::jsonb ? 'invocation_id' OR payload_json::jsonb ? 'authorization_binding_digest' OR payload_json::jsonb ? 'receipt_record' OR payload_json::jsonb ? 'receipt_digest'))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND payload_json::jsonb ? 'protected_resource_invocation' THEN 'capability' END) IS NOT NULL THEN 1 ELSE 0 END) STORED;

CREATE INDEX oauth_use_identity_idx ON events (oauth_use_kind,oauth_use_identity,sequence);

CREATE INDEX oauth_use_binding_idx ON events (oauth_use_binding,sequence);

CREATE INDEX oauth_use_tail_idx ON events (oauth_use_present,sequence);

CREATE TABLE oauth_resource_use_current (
    resource_kind TEXT COLLATE "C" NOT NULL CHECK (length(resource_kind)<=10),
    resource_id TEXT COLLATE "C" NOT NULL CHECK (length(resource_id)<=36),
    binding_digest TEXT COLLATE "C" NOT NULL CHECK (length(binding_digest)<=71),
    reservation_event_id TEXT COLLATE "C" NOT NULL CHECK (length(reservation_event_id)<=36),
    dispatch_event_id TEXT COLLATE "C" CHECK (length(dispatch_event_id)<=36),
    terminal_event_id TEXT COLLATE "C" CHECK (length(terminal_event_id)<=36),
    closure_event_id TEXT COLLATE "C" CHECK (length(closure_event_id)<=36),
    rejection_event_id TEXT COLLATE "C" CHECK (length(rejection_event_id)<=36),
    last_event_id TEXT COLLATE "C" NOT NULL CHECK (length(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    held_refresh BIGINT NOT NULL CHECK (held_refresh BETWEEN 0 AND 1),
    held_replacement BIGINT NOT NULL CHECK (held_replacement BETWEEN 0 AND 1),
    PRIMARY KEY (resource_kind,resource_id),
    FOREIGN KEY (reservation_event_id) REFERENCES events(id),
    FOREIGN KEY (dispatch_event_id) REFERENCES events(id),
    FOREIGN KEY (terminal_event_id) REFERENCES events(id),
    FOREIGN KEY (closure_event_id) REFERENCES events(id),
    FOREIGN KEY (rejection_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement<=held_refresh),
    CHECK (held_refresh=0 OR dispatch_event_id IS NOT NULL)
);

CREATE INDEX oauth_use_refresh_idx ON oauth_resource_use_current (binding_digest,held_refresh,resource_kind,resource_id);

CREATE INDEX oauth_use_replacement_idx ON oauth_resource_use_current (binding_digest,held_replacement,resource_kind,resource_id);

CREATE TABLE oauth_resource_use_bindings (
    binding_digest TEXT COLLATE "C" NOT NULL CHECK (length(binding_digest)<=71),
    first_event_id TEXT COLLATE "C" NOT NULL CHECK (length(first_event_id)<=36),
    last_event_id TEXT COLLATE "C" NOT NULL CHECK (length(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 1 AND 9223372036854775807),
    last_resource_kind TEXT COLLATE "C" NOT NULL CHECK (length(last_resource_kind)<=10),
    last_resource_id TEXT COLLATE "C" NOT NULL CHECK (length(last_resource_id)<=36),
    held_refresh_count BIGINT NOT NULL CHECK (held_refresh_count BETWEEN 0 AND 9223372036854775807),
    held_replacement_count BIGINT NOT NULL CHECK (held_replacement_count BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (binding_digest),
    FOREIGN KEY (first_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (last_resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement_count<=held_refresh_count)
);

CREATE TABLE oauth_resource_use_projection_state (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
);

INSERT INTO oauth_resource_use_projection_state (singleton,format_version,complete) VALUES (1,1,0);

CREATE TABLE oauth_resource_use_global (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id TEXT COLLATE "C" CHECK (length(last_event_id)<=36),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
);

INSERT INTO oauth_resource_use_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0);

