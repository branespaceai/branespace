-- Read-only inventory membership must not scan completed history per live Job.
CREATE INDEX conversation_agent_turns_job_lookup_idx
    ON conversation_agent_turns(job_id) WHERE job_id IS NOT NULL;

CREATE INDEX jobs_active_work_order_idx
    ON jobs(created_at, id) WHERE state IN ('queued', 'running');

CREATE INDEX conversation_agent_turns_active_work_order_idx
    ON conversation_agent_turns(created_at, turn_id)
    WHERE state IN ('queued', 'running', 'cancellation_requested');
