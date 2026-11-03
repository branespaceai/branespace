ALTER TABLE plugin_lifecycle
    ADD COLUMN activation_event_id TEXT REFERENCES events(id),
    ADD COLUMN activation_event_sequence BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN activation_projection_complete SMALLINT NOT NULL DEFAULT 0,
    ADD CONSTRAINT plugin_activation_complete_ck CHECK (activation_projection_complete IN (0,1)),
    ADD CONSTRAINT plugin_activation_ref_ck CHECK ((activation_event_id IS NULL AND activation_event_sequence=0) OR (activation_event_id IS NOT NULL AND activation_event_sequence>0));
