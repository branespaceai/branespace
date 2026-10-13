-- Non-unique lookups keep malformed duplicates visible to canonical replay.
-- Mutable authorization, approval, effect and custody truth is never introduced.
CREATE INDEX authorization_history_identity
    ON events(((payload_json::jsonb ->> 'authorization_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'authorization_id') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_history_nested_identity
    ON events(((payload_json::jsonb #>> '{operation_record,authorization_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,authorization_id}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_operation_identity
    ON events(event_type, ((payload_json::jsonb ->> 'operation_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'operation_id') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_operation_nested_identity
    ON events(event_type, ((payload_json::jsonb #>> '{operation_record,operation_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,operation_id}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_connection_history
    ON events(event_type, ((payload_json::jsonb ->> 'connection_id') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb ->> 'connection_id') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_connection_nested_history
    ON events(event_type, ((payload_json::jsonb #>> '{operation_record,connection_id}') COLLATE "C"), sequence)
    WHERE ((payload_json::jsonb #>> '{operation_record,connection_id}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_effect_identity
    ON events(event_type, ((payload_json::jsonb ->> 'effect_id') COLLATE "C"))
    WHERE ((payload_json::jsonb ->> 'effect_id') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_callback_state
    ON events(event_type, ((payload_json::jsonb #>> '{pending_record,state_digest}') COLLATE "C"))
    WHERE ((payload_json::jsonb #>> '{pending_record,state_digest}') COLLATE "C") IS NOT NULL;
CREATE INDEX authorization_binding_history
    ON events(event_type, ((payload_json::jsonb ->> 'binding_digest') COLLATE "C"))
    WHERE ((payload_json::jsonb ->> 'binding_digest') COLLATE "C") IS NOT NULL;
