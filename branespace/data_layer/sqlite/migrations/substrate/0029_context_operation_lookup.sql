-- Candidate discovery uses canonical bindings; selected graph/body checks remain mandatory.
CREATE INDEX events_context_operation_binding
ON events (
    json_extract(payload_json,'$.conversation_id'),
    json_extract(payload_json,'$.model_target.provider_id'),
    json_extract(payload_json,'$.model_target.connection_id'),
    json_extract(payload_json,'$.model_target.model_id'),
    json_extract(payload_json,'$.model_target.revision'),
    json_extract(payload_json,'$.compaction_provider_id'),
    json_extract(payload_json,'$.compaction_revision'),
    json_extract(payload_json,'$.profile_revision'),
    sequence DESC
)
WHERE event_type='kernel.context.operation.started';

-- Conversation membership grows independently of its one resource-ownership fact.
CREATE INDEX resource_owner_participant_lookup
ON relation_participants(target_id,relation_id)
WHERE target_type='brane' AND role='resource';
