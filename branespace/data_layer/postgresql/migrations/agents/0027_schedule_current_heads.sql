-- Current canonical event pointers; full native text/null selector semantics remain unchanged.
CREATE TABLE scheduled_current_events (
    kind TEXT COLLATE "C" NOT NULL CHECK(kind IN ('schedule','occurrence')),
    record_key BYTEA NOT NULL CHECK(octet_length(record_key)=32),
    record_id TEXT COLLATE "C",
    latest_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    event_sequence BIGINT NOT NULL,
    state TEXT COLLATE "C",
    ordering TEXT COLLATE "C",
    definition_id TEXT COLLATE "C",
    turn_id TEXT COLLATE "C",
    PRIMARY KEY(kind,record_key)
);
-- Prefixes bound index entries, not accepted canonical values. Readers retain
-- full comparisons, including malformed text and exact timestamp boundaries.
CREATE INDEX scheduled_current_selection ON scheduled_current_events
(kind,left(state,64),left(ordering,64),record_key);
CREATE INDEX scheduled_current_turn ON scheduled_current_events
(kind,left(turn_id,36),left(ordering,64),record_key);
CREATE INDEX events_scheduled_head ON events(event_type,
    (md5(CASE WHEN (payload_json::jsonb->>
        CASE event_type WHEN 'kernel.scheduling.schedule' THEN 'schedule_id' ELSE 'occurrence_id' END)
        IS NULL THEN '0:' ELSE '1:'||(payload_json::jsonb->>
        CASE event_type WHEN 'kernel.scheduling.schedule' THEN 'schedule_id' ELSE 'occurrence_id' END)
        END)),sequence DESC)
WHERE event_type IN ('kernel.scheduling.schedule','kernel.scheduling.occurrence');
INSERT INTO scheduled_current_events
SELECT kind,sha256(convert_to(CASE WHEN record_id IS NULL THEN '0:' ELSE '1:'||record_id END,'UTF8')),
    record_id,id,sequence,payload->>'state',
    payload->>CASE kind WHEN 'schedule' THEN 'next_at' ELSE 'due_at' END,
    payload->>'definition_id',payload->>'turn_id'
FROM (
    SELECT *,ROW_NUMBER() OVER(PARTITION BY kind,record_id ORDER BY sequence DESC) AS rank
    FROM (
        SELECT id,sequence,payload_json::jsonb AS payload,
            CASE event_type WHEN 'kernel.scheduling.schedule' THEN 'schedule' ELSE 'occurrence' END AS kind,
            (payload_json::jsonb->>CASE event_type WHEN 'kernel.scheduling.schedule'
                THEN 'schedule_id' ELSE 'occurrence_id' END) COLLATE "C" AS record_id
        FROM events WHERE event_type IN ('kernel.scheduling.schedule','kernel.scheduling.occurrence')
    ) source
) ranked WHERE rank=1;

CREATE FUNCTION maintain_scheduled_current_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
    selected_kind text; selected_id text; selected_key bytea; retained_id text;
    selected_payload jsonb; affected bigint; represented boolean;
BEGIN
    IF NEW.event_type NOT IN ('kernel.scheduling.schedule','kernel.scheduling.occurrence') THEN
        RETURN NEW;
    END IF;
    selected_kind:=CASE NEW.event_type WHEN 'kernel.scheduling.schedule' THEN 'schedule' ELSE 'occurrence' END;
    selected_payload:=NEW.payload_json::jsonb;
    selected_id:=selected_payload->>(selected_kind||'_id');
    selected_key:=sha256(convert_to(CASE WHEN selected_id IS NULL THEN '0:' ELSE '1:'||selected_id END,'UTF8'));
    EXECUTE format('SELECT record_id FROM %I.scheduled_current_events WHERE kind=$1 AND record_key=$2 FOR UPDATE',TG_TABLE_SCHEMA)
    INTO retained_id USING selected_kind,selected_key;
    GET DIAGNOSTICS affected=ROW_COUNT;
    IF affected=1 AND retained_id COLLATE "C" IS DISTINCT FROM selected_id COLLATE "C" THEN
        RAISE EXCEPTION 'Schedule current-event identity differs';
    END IF;
    IF affected=0 THEN
        EXECUTE format(
            'SELECT EXISTS(SELECT 1 FROM %I.events WHERE event_type=$1 AND id<>$2 AND '
            'event_type IN (''kernel.scheduling.schedule'',''kernel.scheduling.occurrence'') AND '
            'md5(CASE WHEN (payload_json::jsonb->>CASE event_type '
            'WHEN ''kernel.scheduling.schedule'' THEN ''schedule_id'' ELSE ''occurrence_id'' END) '
            'IS NULL THEN ''0:'' ELSE ''1:''||(payload_json::jsonb->>CASE event_type '
            'WHEN ''kernel.scheduling.schedule'' THEN ''schedule_id'' ELSE ''occurrence_id'' END) END)=$3 '
            'AND (payload_json::jsonb->>CASE event_type WHEN ''kernel.scheduling.schedule'' '
            'THEN ''schedule_id'' ELSE ''occurrence_id'' END) COLLATE "C" IS NOT DISTINCT FROM $4 COLLATE "C")',
            TG_TABLE_SCHEMA) INTO represented USING NEW.event_type,NEW.id,
                md5(CASE WHEN selected_id IS NULL THEN '0:' ELSE '1:'||selected_id END),selected_id;
        IF represented THEN RAISE EXCEPTION 'Schedule current-event projection is unavailable'; END IF;
    END IF;
    EXECUTE format(
        'INSERT INTO %I.scheduled_current_events AS retained VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) '
        'ON CONFLICT(kind,record_key) DO UPDATE SET latest_event_id=excluded.latest_event_id, '
        'event_sequence=excluded.event_sequence,state=excluded.state,ordering=excluded.ordering, '
        'definition_id=excluded.definition_id,turn_id=excluded.turn_id '
        'WHERE retained.record_id IS NOT DISTINCT FROM excluded.record_id '
        'AND excluded.event_sequence>retained.event_sequence',TG_TABLE_SCHEMA)
    USING selected_kind,selected_key,selected_id,NEW.id,NEW.sequence,selected_payload->>'state',
        selected_payload->>CASE selected_kind WHEN 'schedule' THEN 'next_at' ELSE 'due_at' END,
        selected_payload->>'definition_id',selected_payload->>'turn_id';
    -- An absent head can race another writer. Prove the full identity after
    -- conflict settlement; digest equality alone never authorizes sharing.
    EXECUTE format('SELECT record_id FROM %I.scheduled_current_events WHERE kind=$1 AND record_key=$2',TG_TABLE_SCHEMA)
    INTO retained_id USING selected_kind,selected_key;
    IF retained_id COLLATE "C" IS DISTINCT FROM selected_id COLLATE "C" THEN
        RAISE EXCEPTION 'Schedule current-event identity differs';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_scheduled_current_event() FROM PUBLIC;
CREATE TRIGGER scheduled_current_event_source AFTER INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_scheduled_current_event();
