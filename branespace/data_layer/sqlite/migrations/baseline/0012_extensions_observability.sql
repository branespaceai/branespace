-- Fresh-install baseline: extensions observability.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE native_stat_metrics (
    metric_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    unit TEXT NOT NULL,
    numeric_kind TEXT NOT NULL CHECK (numeric_kind IN ('integer', 'real'))
) STRICT;

CREATE TABLE native_stat_observations (
    source_event_id TEXT PRIMARY KEY REFERENCES events(id),
    invocation_id TEXT NOT NULL UNIQUE
) STRICT;

CREATE TRIGGER native_stat_observation_source_guard
BEFORE INSERT ON native_stat_observations
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id = NEW.source_event_id
        AND e.event_type = 'kernel.native_stats.recorded'
        AND e.source = 'kernel.native_stats'
        AND json_extract(e.payload_json, '$.schema_version') = 1
        AND json_extract(e.payload_json, '$.invocation_id') = NEW.invocation_id
    ) THEN RAISE(ABORT, 'Native statistic observation requires its source event') END;
END;

CREATE TRIGGER native_stat_observation_update_guard
BEFORE UPDATE ON native_stat_observations
BEGIN
    SELECT RAISE(ABORT, 'Rebuild native statistic observations from their source events');
END;

CREATE TABLE native_stat_values (
    source_event_id TEXT NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id TEXT NOT NULL REFERENCES native_stat_metrics(metric_id),
    value ANY NOT NULL CHECK (typeof(value) IN ('integer', 'real')),
    PRIMARY KEY (source_event_id, metric_id)
) STRICT;

CREATE INDEX native_stat_values_by_metric ON native_stat_values(metric_id, source_event_id);

CREATE TRIGGER native_stat_value_source_guard
BEFORE INSERT ON native_stat_values
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM events e, json_each(e.payload_json, '$.metrics') m
        JOIN native_stat_metrics d ON d.metric_id = m.key
        WHERE e.id = NEW.source_event_id AND m.key = NEW.metric_id
        AND m.value = NEW.value AND typeof(NEW.value) = d.numeric_kind
        AND NEW.value >= 0 AND NEW.value <= 9007199254740991
    ) THEN RAISE(ABORT, 'Native statistic value must match its source event and definition') END;
END;

CREATE TRIGGER native_stat_value_update_guard
BEFORE UPDATE ON native_stat_values
BEGIN
    SELECT RAISE(ABORT, 'Rebuild native statistic values from their source events');
END;

CREATE TABLE notification_attention (
    notification_id TEXT NOT NULL PRIMARY KEY REFERENCES notifications(notification_id),
    recipient_scope TEXT NOT NULL CHECK(recipient_scope='local.operator'),
    read_event_sequence INTEGER REFERENCES events(sequence),
    dismissed_event_sequence INTEGER REFERENCES events(sequence),
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 3),
    last_event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    CHECK(dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK(read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK(dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence)
);

CREATE INDEX notification_inbox_idx ON notification_attention(notification_id)
    WHERE dismissed_event_sequence IS NULL;

CREATE INDEX notification_last_event_idx ON notification_attention(last_event_sequence);

CREATE INDEX notification_unread_idx ON notification_attention(notification_id)
    WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL;

CREATE TABLE notification_projection (
    singleton INTEGER NOT NULL PRIMARY KEY CHECK(singleton=1),
    event_sequence INTEGER NOT NULL DEFAULT 0 CHECK(event_sequence>=0),
    notice_count INTEGER NOT NULL DEFAULT 0 CHECK(notice_count>=0),
    inbox_count INTEGER NOT NULL DEFAULT 0 CHECK(inbox_count>=0),
    unread_count INTEGER NOT NULL DEFAULT 0 CHECK(unread_count>=0)
);

CREATE TABLE notifications (
    notification_id TEXT NOT NULL PRIMARY KEY REFERENCES branes(id),
    source_kind TEXT NOT NULL CHECK(source_kind IN ('kernel','plugin')),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 256),
    source_key TEXT NOT NULL CHECK(length(source_key) BETWEEN 1 AND 128),
    source_scope TEXT NOT NULL CHECK(length(source_scope) <= 256),
    release_id TEXT NOT NULL CHECK(length(release_id) <= 256),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 160),
    body TEXT NOT NULL CHECK(length(body) <= 2000),
    severity TEXT NOT NULL CHECK(severity IN ('info','success','warning','error')),
    evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json)
        AND json_type(evidence_json)='array' AND json_array_length(evidence_json)<=8),
    published_event_sequence INTEGER NOT NULL UNIQUE REFERENCES events(sequence),
    UNIQUE(source_kind,source_id,source_key)
);

CREATE TABLE operational_failure_observations (
    receipt_id TEXT PRIMARY KEY,
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);

