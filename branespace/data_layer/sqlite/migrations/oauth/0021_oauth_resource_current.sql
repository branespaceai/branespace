-- Bounded OAuth resource custody coordinates; canonical events remain authoritative.
-- Only explicit maintenance completes the initial projection; runtime advances its exact head.
ALTER TABLE events ADD COLUMN oauth_use_kind TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (json_type(payload_json, '$.invocation_id') IS NOT NULL OR json_type(payload_json, '$.authorization_binding_digest') IS NOT NULL OR json_type(payload_json, '$.receipt_record') IS NOT NULL OR json_type(payload_json, '$.receipt_digest') IS NOT NULL))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND json_type(payload_json, '$.protected_resource_invocation') IS NOT NULL THEN 'capability' END) VIRTUAL;

ALTER TABLE events ADD COLUMN oauth_use_identity TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN (CASE WHEN json_type(payload_json, '$.operation_id')='text' AND length(json_extract(payload_json, '$.operation_id'))<=36 THEN json_extract(payload_json, '$.operation_id') END) WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (json_type(payload_json, '$.invocation_id') IS NOT NULL OR json_type(payload_json, '$.authorization_binding_digest') IS NOT NULL OR json_type(payload_json, '$.receipt_record') IS NOT NULL OR json_type(payload_json, '$.receipt_digest') IS NOT NULL))) OR (event_type='kernel.capability.invocation.traced' AND json_type(payload_json, '$.protected_resource_invocation') IS NOT NULL) THEN (CASE WHEN json_type(payload_json, '$.invocation_id')='text' AND length(json_extract(payload_json, '$.invocation_id'))<=36 THEN json_extract(payload_json, '$.invocation_id') END) END) VIRTUAL;

ALTER TABLE events ADD COLUMN oauth_use_binding TEXT COLLATE BINARY GENERATED ALWAYS AS (CASE WHEN event_type='kernel.agent_tool.catalog.reserved' THEN (CASE WHEN json_type(payload_json, '$.record.authority_scope.authorization_binding_digest')='text' AND length(json_extract(payload_json, '$.record.authority_scope.authorization_binding_digest'))<=71 THEN json_extract(payload_json, '$.record.authority_scope.authorization_binding_digest') END) WHEN event_type='kernel.agent_tool.invocation.reserved' THEN (CASE WHEN json_type(payload_json, '$.record.approved_record.authorization_binding_digest')='text' AND length(json_extract(payload_json, '$.record.approved_record.authorization_binding_digest'))<=71 THEN json_extract(payload_json, '$.record.approved_record.authorization_binding_digest') END) WHEN event_type='kernel.capability.invocation.traced' AND json_type(payload_json, '$.protected_resource_invocation') IS NOT NULL AND (CASE WHEN json_type(payload_json, '$.invocation_state')='text' AND length(json_extract(payload_json, '$.invocation_state'))<=32 THEN json_extract(payload_json, '$.invocation_state') END)='reserved' THEN (CASE WHEN json_type(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest')='text' AND length(json_extract(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest'))<=71 THEN json_extract(payload_json, '$.protected_resource_invocation.reservation.authority_scope.authorization_binding_digest') END) END) VIRTUAL;

ALTER TABLE events ADD COLUMN oauth_use_present INTEGER GENERATED ALWAYS AS (CASE WHEN (CASE WHEN event_type IN ('kernel.agent_tool.catalog.reserved','kernel.agent_tool.catalog.dispatch_started','kernel.agent_tool.catalog.observed','kernel.agent_tool.catalog.rejected') THEN 'catalog' WHEN (event_type IN ('kernel.agent_tool.invocation.reserved','kernel.agent_tool.invocation.dispatch_started','kernel.agent_tool.invocation.settled','kernel.agent_tool.invocation.custody_closed') OR (event_type='kernel.agent_tool.recipient_acceptance.invalidated' AND (json_type(payload_json, '$.invocation_id') IS NOT NULL OR json_type(payload_json, '$.authorization_binding_digest') IS NOT NULL OR json_type(payload_json, '$.receipt_record') IS NOT NULL OR json_type(payload_json, '$.receipt_digest') IS NOT NULL))) THEN 'tool' WHEN event_type='kernel.capability.invocation.traced' AND json_type(payload_json, '$.protected_resource_invocation') IS NOT NULL THEN 'capability' END) IS NOT NULL THEN 1 ELSE 0 END) VIRTUAL;

