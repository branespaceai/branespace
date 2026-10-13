-- Mutable domain projections use complete coordinates and verified lookup hashes.
CREATE TABLE plugin_domain_record_current (
    storage_key RAW(32) PRIMARY KEY,
    declaring_plugin_id CLOB NOT NULL,
    record_type_id CLOB NOT NULL,
    record_id VARCHAR2(512 CHAR) NOT NULL REFERENCES branes(id),
    declaration_digest VARCHAR2(71 BYTE) NOT NULL CHECK (REGEXP_LIKE(declaration_digest,'^sha256:[0-9a-f]{64}$','c')),
    stable_brane_type CLOB NOT NULL,
    version_brane_type CLOB NOT NULL,
    revision NUMBER(19) NOT NULL CHECK (revision BETWEEN 1 AND 9223372036854775807),
    current_version_brane_id VARCHAR2(512 CHAR) NOT NULL UNIQUE REFERENCES branes(id),
    content_object_id VARCHAR2(64 BYTE) NOT NULL CHECK (REGEXP_LIKE(content_object_id,'^[0-9a-f]{64}$','c')),
    lifecycle_state VARCHAR2(10 BYTE) NOT NULL CHECK (lifecycle_state IN ('active','tombstoned')),
    label CLOB NOT NULL,
    summary CLOB NOT NULL,
    semantic_text CLOB NOT NULL,
    created_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    created_event_sequence NUMBER(19) NOT NULL CHECK (created_event_sequence>0),
    created_event_at CLOB NOT NULL,
    changed_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES events(id),
    changed_event_sequence NUMBER(19) NOT NULL ,
    changed_event_at CLOB NOT NULL
,
    CHECK (changed_event_sequence>=created_event_sequence)
)
/
CREATE INDEX plugin_domain_record_current_order ON plugin_domain_record_current(lifecycle_state,changed_event_sequence DESC,record_id)
/
CREATE TRIGGER domain_record_current_shape
BEFORE INSERT OR UPDATE ON plugin_domain_record_current
FOR EACH ROW
DECLARE
    PROCEDURE require_text(value CLOB) IS
    BEGIN
        IF value IS NULL OR DBMS_LOB.GETLENGTH(value)=0 OR DBMS_LOB.COMPARE(value,TRIM(value))<>0 THEN
            RAISE_APPLICATION_ERROR(-20025,'Domain record text is invalid');
        END IF;
    END;
    PROCEDURE bounded_text(value CLOB,maximum_bytes NUMBER,allow_empty BOOLEAN) IS
        offset_value PLS_INTEGER:=1; byte_count PLS_INTEGER:=0; piece VARCHAR2(16000);
    BEGIN
        IF value IS NULL OR (NOT allow_empty AND DBMS_LOB.GETLENGTH(value)=0) THEN
            RAISE_APPLICATION_ERROR(-20025,'Domain record text is unavailable');
        END IF;
        WHILE offset_value<=DBMS_LOB.GETLENGTH(value) LOOP
            piece:=DBMS_LOB.SUBSTR(value,4000,offset_value);
            byte_count:=byte_count+UTL_RAW.LENGTH(UTL_I18N.STRING_TO_RAW(piece,'AL32UTF8'));
            IF byte_count>maximum_bytes THEN RAISE_APPLICATION_ERROR(-20025,'Domain record text exceeds its bound'); END IF;
            -- CLOB offsets use UCS2 units, unlike VARCHAR2 LENGTH in AL32UTF8.
            offset_value:=offset_value+LENGTH2(piece);
        END LOOP;
    END;
BEGIN
    require_text(:NEW.declaring_plugin_id); require_text(:NEW.record_type_id);
    require_text(:NEW.stable_brane_type); require_text(:NEW.version_brane_type);
    require_text(:NEW.created_event_at); require_text(:NEW.changed_event_at);
    bounded_text(:NEW.label,4096,FALSE); bounded_text(:NEW.summary,4096,TRUE);
    bounded_text(:NEW.semantic_text,2048,TRUE);
END;
/
CREATE TABLE plugin_domain_record_corpus_revision (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(19) NOT NULL CHECK (revision BETWEEN 0 AND 9007199254740991),
    latest_event_sequence NUMBER(19) NOT NULL CHECK (latest_event_sequence BETWEEN 0 AND 9007199254740991)
)
/
INSERT INTO plugin_domain_record_corpus_revision(singleton,revision,latest_event_sequence) VALUES (1,0,0)
/
CREATE TABLE plugin_domain_record_corpus_events (
    corpus_revision NUMBER(19) PRIMARY KEY CHECK (corpus_revision BETWEEN 1 AND 9007199254740991),
    source_event_sequence NUMBER(19) NOT NULL UNIQUE REFERENCES events(sequence) CHECK (source_event_sequence BETWEEN 1 AND 9007199254740991)
)
/
CREATE TRIGGER domain_record_corpus_events_guard
BEFORE INSERT OR UPDATE OR DELETE ON plugin_domain_record_corpus_events
FOR EACH ROW
DECLARE valid NUMBER;
BEGIN
    IF NOT INSERTING THEN RAISE_APPLICATION_ERROR(-20026,'Domain record corpus mappings are immutable'); END IF;
    SELECT COUNT(*) INTO valid FROM events WHERE sequence=:NEW.source_event_sequence AND source='kernel.domain_records';
    IF valid<>1 THEN RAISE_APPLICATION_ERROR(-20026,'Domain record corpus mapping requires its canonical event'); END IF;
END;
/
