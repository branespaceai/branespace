CREATE TABLE native_stat_metrics (
    metric_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    label nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    unit nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    numeric_kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (numeric_kind IN ('integer','real'))
)
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.input','Input tokens','tokens','integer')
/
INSERT INTO native_stat_metrics(metric_id,label,unit,numeric_kind)
VALUES('ai.tokens.output','Output tokens','tokens','integer')
/
CREATE TABLE native_stat_observations (
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    invocation_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE UNIQUE INDEX native_stat_observations_u1 ON native_stat_observations(invocation_id)
/
CREATE TABLE native_stat_values (
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    metric_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    value BIGINT NOT NULL CHECK (value>=0 AND value<=9007199254740991),
    PRIMARY KEY NONCLUSTERED(source_event_id,metric_id),
    FOREIGN KEY (source_event_id) REFERENCES native_stat_observations(source_event_id),
    FOREIGN KEY (metric_id) REFERENCES native_stat_metrics(metric_id)
)
/
CREATE INDEX native_stat_values_metric ON native_stat_values (metric_id,
    source_event_id)
/
