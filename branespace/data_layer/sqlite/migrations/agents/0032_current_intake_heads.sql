-- Current intake locators, not a second domain state machine (ADR-171/172).
-- Full settled receipt/graph validation belongs to explicit owner inspection.
-- Runtime may only change these derived locators through canonical event insertion.
CREATE TABLE conversation_intake_heads (
    kind TEXT NOT NULL CHECK(kind IN ('routing','pending','occurrence')),
    record_key TEXT NOT NULL,
    record_id TEXT,
    first_event_id TEXT NOT NULL REFERENCES events(id),
    first_sequence INTEGER NOT NULL,
    origin_session_id TEXT,
    session_id TEXT,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    event_sequence INTEGER NOT NULL,
    state TEXT,
    invalid INTEGER NOT NULL CHECK(invalid IN (0,1)),
    candidate INTEGER NOT NULL CHECK(candidate IN (0,1)),
    PRIMARY KEY(kind,record_key)
);
CREATE INDEX intake_current_session
ON conversation_intake_heads(kind,candidate,session_id,first_sequence,record_key);
CREATE INDEX intake_current_origin
ON conversation_intake_heads(kind,candidate,origin_session_id,first_sequence,record_key);
CREATE INDEX intake_current_identity ON conversation_intake_heads(kind,record_id);

