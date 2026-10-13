-- Exact binding lookup for host recipient rejections; receipts remain canonical events.
CREATE INDEX events_authorization_recipient_binding_lookup
    ON events (event_type, ((payload_json::jsonb->>'authorization_binding_digest') COLLATE "C"), sequence);
