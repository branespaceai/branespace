-- Inspect foreign-source facts too; source filtering would hide conflicting consent.
CREATE INDEX events_artifact_approval_lineage
    ON events(((payload_json::jsonb->>'approval_id') COLLATE "C"), sequence)
    WHERE event_type = 'kernel.agent.computer_artifact.approval.transitioned';
