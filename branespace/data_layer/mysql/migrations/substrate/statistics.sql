-- Native MySQL schema; slash-only lines delimit statements.
CREATE UNIQUE INDEX events_native_stat_invocation ON events ((CAST((CASE WHEN event_type='kernel.native_stats.recorded' AND source='kernel.native_stats'
      THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=255 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)
    END) AS CHAR(255))))
/
CREATE TABLE native_stat_metrics (
    metric_id VARCHAR(255) PRIMARY KEY,
    label LONGTEXT NOT NULL,
    unit LONGTEXT NOT NULL,
    numeric_kind VARCHAR(7) NOT NULL CHECK (numeric_kind IN ('integer','real'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id VARCHAR(512) PRIMARY KEY,
    invocation_id VARCHAR(255) NOT NULL UNIQUE,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE native_stat_values (
    source_event_id VARCHAR(512) NOT NULL,
    metric_id VARCHAR(255) NOT NULL,
    value BIGINT NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    PRIMARY KEY(source_event_id,metric_id),
    FOREIGN KEY (source_event_id) REFERENCES native_stat_observations(source_event_id),
    FOREIGN KEY (metric_id) REFERENCES native_stat_metrics(metric_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX native_stat_values_metric ON native_stat_values (metric_id,
    source_event_id)
/
CREATE TRIGGER native_stat_observation_source BEFORE INSERT ON native_stat_observations FOR EACH ROW
BEGIN
DECLARE valid_count BIGINT;

    SELECT COUNT(*) INTO valid_count FROM events e WHERE e.id=NEW.source_event_id
      AND e.event_type='kernel.native_stats.recorded' AND e.source='kernel.native_stats'
      AND (JSON_VALUE(e.payload_json, '$.schema_version' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))=1
      AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.invocation_id')) COLLATE utf8mb4_0900_bin) END),NEW.invocation_id)=0;
    IF valid_count<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Native statistic observation requires its source event';
    END IF;
END
/
CREATE TRIGGER native_stat_value_source BEFORE INSERT ON native_stat_values FOR EACH ROW
BEGIN
DECLARE valid_count BIGINT;

    SELECT COUNT(*) INTO valid_count FROM events e
    JOIN native_stat_metrics d ON d.metric_id=NEW.metric_id
    WHERE e.id=NEW.source_event_id AND d.numeric_kind='integer' AND NEW.value=TRUNCATE(NEW.value,0)
      AND CASE NEW.metric_id
        WHEN 'ai.tokens.input' THEN (JSON_VALUE(e.payload_json, '$.metrics."ai.tokens.input"' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
        WHEN 'ai.tokens.output' THEN (JSON_VALUE(e.payload_json, '$.metrics."ai.tokens.output"' RETURNING DECIMAL(38,10) NULL ON EMPTY NULL ON ERROR))
      END=NEW.value
      AND REGEXP_LIKE(CASE NEW.metric_id
        WHEN 'ai.tokens.input' THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) END)<=128 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.input"')) COLLATE utf8mb4_0900_bin) END END)
        WHEN 'ai.tokens.output' THEN (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) END)<=128 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.metrics."ai.tokens.output"')) COLLATE utf8mb4_0900_bin) END END)
      END,'^(0|[1-9][0-9]*)$','c');
    IF valid_count<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Native statistic value differs from its source event';
    END IF;
END
/
CREATE TRIGGER native_stat_observation_immutable BEFORE UPDATE ON native_stat_observations FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Rebuild native statistics from their source events';
END
/
CREATE TRIGGER native_stat_value_immutable BEFORE UPDATE ON native_stat_values FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20032,MESSAGE_TEXT='Rebuild native statistics from their source events';
END
/
