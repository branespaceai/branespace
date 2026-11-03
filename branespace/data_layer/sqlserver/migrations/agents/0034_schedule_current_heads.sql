-- Private current-event heads preserve the existing valid UUID/NULL grouping.
CREATE TABLE scheduled_current_events (
    kind nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(kind IN ('schedule','occurrence')),
    record_key nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES events(id),
    event_sequence bigint NOT NULL,
    state nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    ordering nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    definition_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    CONSTRAINT scheduled_current_pk PRIMARY KEY(kind,record_key)
)
/
CREATE INDEX scheduled_current_selection ON scheduled_current_events(kind,state,ordering,record_id)
/
CREATE INDEX scheduled_current_turn ON scheduled_current_events(kind,turn_id,ordering,record_id)
/
-- This bounded raw scalar is only a permissive index prefix; the complete
-- typed canonical identity expression remains decisive in the trigger.
ALTER TABLE events ADD schedule_source_key AS (
    CASE WHEN event_type=N'kernel.scheduling.schedule'
        THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json,'$.schedule_id')) COLLATE Latin1_General_100_BIN2_UTF8 END
) PERSISTED
/
CREATE INDEX events_scheduled_schedule_head ON events(schedule_source_key,sequence)
/
WITH ranked AS (
    SELECT id,sequence,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1') END AS record_id,
        CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS state,CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'next_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'next_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS ordering,
        CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1') END AS definition_id,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1') END AS turn_id,
        ROW_NUMBER() OVER(PARTITION BY CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1') END ORDER BY sequence DESC) AS current_rank
    FROM events WHERE event_type=N'kernel.scheduling.schedule'
)
INSERT INTO scheduled_current_events
SELECT 'schedule',COALESCE(record_id,N'#'),record_id,id,sequence,state,ordering,definition_id,turn_id
FROM ranked WHERE current_rank=1
/
CREATE TRIGGER scheduled_current_schedule_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    IF NOT EXISTS(SELECT 1 FROM inserted WHERE event_type=N'kernel.scheduling.schedule') RETURN;
    DECLARE @latest TABLE (
        record_key nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,
        record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
        latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
        event_sequence bigint,
        state nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
        ordering nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
        definition_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
        turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8
    );
    WITH ranked AS (
        SELECT id,sequence,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1') END AS record_id,
            CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS state,CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'next_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'next_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS ordering,
            CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1') END AS definition_id,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1') END AS turn_id,
            ROW_NUMBER() OVER(PARTITION BY CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'schedule_id',N'1') END ORDER BY sequence DESC) AS current_rank
        FROM inserted WHERE event_type=N'kernel.scheduling.schedule'
    )
    INSERT INTO @latest
    SELECT COALESCE(record_id,N'#'),record_id,id,sequence,state,ordering,definition_id,turn_id
    FROM ranked WHERE current_rank=1;
    -- Protect missing ranges as well as existing heads. All rows of this source
    -- statement are excluded: a first multi-row insert is a legitimate creation.
    IF EXISTS(
        SELECT 1 FROM @latest n
        WHERE NOT EXISTS(SELECT 1 FROM scheduled_current_events h WITH(UPDLOCK,HOLDLOCK)
            WHERE h.kind='schedule' AND h.record_key=n.record_key)
        AND EXISTS(SELECT 1 FROM events e
            WHERE e.event_type=N'kernel.scheduling.schedule'
            AND NOT EXISTS(SELECT 1 FROM inserted i WHERE i.id=e.id)
            AND ((n.record_id IS NULL AND (CASE WHEN (LEN([__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1') END) IS NULL)
                OR (n.record_id IS NOT NULL AND e.schedule_source_key=n.record_id
                    AND (CASE WHEN (LEN([__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(e.payload_json,N'$',N'schedule_id',N'1') END)=n.record_id)))
    ) THROW 50034,'Schedule current-event projection is unavailable',1;
    UPDATE h SET latest_event_id=n.latest_event_id,event_sequence=n.event_sequence,
        state=n.state,ordering=n.ordering,definition_id=n.definition_id,turn_id=n.turn_id
    FROM scheduled_current_events h JOIN @latest n ON h.record_key=n.record_key
    WHERE h.kind='schedule' AND h.event_sequence<n.event_sequence;
    INSERT INTO scheduled_current_events
    SELECT 'schedule',n.record_key,n.record_id,n.latest_event_id,n.event_sequence,
        n.state,n.ordering,n.definition_id,n.turn_id
    FROM @latest n WHERE NOT EXISTS(SELECT 1 FROM scheduled_current_events h WITH(UPDLOCK,HOLDLOCK)
        WHERE h.kind='schedule' AND h.record_key=n.record_key);
END
/
-- This bounded raw scalar is only a permissive index prefix; the complete
-- typed canonical identity expression remains decisive in the trigger.
ALTER TABLE events ADD occurrence_source_key AS (
    CASE WHEN event_type=N'kernel.scheduling.occurrence'
        THEN CONVERT(nvarchar(36),JSON_VALUE(payload_json,'$.occurrence_id')) COLLATE Latin1_General_100_BIN2_UTF8 END
) PERSISTED
/
CREATE INDEX events_scheduled_occurrence_head ON events(occurrence_source_key,sequence)
/
WITH ranked AS (
    SELECT id,sequence,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1') END AS record_id,
        CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS state,CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'due_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'due_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS ordering,
        CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1') END AS definition_id,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1') END AS turn_id,
        ROW_NUMBER() OVER(PARTITION BY CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1') END ORDER BY sequence DESC) AS current_rank
    FROM events WHERE event_type=N'kernel.scheduling.occurrence'
)
INSERT INTO scheduled_current_events
SELECT 'occurrence',COALESCE(record_id,N'#'),record_id,id,sequence,state,ordering,definition_id,turn_id
FROM ranked WHERE current_rank=1
/
CREATE TRIGGER scheduled_current_occurrence_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    IF NOT EXISTS(SELECT 1 FROM inserted WHERE event_type=N'kernel.scheduling.occurrence') RETURN;
    DECLARE @latest TABLE (
        record_key nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,
        record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
        latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
        event_sequence bigint,
        state nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
        ordering nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
        definition_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
        turn_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8
    );
    WITH ranked AS (
        SELECT id,sequence,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1') END AS record_id,
            CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'state',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS state,CASE WHEN LEN(([__core__].core_json_scalar(payload_json,N'$',N'due_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1<=64 THEN ([__core__].core_json_scalar(payload_json,N'$',N'due_at',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8) END AS ordering,
            CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'definition_id',N'1') END AS definition_id,CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'turn_id',N'1') END AS turn_id,
            ROW_NUMBER() OVER(PARTITION BY CASE WHEN (LEN([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(payload_json,N'$',N'occurrence_id',N'1') END ORDER BY sequence DESC) AS current_rank
        FROM inserted WHERE event_type=N'kernel.scheduling.occurrence'
    )
    INSERT INTO @latest
    SELECT COALESCE(record_id,N'#'),record_id,id,sequence,state,ordering,definition_id,turn_id
    FROM ranked WHERE current_rank=1;
    -- Protect missing ranges as well as existing heads. All rows of this source
    -- statement are excluded: a first multi-row insert is a legitimate creation.
    IF EXISTS(
        SELECT 1 FROM @latest n
        WHERE NOT EXISTS(SELECT 1 FROM scheduled_current_events h WITH(UPDLOCK,HOLDLOCK)
            WHERE h.kind='occurrence' AND h.record_key=n.record_key)
        AND EXISTS(SELECT 1 FROM events e
            WHERE e.event_type=N'kernel.scheduling.occurrence'
            AND NOT EXISTS(SELECT 1 FROM inserted i WHERE i.id=e.id)
            AND ((n.record_id IS NULL AND (CASE WHEN (LEN([__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1') END) IS NULL)
                OR (n.record_id IS NOT NULL AND e.occurrence_source_key=n.record_id
                    AND (CASE WHEN (LEN([__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1')+N'#')-1)=36 AND REGEXP_LIKE([__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1'), '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', 'c') THEN [__core__].core_json_scalar(e.payload_json,N'$',N'occurrence_id',N'1') END)=n.record_id)))
    ) THROW 50034,'Schedule current-event projection is unavailable',1;
    UPDATE h SET latest_event_id=n.latest_event_id,event_sequence=n.event_sequence,
        state=n.state,ordering=n.ordering,definition_id=n.definition_id,turn_id=n.turn_id
    FROM scheduled_current_events h JOIN @latest n ON h.record_key=n.record_key
    WHERE h.kind='occurrence' AND h.event_sequence<n.event_sequence;
    INSERT INTO scheduled_current_events
    SELECT 'occurrence',n.record_key,n.record_id,n.latest_event_id,n.event_sequence,
        n.state,n.ordering,n.definition_id,n.turn_id
    FROM @latest n WHERE NOT EXISTS(SELECT 1 FROM scheduled_current_events h WITH(UPDLOCK,HOLDLOCK)
        WHERE h.kind='occurrence' AND h.record_key=n.record_key);
END
/
CREATE OR ALTER TRIGGER core_changed_49f5c22305a7eb1a ON scheduled_current_events AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
