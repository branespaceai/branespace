-- Current activation is derived from canonical success/failure events.
-- The explicit migration owner backfills before marking each row complete.
ALTER TABLE plugin_lifecycle ADD COLUMN activation_event_id TEXT REFERENCES events(id);
ALTER TABLE plugin_lifecycle ADD COLUMN activation_event_sequence INTEGER NOT NULL DEFAULT 0 CHECK (activation_event_sequence >= 0);
ALTER TABLE plugin_lifecycle ADD COLUMN activation_projection_complete INTEGER NOT NULL DEFAULT 0 CHECK (
    activation_projection_complete IN (0,1) AND (
        (activation_event_id IS NULL AND activation_event_sequence=0)
        OR (activation_event_id IS NOT NULL AND activation_event_sequence>0)
    )
);
