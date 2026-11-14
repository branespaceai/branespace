-- Event-derived open-work locator only; work admission still validates canonical facts.
CREATE TABLE conversation_turn_heads (
    record_key TEXT PRIMARY KEY,
    conversation_id TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    event_sequence INTEGER NOT NULL,
    state TEXT,
    event_count INTEGER NOT NULL,
    invalid INTEGER NOT NULL CHECK(invalid IN (0,1)),
    candidate INTEGER NOT NULL CHECK(candidate IN (0,1))
);
CREATE INDEX turn_heads_candidates ON conversation_turn_heads(candidate,record_key);
INSERT INTO conversation_turn_heads
WITH facts AS (SELECT COALESCE(CASE WHEN json_type(e.payload_json,'$.turn_id')='text' AND length(json_extract(e.payload_json,'$.turn_id'))=36 THEN json_extract(e.payload_json,'$.turn_id') END,'#') AS record_key,json_extract(e.payload_json,'$.conversation_id') AS conversation_id,e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTR(e.event_type,26) AS state,CASE WHEN json_type(e.payload_json,'$.turn_id')='text' AND length(json_extract(e.payload_json,'$.turn_id'))=36 AND json_type(e.payload_json,'$.conversation_id')='text' AND length(json_extract(e.payload_json,'$.conversation_id'))=36 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND json_type(e.payload_json,'$.schema_version')='integer' AND json_extract(e.payload_json,'$.schema_version') IN (1,2,3) AND (SELECT count(*) FROM json_each(e.payload_json) WHERE key='turn_id')=1 AND (SELECT count(*) FROM json_each(e.payload_json) WHERE key='conversation_id')=1 THEN 0 ELSE 1 END AS invalid,json_extract(e.payload_json,'$.previous_revision') AS previous_revision FROM events e WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')),
ordered AS (
    SELECT f.*,ROW_NUMBER() OVER(PARTITION BY record_key ORDER BY event_sequence) AS ordinal,
        LAG(state) OVER(PARTITION BY record_key ORDER BY event_sequence) AS previous_state,
        FIRST_VALUE(conversation_id) OVER(PARTITION BY record_key ORDER BY event_sequence) AS origin
    FROM facts f
), checked AS (
    SELECT o.*,CASE WHEN invalid=1 OR conversation_id<>origin OR conversation_id IS NULL
        OR (ordinal=1 AND state<>'accepted')
        OR (ordinal>1 AND (previous_revision IS NULL OR previous_revision<>ordinal-1
            OR NOT ((previous_state='accepted' AND state IN ('dispatch_started','cancelled')) OR (previous_state='dispatch_started' AND state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='agent_run_bound' AND state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (previous_state='cancellation_requested' AND state IN ('cancelled','failed','outcome_unknown')))))
        OR ordinal>8 THEN 1 ELSE 0 END AS bad
    FROM ordered o
), summary AS (
    SELECT record_key,MAX(event_sequence) AS latest,COUNT(*) AS event_count,MAX(bad) AS invalid
    FROM checked GROUP BY record_key
)
SELECT c.record_key,c.conversation_id,c.latest_event_id,c.event_sequence,c.state,s.event_count,s.invalid,
    CASE WHEN s.invalid=1 OR c.state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested') THEN 1 ELSE 0 END
FROM checked c JOIN summary s ON c.record_key=s.record_key AND c.event_sequence=s.latest;
CREATE TRIGGER turn_head_event_insert AFTER INSERT ON events
WHEN NEW.event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')
BEGIN
    INSERT INTO conversation_turn_heads
    SELECT n.record_key,n.conversation_id,n.latest_event_id,n.event_sequence,n.state,1,
        CASE WHEN n.invalid=1 OR n.state<>'accepted' THEN 1 ELSE 0 END,1
    FROM (SELECT COALESCE(CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 THEN json_extract(NEW.payload_json,'$.turn_id') END,'#') AS record_key,json_extract(NEW.payload_json,'$.conversation_id') AS conversation_id,NEW.id AS latest_event_id,NEW.sequence AS event_sequence,SUBSTR(NEW.event_type,26) AS state,CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 AND json_type(NEW.payload_json,'$.conversation_id')='text' AND length(json_extract(NEW.payload_json,'$.conversation_id'))=36 AND NEW.source='kernel.conversation.runtime' AND NEW.actor_id IS NOT NULL AND json_type(NEW.payload_json,'$.schema_version')='integer' AND json_extract(NEW.payload_json,'$.schema_version') IN (1,2,3) AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='turn_id')=1 AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='conversation_id')=1 THEN 0 ELSE 1 END AS invalid,json_extract(NEW.payload_json,'$.previous_revision') AS previous_revision) n WHERE true
    ON CONFLICT(record_key) DO UPDATE SET
        latest_event_id=excluded.latest_event_id,event_sequence=excluded.event_sequence,
        state=excluded.state,event_count=conversation_turn_heads.event_count+1,
        invalid=CASE WHEN conversation_turn_heads.invalid=1
            OR (SELECT invalid FROM (SELECT COALESCE(CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 THEN json_extract(NEW.payload_json,'$.turn_id') END,'#') AS record_key,json_extract(NEW.payload_json,'$.conversation_id') AS conversation_id,NEW.id AS latest_event_id,NEW.sequence AS event_sequence,SUBSTR(NEW.event_type,26) AS state,CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 AND json_type(NEW.payload_json,'$.conversation_id')='text' AND length(json_extract(NEW.payload_json,'$.conversation_id'))=36 AND NEW.source='kernel.conversation.runtime' AND NEW.actor_id IS NOT NULL AND json_type(NEW.payload_json,'$.schema_version')='integer' AND json_extract(NEW.payload_json,'$.schema_version') IN (1,2,3) AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='turn_id')=1 AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='conversation_id')=1 THEN 0 ELSE 1 END AS invalid,json_extract(NEW.payload_json,'$.previous_revision') AS previous_revision))=1
            OR excluded.conversation_id IS NOT conversation_turn_heads.conversation_id
            OR json_extract(NEW.payload_json,'$.previous_revision') IS NOT conversation_turn_heads.event_count
            OR conversation_turn_heads.event_count>=8
            OR NOT ((conversation_turn_heads.state='accepted' AND excluded.state IN ('dispatch_started','cancelled')) OR (conversation_turn_heads.state='dispatch_started' AND excluded.state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='agent_run_bound' AND excluded.state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (conversation_turn_heads.state='cancellation_requested' AND excluded.state IN ('cancelled','failed','outcome_unknown')))
            THEN 1 ELSE 0 END,
        candidate=1;
    UPDATE conversation_turn_heads SET candidate=0
    WHERE record_key=(SELECT record_key FROM (SELECT COALESCE(CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 THEN json_extract(NEW.payload_json,'$.turn_id') END,'#') AS record_key,json_extract(NEW.payload_json,'$.conversation_id') AS conversation_id,NEW.id AS latest_event_id,NEW.sequence AS event_sequence,SUBSTR(NEW.event_type,26) AS state,CASE WHEN json_type(NEW.payload_json,'$.turn_id')='text' AND length(json_extract(NEW.payload_json,'$.turn_id'))=36 AND json_type(NEW.payload_json,'$.conversation_id')='text' AND length(json_extract(NEW.payload_json,'$.conversation_id'))=36 AND NEW.source='kernel.conversation.runtime' AND NEW.actor_id IS NOT NULL AND json_type(NEW.payload_json,'$.schema_version')='integer' AND json_extract(NEW.payload_json,'$.schema_version') IN (1,2,3) AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='turn_id')=1 AND (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='conversation_id')=1 THEN 0 ELSE 1 END AS invalid,json_extract(NEW.payload_json,'$.previous_revision') AS previous_revision))
        AND invalid=0 AND state NOT IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested');
END;
CREATE TRIGGER "sc_conversation_turn_heads_i" BEFORE INSERT ON "conversation_turn_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_conversation_turn_heads_u" BEFORE UPDATE ON "conversation_turn_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
CREATE TRIGGER "sc_conversation_turn_heads_d" BEFORE DELETE ON "conversation_turn_heads" BEGIN UPDATE core_storage_changes SET revision=revision+1 WHERE singleton=1 AND typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775806; SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT,'Core committed clock is unavailable') END; END;
