-- Event-derived open-work locators; selected work retains canonical owner validation.
CREATE TABLE conversation_turn_heads (
    record_key TEXT COLLATE "C" PRIMARY KEY,
    conversation_id TEXT COLLATE "C",
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    event_sequence BIGINT NOT NULL,
    state TEXT COLLATE "C",
    event_count BIGINT NOT NULL,
    invalid INT NOT NULL CHECK(invalid IN (0,1)),
    candidate INT NOT NULL CHECK(candidate IN (0,1))
);
CREATE INDEX turn_heads_candidates ON conversation_turn_heads(candidate,record_key);
INSERT INTO conversation_turn_heads
WITH facts AS (SELECT COALESCE(CASE WHEN json_typeof(e.payload_json::json->'turn_id')='string' AND length((e.payload_json::json->>'turn_id'))=36 AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='turn_id')=1 THEN (e.payload_json::json->>'turn_id') END,'#') AS record_key,
    CASE WHEN json_typeof(e.payload_json::json->'conversation_id')='string' AND length((e.payload_json::json->>'conversation_id'))=36 AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='conversation_id')=1 THEN (e.payload_json::json->>'conversation_id') END AS conversation_id,
    e.id AS latest_event_id,e.sequence AS event_sequence,SUBSTR(e.event_type,26,128) AS state,
    CASE WHEN json_typeof(e.payload_json::json->'turn_id')='string' AND length((e.payload_json::json->>'turn_id'))=36 AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='turn_id')=1 AND json_typeof(e.payload_json::json->'conversation_id')='string' AND length((e.payload_json::json->>'conversation_id'))=36 AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='conversation_id')=1 AND e.source='kernel.conversation.runtime' AND e.actor_id IS NOT NULL AND json_typeof(e.payload_json::json->'schema_version')='number' AND (e.payload_json::json->>'schema_version') ~ '^[0-9]+$' AND (e.payload_json::json->>'schema_version') IN ('1','2','3') AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='schema_version')=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN json_typeof(e.payload_json::json->'previous_revision')='number' AND (e.payload_json::json->>'previous_revision') ~ '^[0-9]+$' AND (SELECT count(*) FROM json_each(e.payload_json::json) WHERE key='previous_revision')=1 THEN (e.payload_json::json->>'previous_revision') END AS previous_revision FROM events e WHERE event_type IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown')),
ordered AS (
    SELECT f.*,ROW_NUMBER() OVER(PARTITION BY record_key ORDER BY event_sequence) AS ordinal,
        LAG(state) OVER(PARTITION BY record_key ORDER BY event_sequence) AS previous_state,
        FIRST_VALUE(conversation_id) OVER(PARTITION BY record_key ORDER BY event_sequence) AS origin
    FROM facts f
), checked AS (
    SELECT o.*,CASE WHEN invalid=1 OR conversation_id<>origin OR conversation_id IS NULL
        OR (ordinal=1 AND state<>'accepted')
        OR (ordinal>1 AND (previous_revision IS NULL OR previous_revision<>CAST(ordinal-1 AS TEXT)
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
CREATE FUNCTION maintain_turn_work_head() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE selected_key text; selected_conversation text; selected_id text;
    selected_sequence bigint; selected_state text; selected_invalid int; selected_previous text;
    prior record; affected bigint;
BEGIN
    IF NEW.event_type NOT IN ('kernel.conversation.turn.accepted','kernel.conversation.turn.dispatch_started','kernel.conversation.turn.agent_run_bound','kernel.conversation.turn.cancellation_requested','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown') THEN RETURN NEW; END IF;
    SELECT COALESCE(CASE WHEN json_typeof(NEW.payload_json::json->'turn_id')='string' AND length((NEW.payload_json::json->>'turn_id'))=36 AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='turn_id')=1 THEN (NEW.payload_json::json->>'turn_id') END,'#') AS record_key,
    CASE WHEN json_typeof(NEW.payload_json::json->'conversation_id')='string' AND length((NEW.payload_json::json->>'conversation_id'))=36 AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='conversation_id')=1 THEN (NEW.payload_json::json->>'conversation_id') END AS conversation_id,
    NEW.id AS latest_event_id,NEW.sequence AS event_sequence,SUBSTR(NEW.event_type,26,128) AS state,
    CASE WHEN json_typeof(NEW.payload_json::json->'turn_id')='string' AND length((NEW.payload_json::json->>'turn_id'))=36 AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='turn_id')=1 AND json_typeof(NEW.payload_json::json->'conversation_id')='string' AND length((NEW.payload_json::json->>'conversation_id'))=36 AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='conversation_id')=1 AND NEW.source='kernel.conversation.runtime' AND NEW.actor_id IS NOT NULL AND json_typeof(NEW.payload_json::json->'schema_version')='number' AND (NEW.payload_json::json->>'schema_version') ~ '^[0-9]+$' AND (NEW.payload_json::json->>'schema_version') IN ('1','2','3') AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='schema_version')=1 THEN 0 ELSE 1 END AS invalid,
    CASE WHEN json_typeof(NEW.payload_json::json->'previous_revision')='number' AND (NEW.payload_json::json->>'previous_revision') ~ '^[0-9]+$' AND (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='previous_revision')=1 THEN (NEW.payload_json::json->>'previous_revision') END AS previous_revision
    INTO selected_key,selected_conversation,selected_id,selected_sequence,selected_state,
        selected_invalid,selected_previous;
    EXECUTE format('SELECT * FROM %I.conversation_turn_heads WHERE record_key=$1 FOR UPDATE',TG_TABLE_SCHEMA)
        INTO prior USING selected_key;
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected=1 THEN
        IF prior.invalid=1 OR selected_invalid=1 OR selected_conversation IS NULL OR selected_conversation IS DISTINCT FROM prior.conversation_id OR selected_previous IS NULL OR selected_previous<>prior.event_count::text OR prior.event_count>=8 OR NOT ((prior.state='accepted' AND selected_state IN ('dispatch_started','cancelled')) OR (prior.state='dispatch_started' AND selected_state IN ('agent_run_bound','cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (prior.state='agent_run_bound' AND selected_state IN ('cancellation_requested','cancelled','completed','failed','outcome_unknown')) OR (prior.state='cancellation_requested' AND selected_state IN ('cancelled','failed','outcome_unknown'))) THEN selected_invalid:=1; END IF;
        EXECUTE format('UPDATE %I.conversation_turn_heads SET latest_event_id=$1,event_sequence=$2,state=$3,event_count=event_count+1,invalid=$4,candidate=$5 WHERE record_key=$6',TG_TABLE_SCHEMA)
        USING selected_id,selected_sequence,selected_state,selected_invalid,
            (selected_invalid=1 OR selected_state IN ('accepted','dispatch_started','agent_run_bound','cancellation_requested'))::int,selected_key;
    ELSE
        EXECUTE format('INSERT INTO %I.conversation_turn_heads VALUES($1,$2,$3,$4,$5,1,$6,1)',TG_TABLE_SCHEMA)
        USING selected_key,selected_conversation,selected_id,selected_sequence,selected_state,
            CASE WHEN selected_state='accepted' THEN selected_invalid ELSE 1 END;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_turn_work_head() FROM PUBLIC;
CREATE TRIGGER turn_head_event_insert AFTER INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_turn_work_head();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON conversation_turn_heads FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
