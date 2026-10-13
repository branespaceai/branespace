-- Indexed canonical lifecycle lookups keep ordinary authority reads target-scoped.
-- 0102 local_node_event_lookup already indexes (event_type, binding_id, sequence).

CREATE INDEX shell_binding_registered_binding_brane_id_idx ON events (json_extract(payload_json, '$.binding_brane_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_request_id_idx ON events (json_extract(payload_json, '$.registration_request_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_registration_grant_id_idx ON events (json_extract(payload_json, '$.registration_grant_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_registered_installation_id_idx ON events (json_extract(payload_json, '$.installation_id'), created_at DESC, json_extract(payload_json, '$.binding_id'))
    WHERE event_type = 'kernel.local_shell_browser_binding.registered.v1';

CREATE INDEX shell_binding_revoked_revocation_request_id_idx ON events (json_extract(payload_json, '$.revocation_request_id'), sequence)
    WHERE event_type = 'kernel.local_shell_browser_binding.revoked.v1';
