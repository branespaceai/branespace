-- Disposable projection of the current revision of activated plugin-authored
-- domain records. Canonical truth remains the append-only event/object/brane
-- graph; this table may be rebuilt from that graph.

CREATE TABLE plugin_domain_record_current (
    declaring_plugin_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(declaring_plugin_id)) > 0
        AND declaring_plugin_id = trim(declaring_plugin_id)
    ),
    record_type_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(record_type_id)) > 0
        AND record_type_id = trim(record_type_id)
    ),
    record_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(record_id)) > 0
        AND record_id = trim(record_id)
    ),
    declaration_digest TEXT COLLATE "C" NOT NULL CHECK (
        substr(declaration_digest, 1, 7) = 'sha256:'
        AND length(declaration_digest) = 71
        AND substring(declaration_digest from 8) !~ '[^0-9a-f]'
    ),
    stable_brane_type TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(stable_brane_type)) > 0
        AND stable_brane_type = trim(stable_brane_type)
    ),
    version_brane_type TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(version_brane_type)) > 0
        AND version_brane_type = trim(version_brane_type)
    ),
    revision BIGINT NOT NULL CHECK (revision > 0),
    current_version_brane_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(current_version_brane_id)) > 0
        AND current_version_brane_id = trim(current_version_brane_id)
    ),
    content_object_id TEXT COLLATE "C" NOT NULL CHECK (
        length(content_object_id) = 64
        AND content_object_id !~ '[^0-9a-f]'
    ),
    lifecycle_state TEXT COLLATE "C" NOT NULL CHECK (
        lifecycle_state IN ('active', 'tombstoned')
    ),
    label TEXT COLLATE "C" NOT NULL CHECK (
        length(label) > 0
        AND octet_length(label) <= 4096
    ),
    summary TEXT COLLATE "C" NOT NULL CHECK (octet_length(summary) <= 4096),
    semantic_text TEXT COLLATE "C" NOT NULL CHECK (
        octet_length(semantic_text) <= 2048
    ),
    created_event_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(created_event_id)) > 0
        AND created_event_id = trim(created_event_id)
    ),
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence > 0),
    created_event_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(created_event_at)) > 0
        AND created_event_at = trim(created_event_at)
    ),
    changed_event_id TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(changed_event_id)) > 0
        AND changed_event_id = trim(changed_event_id)
    ),
    changed_event_sequence BIGINT NOT NULL CHECK (changed_event_sequence > 0),
    changed_event_at TEXT COLLATE "C" NOT NULL CHECK (
        length(trim(changed_event_at)) > 0
        AND changed_event_at = trim(changed_event_at)
    ),
    PRIMARY KEY (declaring_plugin_id, record_type_id, record_id),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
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
    singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton = 1),
    revision BIGINT NOT NULL CHECK (revision >= 0),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence >= 0)
);

INSERT INTO plugin_domain_record_corpus_revision (
    singleton,
    revision,
    latest_event_sequence
) VALUES (1, 0, 0);

CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL UNIQUE REFERENCES events(sequence)
        CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991)
);

CREATE FUNCTION require_domain_record_corpus_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'domain-record corpus mappings are immutable';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM events WHERE sequence = NEW.source_event_sequence
                   AND source = 'kernel.domain_records') THEN
        RAISE EXCEPTION 'domain-record corpus mapping requires its canonical event';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER plugin_domain_record_corpus_events_guard
BEFORE INSERT OR UPDATE OR DELETE ON plugin_domain_record_corpus_events
FOR EACH ROW EXECUTE FUNCTION require_domain_record_corpus_event();
