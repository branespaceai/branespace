-- Event-derived open-work locators; selected work retains canonical owner validation.
CREATE TABLE conversation_turn_heads (
    record_key nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY,
    conversation_id nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES events(id),
    event_sequence BIGINT NOT NULL,
    state nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8,
    event_count BIGINT NOT NULL,
    invalid INT NOT NULL CHECK(invalid IN (0,1)),
    candidate INT NOT NULL CHECK(candidate IN (0,1))
)
/
CREATE INDEX turn_heads_candidates ON conversation_turn_heads(candidate,record_key)
/
WITH facts AS (SELECT COALESCE(CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 THEN (JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8) END,'#') AS record_key,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 THEN (JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8) END AS conversation_id,
    e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTRING(e.event_type,26,128) AS state,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'schema_version'))=2 AND (JSON_VALUE(e.payload_json,'$.schema_version') COLLATE Latin1_General_100_BIN2_UTF8) IN ('1','2','3') AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'schema_version'))=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'previous_revision'))=2 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'previous_revision'))=1 THEN (JSON_VALUE(e.payload_json,'$.previous_revision') COLLATE Latin1_General_100_BIN2_UTF8) END AS previous_revision FROM events e WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')),
ordered AS (
    SELECT f.*,ROW_NUMBER() OVER(PARTITION BY record_key ORDER BY event_sequence) AS ordinal,
        LAG(state) OVER(PARTITION BY record_key ORDER BY event_sequence) AS previous_state,
        FIRST_VALUE(conversation_id) OVER(PARTITION BY record_key ORDER BY event_sequence) AS origin
    FROM facts f
), checked AS (
    SELECT o.*,CASE WHEN invalid=1 OR conversation_id<>origin OR conversation_id IS NULL
        OR (ordinal=1 AND state<>'accepted')
        OR (ordinal>1 AND (previous_revision IS NULL OR previous_revision<>CAST(ordinal-1 AS nvarchar(32))
            OR NOT ((previous_state='accepted' AND state IN ('dispatch_started','cancelled')) OR (previous_state='dispatch_started' AND state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='agent_run_bound' AND state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='cancellation_requested' AND state IN ('cancelled','failed','outcome_unknown')))))
        OR ordinal>8 THEN 1 ELSE 0 END AS bad
    FROM ordered o
), summary AS (
    SELECT record_key,MAX(event_sequence) AS latest,COUNT(*) AS event_count,MAX(bad) AS invalid
    FROM checked GROUP BY record_key
)
INSERT INTO conversation_turn_heads
SELECT c.record_key,c.conversation_id,c.latest_event_id,c.event_sequence,c.state,s.event_count,s.invalid,
    CASE WHEN s.invalid=1 OR c.state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END
FROM checked c JOIN summary s ON c.record_key=s.record_key AND c.event_sequence=s.latest
/
CREATE TRIGGER turn_head_event_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    -- One event stream order also covers a multi-row INSERT of one turn's lifecycle.
    DECLARE @key nvarchar(128),@conversation nvarchar(128),@id nvarchar(512),@sequence bigint,
        @state nvarchar(128),@invalid int,@previous nvarchar(4000),@count bigint,
        @prior_conversation nvarchar(128),@prior_state nvarchar(128),@prior_invalid int;
    DECLARE turn_events CURSOR LOCAL FAST_FORWARD FOR
        SELECT COALESCE(CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 THEN (JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8) END,'#') AS record_key,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 THEN (JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8) END AS conversation_id,
    e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTRING(e.event_type,26,128) AS state,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.turn_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'turn_id'))=1 AND (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND LEN((JSON_VALUE(e.payload_json,'$.conversation_id') COLLATE Latin1_General_100_BIN2_UTF8)+N'#')-1=36 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'conversation_id'))=1 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'schema_version'))=2 AND (JSON_VALUE(e.payload_json,'$.schema_version') COLLATE Latin1_General_100_BIN2_UTF8) IN ('1','2','3') AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'schema_version'))=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN (SELECT MAX([type]) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'previous_revision'))=2 AND (SELECT COUNT(*) FROM OPENJSON(e.payload_json) WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'previous_revision'))=1 THEN (JSON_VALUE(e.payload_json,'$.previous_revision') COLLATE Latin1_General_100_BIN2_UTF8) END AS previous_revision FROM inserted e
        WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') ORDER BY sequence;
    OPEN turn_events;
    FETCH NEXT FROM turn_events INTO @key,@conversation,@id,@sequence,@state,@invalid,@previous;
    WHILE @@FETCH_STATUS=0
    BEGIN
        SET @count=NULL;
        SELECT @count=event_count,@prior_conversation=conversation_id,@prior_state=state,@prior_invalid=invalid
        FROM conversation_turn_heads WITH(UPDLOCK,HOLDLOCK) WHERE record_key=@key;
        IF @count IS NULL
            INSERT INTO conversation_turn_heads VALUES(@key,@conversation,@id,@sequence,@state,1,
                CASE WHEN @state='accepted' THEN @invalid ELSE 1 END,1);
        ELSE
        BEGIN
            IF @prior_invalid=1 OR @invalid=1 OR @conversation IS NULL OR @conversation<>@prior_conversation OR @previous IS NULL OR @previous<>CONVERT(nvarchar(32),@count) OR @count>=8 OR NOT ((@prior_state='accepted' AND @state IN ('dispatch_started','cancelled')) OR (@prior_state='dispatch_started' AND @state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (@prior_state='agent_run_bound' AND @state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (@prior_state='cancellation_requested' AND @state IN ('cancelled','failed','outcome_unknown'))) SET @invalid=1;
            UPDATE conversation_turn_heads SET latest_event_id=@id,event_sequence=@sequence,state=@state,
                event_count=event_count+1,invalid=@invalid,
                candidate=CASE WHEN @invalid=1 OR @state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END
            WHERE record_key=@key;
        END;
        FETCH NEXT FROM turn_events INTO @key,@conversation,@id,@sequence,@state,@invalid,@previous;
    END;
    CLOSE turn_events;
    DEALLOCATE turn_events;
END
/
CREATE OR ALTER TRIGGER core_changed_fb33a67bc9d88639 ON conversation_turn_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
