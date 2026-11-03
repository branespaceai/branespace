ALTER TABLE plugin_lifecycle ADD
    activation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NULL,
    activation_event_sequence BIGINT DEFAULT 0 NOT NULL,
    activation_projection_complete TINYINT DEFAULT 0 NOT NULL,
    CONSTRAINT plugin_activation_event_fk FOREIGN KEY (activation_event_id) REFERENCES events(id),
    CONSTRAINT plugin_activation_complete_ck CHECK (activation_projection_complete IN (0,1)),
    CONSTRAINT plugin_activation_ref_ck CHECK (
        (activation_event_id IS NULL AND activation_event_sequence=0)
        OR (activation_event_id IS NOT NULL AND activation_event_sequence>0)
    )
/
