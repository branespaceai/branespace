-- Selection history is canonical; these indexes provide exact bounded lookups.
CREATE INDEX external_authorization_selection_lineage
    ON events(((payload_json::jsonb ->> 'slot_digest') COLLATE "C"), sequence)
    WHERE event_type IN (
        'kernel.connection_authorization.oauth.client_registration_selection.published',
        'kernel.connection_authorization.oauth.client_registration_selection.cleared'
    );

CREATE UNIQUE INDEX external_authorization_selection_identity
    ON events(((payload_json::jsonb ->> 'selection_id') COLLATE "C"))
    WHERE event_type = 'kernel.connection_authorization.oauth.client_registration_selection.published';