CREATE INDEX events_intake_routing_identity ON events((COALESCE(json_type(payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.attempt_id'))),sequence)
WHERE event_type='kernel.profile_routing.attempt.updated';
CREATE INDEX intake_routing_projection ON conversation_routing_attempts(conversation_id,attempt_id)
WHERE state NOT IN ('submitted','failed','outcome_unknown','cancelled');

INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.*, COALESCE(json_type(payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.attempt_id')) AS record_key,
        CASE WHEN json_type(payload_json,'$.attempt_id')='text' AND length(json_extract(payload_json,'$.attempt_id'))=36 THEN json_extract(payload_json,'$.attempt_id') END AS record_id,
        CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END AS session_id,
        ((CASE WHEN json_type(payload_json,'$.attempt_id')='text' AND length(json_extract(payload_json,'$.attempt_id'))=36 THEN json_extract(payload_json,'$.attempt_id') END) IS NULL OR (CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END) IS NULL OR e.source IS NOT 'kernel.profile_routing' OR e.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(payload_json) WHERE key='attempt_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='state')<>1 OR json_type(payload_json,'$.state') IS NOT 'text') AS invalid
    FROM events e WHERE event_type='kernel.profile_routing.attempt.updated'
), summary AS (
    SELECT record_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY record_key
)
SELECT 'routing',s.record_key,l.record_id,f.id,s.first_sequence,o.session_id,l.session_id,
    l.id,l.sequence,json_extract(l.payload_json,'$.state'),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))
        OR COALESCE(json_extract(l.payload_json,'$.state') NOT IN ('submitted','failed','outcome_unknown','cancelled'),1))
FROM summary s JOIN facts f ON f.sequence=s.first_sequence
JOIN facts l ON l.sequence=s.event_sequence
LEFT JOIN facts o ON o.sequence=s.origin_sequence;

CREATE TRIGGER intake_routing_event_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.profile_routing.attempt.updated'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM conversation_intake_heads WHERE kind='routing'
        AND record_key=(COALESCE(json_type(NEW.payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.attempt_id')))
    ) AND EXISTS (
        SELECT 1 FROM events WHERE event_type='kernel.profile_routing.attempt.updated'
        AND (COALESCE(json_type(payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.attempt_id')))=(COALESCE(json_type(NEW.payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.attempt_id')))
        AND sequence<NEW.sequence
    ) THEN RAISE(ABORT,'Current intake locators are unavailable') END;
    INSERT INTO conversation_intake_heads
    VALUES ('routing',COALESCE(json_type(NEW.payload_json,'$.attempt_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.attempt_id')),CASE WHEN json_type(NEW.payload_json,'$.attempt_id')='text' AND length(json_extract(NEW.payload_json,'$.attempt_id'))=36 THEN json_extract(NEW.payload_json,'$.attempt_id') END,
        NEW.id,NEW.sequence,CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,
        CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,NEW.id,NEW.sequence,
        json_extract(NEW.payload_json,'$.state'),((CASE WHEN json_type(NEW.payload_json,'$.attempt_id')='text' AND length(json_extract(NEW.payload_json,'$.attempt_id'))=36 THEN json_extract(NEW.payload_json,'$.attempt_id') END) IS NULL OR (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL OR NEW.source IS NOT 'kernel.profile_routing' OR NEW.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='attempt_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text'),
        (((CASE WHEN json_type(NEW.payload_json,'$.attempt_id')='text' AND length(json_extract(NEW.payload_json,'$.attempt_id'))=36 THEN json_extract(NEW.payload_json,'$.attempt_id') END) IS NULL OR (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL OR NEW.source IS NOT 'kernel.profile_routing' OR NEW.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='attempt_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text') OR COALESCE(json_extract(NEW.payload_json,'$.state') NOT IN ('submitted','failed','outcome_unknown','cancelled'),1)))
    ON CONFLICT(kind,record_key) DO UPDATE SET
        record_id=excluded.record_id,
        origin_session_id=COALESCE(conversation_intake_heads.origin_session_id,excluded.session_id),
        session_id=excluded.session_id,latest_event_id=excluded.latest_event_id,
        event_sequence=excluded.event_sequence,state=excluded.state,
        invalid=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)),
        candidate=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)
            OR COALESCE(excluded.state NOT IN ('submitted','failed','outcome_unknown','cancelled'),1))
    WHERE excluded.event_sequence>conversation_intake_heads.event_sequence;
END;

CREATE INDEX events_intake_pending_identity ON events((COALESCE(json_type(payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.input_id'))),sequence)
WHERE event_type='kernel.conversation_inputs.updated';
CREATE INDEX intake_pending_projection ON conversation_pending_inputs(session_id,input_id)
WHERE state NOT IN ('completed','removed');

INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.*, COALESCE(json_type(payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.input_id')) AS record_key,
        CASE WHEN json_type(payload_json,'$.input_id')='text' AND length(json_extract(payload_json,'$.input_id'))=36 THEN json_extract(payload_json,'$.input_id') END AS record_id,
        CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END AS session_id,
        ((CASE WHEN json_type(payload_json,'$.input_id')='text' AND length(json_extract(payload_json,'$.input_id'))=36 THEN json_extract(payload_json,'$.input_id') END) IS NULL OR (CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END) IS NULL OR e.source IS NOT 'kernel.conversation_inputs' OR (e.actor_id IS NULL OR length(e.actor_id)=0) OR (SELECT count(*) FROM json_each(payload_json) WHERE key='input_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='state')<>1 OR json_type(payload_json,'$.state') IS NOT 'text') AS invalid
    FROM events e WHERE event_type='kernel.conversation_inputs.updated'
), summary AS (
    SELECT record_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY record_key
)
SELECT 'pending',s.record_key,l.record_id,f.id,s.first_sequence,o.session_id,l.session_id,
    l.id,l.sequence,json_extract(l.payload_json,'$.state'),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))
        OR COALESCE(json_extract(l.payload_json,'$.state') NOT IN ('completed','removed'),1))
FROM summary s JOIN facts f ON f.sequence=s.first_sequence
JOIN facts l ON l.sequence=s.event_sequence
LEFT JOIN facts o ON o.sequence=s.origin_sequence;

CREATE TRIGGER intake_pending_event_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.conversation_inputs.updated'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM conversation_intake_heads WHERE kind='pending'
        AND record_key=(COALESCE(json_type(NEW.payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.input_id')))
    ) AND EXISTS (
        SELECT 1 FROM events WHERE event_type='kernel.conversation_inputs.updated'
        AND (COALESCE(json_type(payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.input_id')))=(COALESCE(json_type(NEW.payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.input_id')))
        AND sequence<NEW.sequence
    ) THEN RAISE(ABORT,'Current intake locators are unavailable') END;
    INSERT INTO conversation_intake_heads
    VALUES ('pending',COALESCE(json_type(NEW.payload_json,'$.input_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.input_id')),CASE WHEN json_type(NEW.payload_json,'$.input_id')='text' AND length(json_extract(NEW.payload_json,'$.input_id'))=36 THEN json_extract(NEW.payload_json,'$.input_id') END,
        NEW.id,NEW.sequence,CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,
        CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,NEW.id,NEW.sequence,
        json_extract(NEW.payload_json,'$.state'),((CASE WHEN json_type(NEW.payload_json,'$.input_id')='text' AND length(json_extract(NEW.payload_json,'$.input_id'))=36 THEN json_extract(NEW.payload_json,'$.input_id') END) IS NULL OR (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL OR NEW.source IS NOT 'kernel.conversation_inputs' OR (NEW.actor_id IS NULL OR length(NEW.actor_id)=0) OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='input_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text'),
        (((CASE WHEN json_type(NEW.payload_json,'$.input_id')='text' AND length(json_extract(NEW.payload_json,'$.input_id'))=36 THEN json_extract(NEW.payload_json,'$.input_id') END) IS NULL OR (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL OR NEW.source IS NOT 'kernel.conversation_inputs' OR (NEW.actor_id IS NULL OR length(NEW.actor_id)=0) OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='input_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text') OR COALESCE(json_extract(NEW.payload_json,'$.state') NOT IN ('completed','removed'),1)))
    ON CONFLICT(kind,record_key) DO UPDATE SET
        record_id=excluded.record_id,
        origin_session_id=COALESCE(conversation_intake_heads.origin_session_id,excluded.session_id),
        session_id=excluded.session_id,latest_event_id=excluded.latest_event_id,
        event_sequence=excluded.event_sequence,state=excluded.state,
        invalid=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)),
        candidate=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)
            OR COALESCE(excluded.state NOT IN ('completed','removed'),1))
    WHERE excluded.event_sequence>conversation_intake_heads.event_sequence;
END;

CREATE INDEX events_intake_occurrence_identity ON events((COALESCE(json_type(payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.occurrence_id'))),sequence)
WHERE event_type='kernel.scheduling.occurrence';
CREATE INDEX intake_occurrence_projection ON scheduled_occurrences(session_id,occurrence_id)
WHERE state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped');

INSERT INTO conversation_intake_heads
WITH facts AS (
    SELECT e.*, COALESCE(json_type(payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.occurrence_id')) AS record_key,
        CASE WHEN json_type(payload_json,'$.occurrence_id')='text' AND length(json_extract(payload_json,'$.occurrence_id'))=36 THEN json_extract(payload_json,'$.occurrence_id') END AS record_id,
        CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END AS session_id,
        ((CASE WHEN json_type(payload_json,'$.occurrence_id')='text' AND length(json_extract(payload_json,'$.occurrence_id'))=36 THEN json_extract(payload_json,'$.occurrence_id') END) IS NULL OR (json_type(payload_json,'$.session_id') IS NOT 'null' AND (CASE WHEN json_type(payload_json,'$.session_id')='text' AND length(json_extract(payload_json,'$.session_id'))=36 THEN json_extract(payload_json,'$.session_id') END) IS NULL) OR e.source IS NOT 'kernel.scheduling' OR e.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(payload_json) WHERE key='occurrence_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(payload_json) WHERE key='state')<>1 OR json_type(payload_json,'$.state') IS NOT 'text') AS invalid
    FROM events e WHERE event_type='kernel.scheduling.occurrence'
), summary AS (
    SELECT record_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
        MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
        MAX(invalid) AS invalid,COUNT(DISTINCT actor_id)>1 AS actor_changed
    FROM facts GROUP BY record_key
)
SELECT 'occurrence',s.record_key,l.record_id,f.id,s.first_sequence,o.session_id,l.session_id,
    l.id,l.sequence,json_extract(l.payload_json,'$.state'),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))),
    (s.invalid OR s.actor_changed OR (o.session_id IS NOT NULL AND EXISTS (SELECT 1 FROM facts x WHERE x.record_key=s.record_key AND x.sequence>=s.origin_sequence AND x.session_id IS NOT o.session_id))
        OR COALESCE(json_extract(l.payload_json,'$.state') NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1))
FROM summary s JOIN facts f ON f.sequence=s.first_sequence
JOIN facts l ON l.sequence=s.event_sequence
LEFT JOIN facts o ON o.sequence=s.origin_sequence;

CREATE TRIGGER intake_occurrence_event_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.scheduling.occurrence'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM conversation_intake_heads WHERE kind='occurrence'
        AND record_key=(COALESCE(json_type(NEW.payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.occurrence_id')))
    ) AND EXISTS (
        SELECT 1 FROM events WHERE event_type='kernel.scheduling.occurrence'
        AND (COALESCE(json_type(payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(payload_json,'$.occurrence_id')))=(COALESCE(json_type(NEW.payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.occurrence_id')))
        AND sequence<NEW.sequence
    ) THEN RAISE(ABORT,'Current intake locators are unavailable') END;
    INSERT INTO conversation_intake_heads
    VALUES ('occurrence',COALESCE(json_type(NEW.payload_json,'$.occurrence_id'),'missing')||':'||json_quote(json_extract(NEW.payload_json,'$.occurrence_id')),CASE WHEN json_type(NEW.payload_json,'$.occurrence_id')='text' AND length(json_extract(NEW.payload_json,'$.occurrence_id'))=36 THEN json_extract(NEW.payload_json,'$.occurrence_id') END,
        NEW.id,NEW.sequence,CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,
        CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END,NEW.id,NEW.sequence,
        json_extract(NEW.payload_json,'$.state'),((CASE WHEN json_type(NEW.payload_json,'$.occurrence_id')='text' AND length(json_extract(NEW.payload_json,'$.occurrence_id'))=36 THEN json_extract(NEW.payload_json,'$.occurrence_id') END) IS NULL OR (json_type(NEW.payload_json,'$.session_id') IS NOT 'null' AND (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL) OR NEW.source IS NOT 'kernel.scheduling' OR NEW.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='occurrence_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text'),
        (((CASE WHEN json_type(NEW.payload_json,'$.occurrence_id')='text' AND length(json_extract(NEW.payload_json,'$.occurrence_id'))=36 THEN json_extract(NEW.payload_json,'$.occurrence_id') END) IS NULL OR (json_type(NEW.payload_json,'$.session_id') IS NOT 'null' AND (CASE WHEN json_type(NEW.payload_json,'$.session_id')='text' AND length(json_extract(NEW.payload_json,'$.session_id'))=36 THEN json_extract(NEW.payload_json,'$.session_id') END) IS NULL) OR NEW.source IS NOT 'kernel.scheduling' OR NEW.actor_id IS NOT 'local.node.operator' OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='occurrence_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='session_id')<>1 OR (SELECT count(*) FROM json_each(NEW.payload_json) WHERE key='state')<>1 OR json_type(NEW.payload_json,'$.state') IS NOT 'text') OR COALESCE(json_extract(NEW.payload_json,'$.state') NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1)))
    ON CONFLICT(kind,record_key) DO UPDATE SET
        record_id=excluded.record_id,
        origin_session_id=COALESCE(conversation_intake_heads.origin_session_id,excluded.session_id),
        session_id=excluded.session_id,latest_event_id=excluded.latest_event_id,
        event_sequence=excluded.event_sequence,state=excluded.state,
        invalid=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)),
        candidate=(conversation_intake_heads.invalid OR excluded.invalid
            OR NEW.actor_id IS NOT (SELECT actor_id FROM events WHERE id=conversation_intake_heads.first_event_id)
            OR (conversation_intake_heads.origin_session_id IS NOT NULL AND excluded.session_id IS NOT conversation_intake_heads.origin_session_id)
            OR COALESCE(excluded.state NOT IN ('completed','failed','cancelled','outcome_unknown','skipped'),1))
    WHERE excluded.event_sequence>conversation_intake_heads.event_sequence;
END;

-- First-submission titles: exact typed canonical selectors, independent of intake.
CREATE INDEX events_accepted_conversation ON events(
    (CASE WHEN json_type(payload_json,'$.conversation_id')='text'
      THEN json_extract(payload_json,'$.conversation_id') END),sequence)
WHERE event_type='kernel.conversation.turn.accepted';
CREATE INDEX events_accepted_turn ON events(
    (CASE WHEN json_type(payload_json,'$.turn_id')='text'
      THEN json_extract(payload_json,'$.turn_id') END),sequence)
WHERE event_type='kernel.conversation.turn.accepted';