CREATE INDEX oauth_use_identity_idx ON events (oauth_use_kind,oauth_use_identity,sequence);

CREATE INDEX oauth_use_binding_idx ON events (oauth_use_binding,sequence);

CREATE INDEX oauth_use_tail_idx ON events (oauth_use_present,sequence);

CREATE TABLE oauth_resource_use_current (
    resource_kind TEXT COLLATE BINARY NOT NULL CHECK (length(resource_kind)<=10),
    resource_id TEXT COLLATE BINARY NOT NULL CHECK (length(resource_id)<=36),
    binding_digest TEXT COLLATE BINARY NOT NULL CHECK (length(binding_digest)<=71),
    reservation_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(reservation_event_id)<=36),
    dispatch_event_id TEXT COLLATE BINARY CHECK (length(dispatch_event_id)<=36),
    terminal_event_id TEXT COLLATE BINARY CHECK (length(terminal_event_id)<=36),
    closure_event_id TEXT COLLATE BINARY CHECK (length(closure_event_id)<=36),
    rejection_event_id TEXT COLLATE BINARY CHECK (length(rejection_event_id)<=36),
    last_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(last_event_id)<=36),
    last_sequence INTEGER NOT NULL CHECK (typeof(last_sequence)='integer' AND last_sequence BETWEEN 1 AND 9223372036854775807),
    held_refresh INTEGER NOT NULL CHECK (typeof(held_refresh)='integer' AND held_refresh BETWEEN 0 AND 1),
    held_replacement INTEGER NOT NULL CHECK (typeof(held_replacement)='integer' AND held_replacement BETWEEN 0 AND 1),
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
    binding_digest TEXT COLLATE BINARY NOT NULL CHECK (length(binding_digest)<=71),
    first_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(first_event_id)<=36),
    last_event_id TEXT COLLATE BINARY NOT NULL CHECK (length(last_event_id)<=36),
    last_sequence INTEGER NOT NULL CHECK (typeof(last_sequence)='integer' AND last_sequence BETWEEN 1 AND 9223372036854775807),
    last_resource_kind TEXT COLLATE BINARY NOT NULL CHECK (length(last_resource_kind)<=10),
    last_resource_id TEXT COLLATE BINARY NOT NULL CHECK (length(last_resource_id)<=36),
    held_refresh_count INTEGER NOT NULL CHECK (typeof(held_refresh_count)='integer' AND held_refresh_count BETWEEN 0 AND 9223372036854775807),
    held_replacement_count INTEGER NOT NULL CHECK (typeof(held_replacement_count)='integer' AND held_replacement_count BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (binding_digest),
    FOREIGN KEY (first_event_id) REFERENCES events(id),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK (last_resource_kind IN ('catalog','tool','capability')),
    CHECK (held_replacement_count<=held_refresh_count)
);

CREATE TABLE oauth_resource_use_projection_state (
    singleton INTEGER NOT NULL CHECK (typeof(singleton)='integer' AND singleton BETWEEN 1 AND 1),
    format_version INTEGER NOT NULL CHECK (typeof(format_version)='integer' AND format_version BETWEEN 1 AND 1),
    complete INTEGER NOT NULL CHECK (typeof(complete)='integer' AND complete BETWEEN 0 AND 1),
    PRIMARY KEY (singleton)
);

INSERT INTO oauth_resource_use_projection_state (singleton,format_version,complete) VALUES (1,1,0);

CREATE TABLE oauth_resource_use_global (
    singleton INTEGER NOT NULL CHECK (typeof(singleton)='integer' AND singleton BETWEEN 1 AND 1),
    last_event_id TEXT COLLATE BINARY CHECK (length(last_event_id)<=36),
    last_sequence INTEGER NOT NULL CHECK (typeof(last_sequence)='integer' AND last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
);

INSERT INTO oauth_resource_use_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0);

