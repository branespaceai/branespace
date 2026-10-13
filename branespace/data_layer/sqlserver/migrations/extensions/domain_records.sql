CREATE TABLE plugin_domain_record_current (
    storage_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaration_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version_brane_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    summary nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    semantic_text nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_event_sequence BIGINT NOT NULL CHECK (created_event_sequence>0),
    created_event_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    changed_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    changed_event_sequence BIGINT NOT NULL,
    changed_event_at nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (changed_event_sequence>=created_event_sequence),
    FOREIGN KEY (record_id) REFERENCES branes(id),
    FOREIGN KEY (current_version_brane_id) REFERENCES branes(id),
    FOREIGN KEY (created_event_id) REFERENCES events(id),
    FOREIGN KEY (changed_event_id) REFERENCES events(id)
)
/
CREATE UNIQUE INDEX plugin_domain_record_current_u1 ON plugin_domain_record_current(current_version_brane_id)
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current (lifecycle_state,
    changed_event_sequence DESC,
    record_id)
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence BIGINT NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
)
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision BIGINT PRIMARY KEY NONCLUSTERED CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence BIGINT NOT NULL CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991),
    FOREIGN KEY (source_event_sequence) REFERENCES events(sequence)
)
/
CREATE UNIQUE INDEX plugin_domain_record_corpus_events_u1 ON plugin_domain_record_corpus_events(source_event_sequence)
/
