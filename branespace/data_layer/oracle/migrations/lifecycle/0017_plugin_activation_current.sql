BEGIN
    EXECUTE IMMEDIATE 'ALTER TABLE plugin_lifecycle ADD (activation_event_id VARCHAR2(512 CHAR) NULL,     activation_event_sequence NUMBER(19) DEFAULT 0 NOT NULL,     activation_projection_complete NUMBER(1) DEFAULT 0 NOT NULL,     CONSTRAINT plugin_activation_event_fk FOREIGN KEY (activation_event_id) REFERENCES events(id),     CONSTRAINT plugin_activation_complete_ck CHECK (activation_projection_complete IN (0,1)),     CONSTRAINT plugin_activation_ref_ck CHECK (         (activation_event_id IS NULL AND activation_event_sequence=0)         OR (activation_event_id IS NOT NULL AND activation_event_sequence>0)     ))';
    EXECUTE IMMEDIATE 'ALTER TRIGGER ORACLE_CHANGED_6460258AD313 COMPILE';
END;
/
