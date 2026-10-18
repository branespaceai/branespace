-- Content-free observations remain canonical events; these tables are projections.
CREATE UNIQUE INDEX events_native_stat_invocation ON events (
    CASE WHEN event_type='kernel.native_stats.recorded' AND source='kernel.native_stats'
      THEN JSON_VALUE(payload_json,'$.invocation_id.stringOnly()' RETURNING VARCHAR2(255 CHAR) NULL ON ERROR)
    END
)
/
CREATE TABLE native_stat_metrics (
    metric_id VARCHAR2(255 CHAR) PRIMARY KEY,
    label CLOB NOT NULL,
    unit CLOB NOT NULL,
    numeric_kind VARCHAR2(7 BYTE) NOT NULL CHECK (numeric_kind IN ('integer','real'))
)
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id VARCHAR2(512 CHAR) PRIMARY KEY REFERENCES events(id),
    invocation_id VARCHAR2(255 CHAR) NOT NULL UNIQUE
)
/
CREATE TABLE native_stat_values (
    source_event_id VARCHAR2(512 CHAR) NOT NULL REFERENCES native_stat_observations(source_event_id),
    metric_id VARCHAR2(255 CHAR) NOT NULL REFERENCES native_stat_metrics(metric_id),
    value NUMBER NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    CONSTRAINT native_stat_values_pk PRIMARY KEY(source_event_id,metric_id)
)
/
CREATE INDEX native_stat_values_metric ON native_stat_values(metric_id,source_event_id)
/
CREATE TRIGGER native_stat_observation_source BEFORE INSERT ON native_stat_observations FOR EACH ROW
DECLARE valid_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid_count FROM events e WHERE e.id=:NEW.source_event_id
      AND e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      AND JSON_VALUE(e.payload_json,'$.schema_version.numberOnly()' RETURNING NUMBER)=1
      AND DBMS_LOB.COMPARE(JSON_VALUE(e.payload_json,'$.invocation_id.stringOnly()' RETURNING CLOB),
                          :NEW.invocation_id)=0;
    IF valid_count<>1 THEN
        RAISE_APPLICATION_ERROR(-20032,'Native statistic observation requires its source event');
    END IF;
END;
/
CREATE TRIGGER native_stat_value_source BEFORE INSERT ON native_stat_values FOR EACH ROW
DECLARE valid_count NUMBER;
BEGIN
    SELECT COUNT(*) INTO valid_count FROM events e
    JOIN native_stat_metrics d ON d.metric_id=:NEW.metric_id
    WHERE e.id=:NEW.source_event_id AND d.numeric_kind='integer' AND :NEW.value=TRUNC(:NEW.value)
      AND CASE :NEW.metric_id
        WHEN 'ai.tokens.input' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.input".numberOnly()' RETURNING NUMBER)
        WHEN 'ai.tokens.output' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.output".numberOnly()' RETURNING NUMBER)
      END=:NEW.value
      AND REGEXP_LIKE(CASE :NEW.metric_id
        WHEN 'ai.tokens.input' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.input"' RETURNING VARCHAR2(128))
        WHEN 'ai.tokens.output' THEN JSON_VALUE(e.payload_json,'$.metrics."ai.tokens.output"' RETURNING VARCHAR2(128))
      END,'^(0|[1-9][0-9]*)$','c');
    IF valid_count<>1 THEN
        RAISE_APPLICATION_ERROR(-20032,'Native statistic value differs from its source event');
    END IF;
END;
/
CREATE TRIGGER native_stat_observation_immutable BEFORE UPDATE ON native_stat_observations
BEGIN
    RAISE_APPLICATION_ERROR(-20032,'Rebuild native statistics from their source events');
END;
/
CREATE TRIGGER native_stat_value_immutable BEFORE UPDATE ON native_stat_values
BEGIN
    RAISE_APPLICATION_ERROR(-20032,'Rebuild native statistics from their source events');
END;
/
