-- Disposable projection of the current revision of activated plugin-authored
-- domain records. Canonical truth remains the append-only event/object/brane
-- graph; this table may be rebuilt from that graph.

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

CREATE TABLE plugin_domain_record_corpus_revision (
    singleton INTEGER NOT NULL PRIMARY KEY CHECK (singleton = 1),
    revision INTEGER NOT NULL CHECK (revision >= 0),
    latest_event_sequence INTEGER NOT NULL CHECK (latest_event_sequence >= 0)
);

INSERT INTO plugin_domain_record_corpus_revision (
    singleton,
    revision,
    latest_event_sequence
) VALUES (1, 0, 0);
