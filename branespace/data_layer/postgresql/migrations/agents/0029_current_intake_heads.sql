-- Protected structural locators; selected owners retain full domain validation.
CREATE TABLE conversation_intake_heads (
    kind TEXT COLLATE "C" NOT NULL CHECK(kind IN ('routing','pending','occurrence')),
    coordinate_key BYTEA NOT NULL CHECK(octet_length(coordinate_key)=32),
    record_key TEXT COLLATE "C" NOT NULL,
    record_id TEXT COLLATE "C" CHECK(record_id IS NULL OR length(record_id)=36),
    first_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    first_sequence BIGINT NOT NULL CHECK(first_sequence>0),
    origin_session_id TEXT COLLATE "C" CHECK(origin_session_id IS NULL OR length(origin_session_id)=36),
    session_id TEXT COLLATE "C" CHECK(session_id IS NULL OR length(session_id)=36),
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    event_sequence BIGINT NOT NULL CHECK(event_sequence>=first_sequence),
    state TEXT COLLATE "C",
    invalid SMALLINT NOT NULL CHECK(invalid IN (0,1)),
    candidate SMALLINT NOT NULL CHECK(candidate IN (0,1)),
    PRIMARY KEY(kind,coordinate_key)
);
CREATE INDEX intake_current_session ON conversation_intake_heads(kind,candidate,session_id,first_sequence,coordinate_key);
CREATE INDEX intake_current_origin ON conversation_intake_heads(kind,candidate,origin_session_id,first_sequence,coordinate_key);
CREATE INDEX intake_current_identity ON conversation_intake_heads(kind,record_id);
CREATE INDEX intake_routing_projection ON conversation_routing_attempts(conversation_id)
WHERE state NOT IN ('submitted','failed','outcome_unknown','cancelled');
CREATE INDEX intake_pending_projection ON conversation_pending_inputs(session_id)
WHERE state NOT IN ('completed','removed');
CREATE INDEX intake_occurrence_projection ON scheduled_occurrences(session_id)
WHERE state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped');
CREATE INDEX events_intake_identity ON events(event_type,
    (md5(COALESCE(jsonb_typeof(payload_json::jsonb->CASE event_type
        WHEN 'kernel.profile_routing.attempt.updated' THEN 'attempt_id'
        WHEN 'kernel.conversation_inputs.updated' THEN 'input_id' ELSE 'occurrence_id' END),'missing')
        ||':'||COALESCE((payload_json::jsonb->CASE event_type
        WHEN 'kernel.profile_routing.attempt.updated' THEN 'attempt_id'
        WHEN 'kernel.conversation_inputs.updated' THEN 'input_id' ELSE 'occurrence_id' END)::text,'null'))),sequence)
WHERE event_type IN ('kernel.profile_routing.attempt.updated','kernel.conversation_inputs.updated','kernel.scheduling.occurrence');

