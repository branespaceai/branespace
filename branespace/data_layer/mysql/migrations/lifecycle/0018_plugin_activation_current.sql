ALTER TABLE plugin_lifecycle
    ADD COLUMN activation_event_id VARCHAR(512) NULL,
    ADD COLUMN activation_event_sequence BIGINT DEFAULT 0 NOT NULL,
    ADD COLUMN activation_projection_complete TINYINT DEFAULT 0 NOT NULL,
    ADD CONSTRAINT plugin_activation_event_fk FOREIGN KEY (activation_event_id) REFERENCES events(id),
    ADD CONSTRAINT plugin_activation_complete_ck CHECK (activation_projection_complete IN (0,1)),
    ADD CONSTRAINT plugin_activation_ref_ck CHECK (
        (activation_event_id IS NULL AND activation_event_sequence=0)
        OR (activation_event_id IS NOT NULL AND activation_event_sequence>0)
    )
/