CREATE TABLE operational_failure_projection (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    event_sequence INTEGER NOT NULL DEFAULT 0 CHECK (event_sequence >= 0),
    episode_count INTEGER NOT NULL DEFAULT 0 CHECK (episode_count >= 0),
    active_count INTEGER NOT NULL DEFAULT 0 CHECK (active_count >= 0),
    observation_count INTEGER NOT NULL DEFAULT 0 CHECK (observation_count >= 0),
    request_count INTEGER NOT NULL DEFAULT 0 CHECK (request_count >= 0)
);

CREATE TABLE operational_failure_requests (
    request_id TEXT PRIMARY KEY,
    failure_id TEXT NOT NULL REFERENCES branes(id),
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);

CREATE TABLE operational_failures (
    failure_id TEXT PRIMARY KEY REFERENCES branes(id),
    problem_key TEXT NOT NULL,
    active INTEGER NOT NULL CHECK (active IN (0, 1)),
    revision INTEGER NOT NULL CHECK (revision > 0),
    event_sequence INTEGER NOT NULL REFERENCES events(sequence),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
);

CREATE UNIQUE INDEX operational_failures_active_key
    ON operational_failures(problem_key) WHERE active = 1;

CREATE INDEX operational_failures_active_page ON operational_failures(active, failure_id);

CREATE INDEX operational_failures_latest_event ON operational_failures(event_sequence);

CREATE INDEX operational_failures_problem_history
    ON operational_failures(problem_key, event_sequence DESC);

CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision INTEGER NOT NULL PRIMARY KEY CHECK (
        corpus_revision > 0
        AND corpus_revision <= 9007199254740991
    ),
    source_event_sequence INTEGER NOT NULL UNIQUE CHECK (
        source_event_sequence > 0
        AND source_event_sequence <= 9007199254740991
    ) REFERENCES events(sequence)
);

CREATE TRIGGER plugin_domain_record_corpus_events_insert_guard
BEFORE INSERT ON plugin_domain_record_corpus_events
WHEN NOT EXISTS (
    SELECT 1
    FROM events
    WHERE events.sequence = NEW.source_event_sequence
        AND events.source = 'kernel.domain_records'
)
BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping requires its canonical event');
END;

CREATE TRIGGER plugin_domain_record_corpus_events_no_delete
BEFORE DELETE ON plugin_domain_record_corpus_events
BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping is append-only');
END;

CREATE TRIGGER plugin_domain_record_corpus_events_no_update
BEFORE UPDATE ON plugin_domain_record_corpus_events BEGIN
    SELECT RAISE(ABORT, 'domain-record corpus mapping is append-only');
END;

CREATE TABLE plugin_domain_record_corpus_revision (
    singleton INTEGER NOT NULL PRIMARY KEY CHECK (singleton = 1),
    revision INTEGER NOT NULL CHECK (revision >= 0),
    latest_event_sequence INTEGER NOT NULL CHECK (latest_event_sequence >= 0)
);

