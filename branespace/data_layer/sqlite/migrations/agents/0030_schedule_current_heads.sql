-- Private current-event lookup; canonical schedule events remain authoritative.
-- JSON-encoded keys retain malformed/null identities for normal consumer rejection.
CREATE TABLE scheduled_current_events (
    kind TEXT NOT NULL CHECK (kind IN ('schedule','occurrence')),
    record_key TEXT NOT NULL,
    record_id,
    latest_event_id TEXT NOT NULL REFERENCES events(id),
    event_sequence INTEGER NOT NULL CHECK (typeof(event_sequence)='integer'),
    state,
    ordering,
    definition_id,
    turn_id,
    PRIMARY KEY (kind,record_key)
);
CREATE INDEX scheduled_current_selection
ON scheduled_current_events(kind,state,ordering,record_id);
CREATE INDEX scheduled_current_turn
ON scheduled_current_events(kind,turn_id,ordering,record_id);

CREATE INDEX events_scheduled_schedule_head
ON events(json_quote(json_extract(payload_json,'$.schedule_id')),sequence DESC)
WHERE event_type='kernel.scheduling.schedule';
INSERT INTO scheduled_current_events
SELECT 'schedule',record_key,json_extract(payload_json,'$.schedule_id'),id,sequence,
    json_extract(payload_json,'$.state'),json_extract(payload_json,'$.next_at'),
    json_extract(payload_json,'$.definition_id'),json_extract(payload_json,'$.turn_id')
FROM (
    SELECT id,sequence,payload_json,
        json_quote(json_extract(payload_json,'$.schedule_id')) AS record_key,
        ROW_NUMBER() OVER (
            PARTITION BY json_quote(json_extract(payload_json,'$.schedule_id'))
            ORDER BY sequence DESC) AS rank
    FROM events WHERE event_type='kernel.scheduling.schedule'
) WHERE rank=1;
CREATE TRIGGER scheduled_current_schedule_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.scheduling.schedule'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM scheduled_current_events WHERE kind='schedule'
        AND record_key=json_quote(json_extract(NEW.payload_json,'$.schedule_id'))
    ) AND EXISTS (
        SELECT 1 FROM events WHERE event_type='kernel.scheduling.schedule'
        AND json_quote(json_extract(payload_json,'$.schedule_id'))=
            json_quote(json_extract(NEW.payload_json,'$.schedule_id'))
        AND id<>NEW.id
    ) THEN RAISE(ABORT,'Schedule current-event projection is unavailable') END;
    INSERT INTO scheduled_current_events
    VALUES ('schedule',json_quote(json_extract(NEW.payload_json,'$.schedule_id')),
        json_extract(NEW.payload_json,'$.schedule_id'),NEW.id,NEW.sequence,
        json_extract(NEW.payload_json,'$.state'),json_extract(NEW.payload_json,'$.next_at'),
        json_extract(NEW.payload_json,'$.definition_id'),json_extract(NEW.payload_json,'$.turn_id'))
    ON CONFLICT (kind,record_key) DO UPDATE SET
        record_id=excluded.record_id,latest_event_id=excluded.latest_event_id,
        event_sequence=excluded.event_sequence,state=excluded.state,ordering=excluded.ordering,
        definition_id=excluded.definition_id,turn_id=excluded.turn_id
    WHERE excluded.event_sequence>scheduled_current_events.event_sequence;
END;

CREATE INDEX events_scheduled_occurrence_head
ON events(json_quote(json_extract(payload_json,'$.occurrence_id')),sequence DESC)
WHERE event_type='kernel.scheduling.occurrence';
INSERT INTO scheduled_current_events
SELECT 'occurrence',record_key,json_extract(payload_json,'$.occurrence_id'),id,sequence,
    json_extract(payload_json,'$.state'),json_extract(payload_json,'$.due_at'),
    json_extract(payload_json,'$.definition_id'),json_extract(payload_json,'$.turn_id')
FROM (
    SELECT id,sequence,payload_json,
        json_quote(json_extract(payload_json,'$.occurrence_id')) AS record_key,
        ROW_NUMBER() OVER (
            PARTITION BY json_quote(json_extract(payload_json,'$.occurrence_id'))
            ORDER BY sequence DESC) AS rank
    FROM events WHERE event_type='kernel.scheduling.occurrence'
) WHERE rank=1;
CREATE TRIGGER scheduled_current_occurrence_insert AFTER INSERT ON events
WHEN NEW.event_type='kernel.scheduling.occurrence'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM scheduled_current_events WHERE kind='occurrence'
        AND record_key=json_quote(json_extract(NEW.payload_json,'$.occurrence_id'))
    ) AND EXISTS (
        SELECT 1 FROM events WHERE event_type='kernel.scheduling.occurrence'
        AND json_quote(json_extract(payload_json,'$.occurrence_id'))=
            json_quote(json_extract(NEW.payload_json,'$.occurrence_id'))
        AND id<>NEW.id
    ) THEN RAISE(ABORT,'Schedule current-event projection is unavailable') END;
    INSERT INTO scheduled_current_events
    VALUES ('occurrence',json_quote(json_extract(NEW.payload_json,'$.occurrence_id')),
        json_extract(NEW.payload_json,'$.occurrence_id'),NEW.id,NEW.sequence,
        json_extract(NEW.payload_json,'$.state'),json_extract(NEW.payload_json,'$.due_at'),
        json_extract(NEW.payload_json,'$.definition_id'),json_extract(NEW.payload_json,'$.turn_id'))
    ON CONFLICT (kind,record_key) DO UPDATE SET
        record_id=excluded.record_id,latest_event_id=excluded.latest_event_id,
        event_sequence=excluded.event_sequence,state=excluded.state,ordering=excluded.ordering,
        definition_id=excluded.definition_id,turn_id=excluded.turn_id
    WHERE excluded.event_sequence>scheduled_current_events.event_sequence;
END;