INSERT INTO conversation_intake_heads
WITH raw AS (
    SELECT e.*,payload_json::jsonb AS payload,
        CASE event_type WHEN 'kernel.profile_routing.attempt.updated' THEN 'routing'
            WHEN 'kernel.conversation_inputs.updated' THEN 'pending' ELSE 'occurrence' END AS kind,
        CASE event_type WHEN 'kernel.profile_routing.attempt.updated' THEN 'attempt_id'
            WHEN 'kernel.conversation_inputs.updated' THEN 'input_id' ELSE 'occurrence_id' END AS identity_field,
        CASE event_type WHEN 'kernel.profile_routing.attempt.updated' THEN 'kernel.profile_routing'
            WHEN 'kernel.conversation_inputs.updated' THEN 'kernel.conversation_inputs' ELSE 'kernel.scheduling' END AS expected_source
    FROM events e WHERE event_type IN ('kernel.profile_routing.attempt.updated','kernel.conversation_inputs.updated','kernel.scheduling.occurrence')
), selected AS (
    SELECT *,COALESCE(jsonb_typeof(payload->identity_field),'missing')||':'||COALESCE((payload->identity_field)::text,'null') AS record_key,
        CASE WHEN jsonb_typeof(payload->identity_field)='string' AND length(payload->>identity_field)=36 THEN payload->>identity_field END AS record_id,
        CASE WHEN jsonb_typeof(payload->'session_id')='string' AND length(payload->>'session_id')=36 THEN payload->>'session_id' END AS session_id,
        CASE WHEN jsonb_typeof(payload->'state')='string' THEN payload->>'state' END AS state
    FROM raw
), facts AS (
    SELECT *, (record_id IS NULL OR (session_id IS NULL AND (kind<>'occurrence' OR jsonb_typeof(payload->'session_id') IS DISTINCT FROM 'null'))
        OR source IS DISTINCT FROM expected_source
        OR CASE WHEN kind='pending' THEN actor_id IS NULL OR length(actor_id)=0 ELSE actor_id IS DISTINCT FROM 'local.node.operator' END
        OR (SELECT count(*) FROM json_each(payload_json::json) WHERE key=identity_field)<>1
        OR (SELECT count(*) FROM json_each(payload_json::json) WHERE key='session_id')<>1
        OR (SELECT count(*) FROM json_each(payload_json::json) WHERE key='state')<>1
        OR jsonb_typeof(payload->'state') IS DISTINCT FROM 'string') AS invalid
    FROM selected
), summary AS (
    SELECT kind,record_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        bool_or(invalid) OR count(DISTINCT actor_id)>1 AS invalid
    FROM facts GROUP BY kind,record_key
), heads AS (
    SELECT s.kind,s.record_key,l.record_id,f.id AS first_event_id,s.first_sequence,o.session_id AS origin_session_id,
        l.session_id,l.id AS latest_event_id,l.sequence AS event_sequence,l.state,
        s.invalid OR (o.session_id IS NOT NULL AND EXISTS(SELECT 1 FROM facts x
            WHERE x.kind=s.kind AND x.record_key=s.record_key AND x.sequence>=s.origin_sequence
            AND x.session_id IS DISTINCT FROM o.session_id)) AS invalid
    FROM summary s JOIN facts f ON f.sequence=s.first_sequence JOIN facts l ON l.sequence=s.event_sequence
    LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
SELECT kind,sha256(convert_to(record_key,'UTF8')),record_key,record_id,first_event_id,first_sequence,
    origin_session_id,session_id,latest_event_id,event_sequence,state,invalid::int,
    (invalid OR COALESCE(CASE kind WHEN 'routing' THEN state NOT IN ('submitted','failed','outcome_unknown','cancelled')
        WHEN 'pending' THEN state NOT IN ('completed','removed')
        ELSE state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped') END,TRUE))::int
FROM heads;

CREATE FUNCTION maintain_current_intake_head() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE selected_kind text; identity_field text; expected_source text; terminal text[];
        payload jsonb; full_key text; selected_key bytea; selected_id text; selected_session text; selected_state text;
        invalid boolean; retained_key text; affected bigint; represented boolean;
BEGIN
    IF NEW.event_type='kernel.profile_routing.attempt.updated' THEN
        selected_kind:='routing'; identity_field:='attempt_id'; expected_source:='kernel.profile_routing';
        terminal:=ARRAY['submitted','failed','outcome_unknown','cancelled'];
    ELSIF NEW.event_type='kernel.conversation_inputs.updated' THEN
        selected_kind:='pending'; identity_field:='input_id'; expected_source:='kernel.conversation_inputs';
        terminal:=ARRAY['completed','removed'];
    ELSIF NEW.event_type='kernel.scheduling.occurrence' THEN
        selected_kind:='occurrence'; identity_field:='occurrence_id'; expected_source:='kernel.scheduling';
        terminal:=ARRAY['completed','failed','cancelled','outcome_unknown','skipped'];
    ELSE RETURN NEW;
    END IF;
    payload:=NEW.payload_json::jsonb;
    full_key:=COALESCE(jsonb_typeof(payload->identity_field),'missing')||':'||COALESCE((payload->identity_field)::text,'null');
    selected_key:=sha256(convert_to(full_key,'UTF8'));
    selected_id:=CASE WHEN jsonb_typeof(payload->identity_field)='string' AND length(payload->>identity_field)=36 THEN payload->>identity_field END;
    selected_session:=CASE WHEN jsonb_typeof(payload->'session_id')='string' AND length(payload->>'session_id')=36 THEN payload->>'session_id' END;
    selected_state:=CASE WHEN jsonb_typeof(payload->'state')='string' THEN payload->>'state' END;
    invalid:=selected_id IS NULL OR (selected_session IS NULL AND (selected_kind<>'occurrence' OR jsonb_typeof(payload->'session_id') IS DISTINCT FROM 'null'))
        OR NEW.source IS DISTINCT FROM expected_source
        OR CASE WHEN selected_kind='pending' THEN NEW.actor_id IS NULL OR length(NEW.actor_id)=0 ELSE NEW.actor_id IS DISTINCT FROM 'local.node.operator' END
        OR (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key=identity_field)<>1
        OR (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='session_id')<>1
        OR (SELECT count(*) FROM json_each(NEW.payload_json::json) WHERE key='state')<>1
        OR jsonb_typeof(payload->'state') IS DISTINCT FROM 'string';
    EXECUTE format('SELECT record_key FROM %I.conversation_intake_heads WHERE kind=$1 AND coordinate_key=$2 FOR UPDATE',TG_TABLE_SCHEMA)
        INTO retained_key USING selected_kind,selected_key;
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected=1 AND retained_key COLLATE "C" IS DISTINCT FROM full_key COLLATE "C" THEN
        RAISE EXCEPTION 'Current intake locator identity differs';
    ELSIF affected=0 THEN
        EXECUTE format(
            'SELECT EXISTS(SELECT 1 FROM %I.events WHERE event_type=$1 AND sequence<$2 AND '
            'event_type IN (''kernel.profile_routing.attempt.updated'',''kernel.conversation_inputs.updated'',''kernel.scheduling.occurrence'') AND '
            'md5(COALESCE(jsonb_typeof(payload_json::jsonb->CASE event_type '
            'WHEN ''kernel.profile_routing.attempt.updated'' THEN ''attempt_id'' '
            'WHEN ''kernel.conversation_inputs.updated'' THEN ''input_id'' ELSE ''occurrence_id'' END),''missing'')'
            '||'':''||COALESCE((payload_json::jsonb->CASE event_type WHEN ''kernel.profile_routing.attempt.updated'' THEN ''attempt_id'' '
            'WHEN ''kernel.conversation_inputs.updated'' THEN ''input_id'' ELSE ''occurrence_id'' END)::text,''null''))=$3 '
            'AND COALESCE(jsonb_typeof(payload_json::jsonb->$4),''missing'')||'':''||COALESCE((payload_json::jsonb->$4)::text,''null'')=$5)',TG_TABLE_SCHEMA)
            INTO represented USING NEW.event_type,NEW.sequence,md5(full_key),identity_field,full_key;
        IF represented THEN RAISE EXCEPTION 'Current intake locators are unavailable'; END IF;
    END IF;
    EXECUTE format(
        'INSERT INTO %I.conversation_intake_heads AS retained VALUES($1,$2,$3,$4,$5,$6,$7,$7,$5,$6,$8,$9::int,($9 OR COALESCE(NOT($8=ANY($11)),TRUE))::int) '
        'ON CONFLICT(kind,coordinate_key) DO UPDATE SET record_id=excluded.record_id, '
        'origin_session_id=COALESCE(retained.origin_session_id,excluded.session_id),session_id=excluded.session_id, '
        'latest_event_id=excluded.latest_event_id,event_sequence=excluded.event_sequence,state=excluded.state, '
        'invalid=(retained.invalid=1 OR excluded.invalid=1 OR $10 IS DISTINCT FROM '
        '(SELECT actor_id FROM %I.events WHERE id=retained.first_event_id) OR '
        '(retained.origin_session_id IS NOT NULL AND excluded.session_id IS DISTINCT FROM retained.origin_session_id))::int, '
        'candidate=(retained.invalid=1 OR excluded.invalid=1 OR $10 IS DISTINCT FROM '
        '(SELECT actor_id FROM %I.events WHERE id=retained.first_event_id) OR '
        '(retained.origin_session_id IS NOT NULL AND excluded.session_id IS DISTINCT FROM retained.origin_session_id) '
        'OR COALESCE(NOT(excluded.state=ANY($11)),TRUE))::int '
        'WHERE retained.record_key=excluded.record_key AND excluded.event_sequence>retained.event_sequence',
        TG_TABLE_SCHEMA,TG_TABLE_SCHEMA,TG_TABLE_SCHEMA)
        USING selected_kind,selected_key,full_key,selected_id,NEW.id,NEW.sequence,selected_session,selected_state,invalid,NEW.actor_id,terminal;
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'Current intake locator update differs'; END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_current_intake_head() FROM PUBLIC;
CREATE TRIGGER current_intake_event_source AFTER INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_current_intake_head();

-- Bound UUID prefixes select candidates; the title reader preserves full equality.
CREATE INDEX events_accepted_conversation ON events
((left(CASE WHEN jsonb_typeof(payload_json::jsonb->'conversation_id')='string' THEN payload_json::jsonb->>'conversation_id' END,36)),sequence)
WHERE event_type='kernel.conversation.turn.accepted';
CREATE INDEX events_accepted_turn ON events
((left(CASE WHEN jsonb_typeof(payload_json::jsonb->'turn_id')='string' THEN payload_json::jsonb->>'turn_id' END,36)),sequence)
WHERE event_type='kernel.conversation.turn.accepted';