CREATE TABLE plugin_domain_record_current (
    declaring_plugin_id TEXT NOT NULL CHECK (
        length(trim(declaring_plugin_id)) > 0
        AND declaring_plugin_id = trim(declaring_plugin_id)
    ),
    record_type_id TEXT NOT NULL CHECK (
        length(trim(record_type_id)) > 0
        AND record_type_id = trim(record_type_id)
    ),
    record_id TEXT NOT NULL CHECK (
        length(trim(record_id)) > 0
        AND record_id = trim(record_id)
    ),
    declaration_digest TEXT NOT NULL CHECK (
        substr(declaration_digest, 1, 7) = 'sha256:'
        AND length(declaration_digest) = 71
        AND substr(declaration_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    stable_brane_type TEXT NOT NULL CHECK (
        length(trim(stable_brane_type)) > 0
        AND stable_brane_type = trim(stable_brane_type)
    ),
    version_brane_type TEXT NOT NULL CHECK (
        length(trim(version_brane_type)) > 0
        AND version_brane_type = trim(version_brane_type)
    ),
    revision INTEGER NOT NULL CHECK (revision > 0),
    current_version_brane_id TEXT NOT NULL CHECK (
        length(trim(current_version_brane_id)) > 0
        AND current_version_brane_id = trim(current_version_brane_id)
    ),
    content_object_id TEXT NOT NULL CHECK (
        length(content_object_id) = 64
        AND content_object_id NOT GLOB '*[^0-9a-f]*'
    ),
    lifecycle_state TEXT NOT NULL CHECK (
        lifecycle_state IN ('active', 'tombstoned')
    ),
    label TEXT NOT NULL CHECK (
        length(label) > 0
        AND length(CAST(label AS BLOB)) <= 4096
    ),
    summary TEXT NOT NULL CHECK (length(CAST(summary AS BLOB)) <= 4096),
    semantic_text TEXT NOT NULL CHECK (
        length(CAST(semantic_text AS BLOB)) <= 2048
    ),
    created_event_id TEXT NOT NULL CHECK (
        length(trim(created_event_id)) > 0
        AND created_event_id = trim(created_event_id)
    ),
    created_event_sequence INTEGER NOT NULL CHECK (created_event_sequence > 0),
    created_event_at TEXT NOT NULL CHECK (
        length(trim(created_event_at)) > 0
        AND created_event_at = trim(created_event_at)
    ) DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    changed_event_id TEXT NOT NULL CHECK (
        length(trim(changed_event_id)) > 0
        AND changed_event_id = trim(changed_event_id)
    ),
    changed_event_sequence INTEGER NOT NULL CHECK (changed_event_sequence > 0),
    changed_event_at TEXT NOT NULL CHECK (
        length(trim(changed_event_at)) > 0
        AND changed_event_at = trim(changed_event_at)
    ) DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (declaring_plugin_id, record_type_id, record_id),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id, content_object_id)
        REFERENCES structured_content_references(brane_id, object_id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id),
    CHECK (changed_event_sequence >= created_event_sequence)
);

CREATE INDEX plugin_domain_record_current_query_idx
ON plugin_domain_record_current (
    declaring_plugin_id,
    record_type_id,
    lifecycle_state,
    changed_event_sequence DESC,
    record_id
);

CREATE UNIQUE INDEX plugin_domain_record_current_version_idx
ON plugin_domain_record_current (current_version_brane_id);

CREATE TABLE plugin_lifecycle (
    plugin_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(trim(plugin_id)) > 0
        AND plugin_id = trim(plugin_id)
    ),
    name TEXT NOT NULL CHECK (length(trim(name)) > 0 AND name = trim(name)),
    version TEXT NOT NULL CHECK (length(trim(version)) > 0 AND version = trim(version)),
    state TEXT NOT NULL CHECK (state IN ('installed', 'enabled', 'disabled')),
    source_root TEXT NOT NULL CHECK (
        length(trim(source_root)) > 0
        AND source_root = trim(source_root)
    ),
    manifest_path TEXT NOT NULL CHECK (
        length(trim(manifest_path)) > 0
        AND manifest_path = trim(manifest_path)
    ),
    installed_at TEXT NOT NULL CHECK (
        length(trim(installed_at)) > 0
        AND installed_at = trim(installed_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (
        length(trim(updated_at)) > 0
        AND updated_at = trim(updated_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX plugin_lifecycle_state_idx
ON plugin_lifecycle (state, plugin_id);

CREATE TABLE plugin_record_field_layouts (
    layout_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    record_type_id TEXT NOT NULL,
    declaration_digest TEXT NOT NULL,
    compiler_id TEXT NOT NULL,
    root_table TEXT NOT NULL UNIQUE,
    layout_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id),
    UNIQUE (declaring_plugin_id, record_type_id, compiler_id)
) STRICT;

CREATE TABLE plugin_record_field_objects (
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    object_name TEXT NOT NULL UNIQUE,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('table','trigger')),
    definition_digest TEXT NOT NULL,
    PRIMARY KEY (layout_digest, ordinal)
) STRICT;

CREATE TABLE plugin_record_preparation_layouts (
    request_digest TEXT NOT NULL REFERENCES plugin_record_schema_preparations(request_digest),
    layout_digest TEXT NOT NULL REFERENCES plugin_record_field_layouts(layout_digest),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    PRIMARY KEY (request_digest, layout_digest),
    UNIQUE (request_digest, ordinal)
) STRICT;

CREATE TABLE plugin_record_schema_preparations (
    request_digest TEXT PRIMARY KEY NOT NULL,
    declaring_plugin_id TEXT NOT NULL,
    plugin_version TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    runtime_artifact_revision TEXT,
    preparation_brane_id TEXT NOT NULL UNIQUE REFERENCES branes(id),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    completion_event_id TEXT UNIQUE REFERENCES events(id)
) STRICT;

CREATE TABLE plugin_registry_source_trusted_keys (
    source_id TEXT NOT NULL REFERENCES plugin_registry_sources(source_id),
    key_id TEXT NOT NULL CHECK (
        typeof(key_id) = 'text'
        AND length(CAST(key_id AS BLOB)) BETWEEN 1 AND 128
        AND key_id = trim(key_id)
        AND instr(key_id, char(0)) = 0
    ),
    algorithm TEXT NOT NULL CHECK (algorithm = 'ed25519'),
    public_key TEXT NOT NULL CHECK (
        typeof(public_key) = 'text'
        AND length(CAST(public_key AS BLOB)) BETWEEN 1 AND 683
        AND instr(public_key, char(0)) = 0
    ),
    fingerprint TEXT NOT NULL CHECK (
        typeof(fingerprint) = 'text'
        AND length(fingerprint) = 71
        AND substr(fingerprint, 1, 7) = 'sha256:'
        AND substr(fingerprint, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired', 'prototype-placeholder')),
    PRIMARY KEY (source_id, key_id)
);

CREATE INDEX plugin_registry_source_trusted_keys_status_idx
ON plugin_registry_source_trusted_keys (source_id, status, key_id);

CREATE TABLE plugin_registry_sources (
    source_id TEXT PRIMARY KEY CHECK (
        typeof(source_id) = 'text'
        AND length(source_id) = 48
        AND substr(source_id, 1, 16) = 'registry_source_'
        AND substr(source_id, 17) NOT GLOB '*[^0123456789abcdef]*'
    ),
    kind TEXT NOT NULL CHECK (kind IN ('official', 'custom')),
    registry_id TEXT NOT NULL CHECK (
        typeof(registry_id) = 'text'
        AND length(CAST(registry_id AS BLOB)) BETWEEN 1 AND 255
        AND registry_id = trim(registry_id)
        AND instr(registry_id, char(0)) = 0
    ),
    display_name TEXT NOT NULL CHECK (
        typeof(display_name) = 'text'
        AND length(CAST(display_name AS BLOB)) BETWEEN 1 AND 128
        AND display_name = trim(display_name)
        AND instr(display_name, char(0)) = 0
    ),
    base_url TEXT NOT NULL CHECK (
        typeof(base_url) = 'text'
        AND length(CAST(base_url AS BLOB)) BETWEEN 1 AND 2048
        AND base_url = trim(base_url)
        AND substr(base_url, -1) <> '/'
        AND instr(base_url, char(0)) = 0
    ),
    api_base_url TEXT NOT NULL CHECK (
        typeof(api_base_url) = 'text'
        AND length(CAST(api_base_url AS BLOB)) BETWEEN 1 AND 2048
        AND api_base_url = trim(api_base_url)
        AND substr(api_base_url, -1) <> '/'
        AND instr(api_base_url, char(0)) = 0
    ),
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0'),
    anonymous_access INTEGER NOT NULL CHECK (
        typeof(anonymous_access) = 'integer' AND anonymous_access = 1
    ),
    enabled INTEGER NOT NULL CHECK (typeof(enabled) = 'integer' AND enabled IN (0, 1)),
    priority INTEGER NOT NULL CHECK (
        typeof(priority) = 'integer' AND priority BETWEEN 0 AND 1000
    ),
    allow_insecure_http INTEGER NOT NULL CHECK (
        typeof(allow_insecure_http) = 'integer' AND allow_insecure_http IN (0, 1)
    ),
    identity_digest TEXT NOT NULL CHECK (
        typeof(identity_digest) = 'text'
        AND length(identity_digest) = 71
        AND substr(identity_digest, 1, 7) = 'sha256:'
        AND substr(identity_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    revision TEXT NOT NULL UNIQUE CHECK (
        typeof(revision) = 'text'
        AND length(revision) = 36
        AND substr(revision, 1, 4) = 'rev_'
        AND substr(revision, 5) NOT GLOB '*[^0123456789abcdef]*'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'deleted')),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND updated_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL
        OR (
            typeof(deleted_at) = 'text'
            AND deleted_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z'
        )
    ),
    CHECK (updated_at >= created_at),
    CHECK (api_base_url = base_url || '/api/registry/v1'),
    CHECK (
        (substr(base_url, 1, 7) = 'http://' AND allow_insecure_http = 1)
        OR (substr(base_url, 1, 8) = 'https://' AND allow_insecure_http = 0)
    ),
    CHECK (kind <> 'official' OR substr(base_url, 1, 8) = 'https://'),
    CHECK (
        (status = 'active' AND deleted_at IS NULL)
        OR (status = 'deleted' AND deleted_at = updated_at)
    )
);

CREATE UNIQUE INDEX plugin_registry_sources_active_base_url_unique
ON plugin_registry_sources (base_url)
WHERE status = 'active';

CREATE UNIQUE INDEX plugin_registry_sources_active_registry_id_unique
ON plugin_registry_sources (registry_id)
WHERE status = 'active';

CREATE INDEX plugin_registry_sources_status_id_idx
ON plugin_registry_sources (status, source_id);

-- Required baseline seed rows; no user or historical application data.

INSERT INTO native_stat_metrics VALUES ('ai.tokens.input', 'Input tokens', 'tokens', 'integer');
INSERT INTO native_stat_metrics VALUES ('ai.tokens.output', 'Output tokens', 'tokens', 'integer');
INSERT INTO notification_projection VALUES (1, 0, 0, 0, 0);
INSERT INTO operational_failure_projection VALUES (1, 0, 0, 0, 0, 0);
INSERT INTO plugin_domain_record_corpus_revision VALUES (1, 0, 0);
