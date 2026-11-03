-- Exact typed coordinates retain full comparison; hashes only bound index width.
CREATE INDEX events_context_operation_binding ON events (
    md5(COALESCE((payload_json::jsonb #> '{conversation_id}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{model_target,provider_id}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{model_target,connection_id}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{model_target,model_id}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{model_target,revision}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{compaction_provider_id}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{compaction_revision}')::text,'null')),
    md5(COALESCE((payload_json::jsonb #> '{profile_revision}')::text,'null')),
    sequence DESC
) WHERE event_type='kernel.context.operation.started';
