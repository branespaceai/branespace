-- Native shared challenge custody for the existing ADR-123/125/159 profiles.
CREATE TABLE agent_run_sequential_supervised_challenges (
    schema_id TEXT COLLATE "C" NOT NULL,
    schema_version BIGINT NOT NULL,
    challenge_id TEXT COLLATE "C" PRIMARY KEY,
    invocation_id TEXT COLLATE "C" NOT NULL UNIQUE,
    execution_profile TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL,
    actor_id TEXT COLLATE "C" NOT NULL,
    command_name TEXT COLLATE "C" NOT NULL,
    command_origin TEXT COLLATE "C" NOT NULL,
    authority_scope TEXT COLLATE "C" NOT NULL,
    presenter_id TEXT COLLATE "C" NOT NULL,
    approval_method TEXT COLLATE "C" NOT NULL,
    warning_id TEXT COLLATE "C" NOT NULL,
    presenter_nonce TEXT COLLATE "C" NOT NULL UNIQUE,
    presenter_session_id TEXT COLLATE "C",
    host_generation_id TEXT COLLATE "C" NOT NULL,
    agent_provider_id TEXT COLLATE "C" NOT NULL,
    agent_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    agent_runtime_artifact_revision TEXT COLLATE "C" NOT NULL,
    model_provider_id TEXT COLLATE "C" NOT NULL,
    model_provider_plugin_id TEXT COLLATE "C" NOT NULL,
    model_id TEXT COLLATE "C" NOT NULL,
    model_provider_class TEXT COLLATE "C" NOT NULL,
    model_data_egress_class TEXT COLLATE "C" NOT NULL,
    memory_mode TEXT COLLATE "C" NOT NULL,
    memory_plugin_id TEXT COLLATE "C",
    memory_recall_provider_id TEXT COLLATE "C",
    memory_observe_provider_id TEXT COLLATE "C",
    memory_scope_id TEXT COLLATE "C",
    resource_reference TEXT COLLATE "C" NOT NULL,
    resource_descriptor_digest TEXT COLLATE "C" NOT NULL,
    principal_class TEXT COLLATE "C" NOT NULL,
    agent_binding_digest TEXT COLLATE "C" NOT NULL,
    computer_binding_digest TEXT COLLATE "C" NOT NULL,
    physical_resource_lock_id TEXT COLLATE "C" NOT NULL,
    policy_digest TEXT COLLATE "C" NOT NULL,
    limits_digest TEXT COLLATE "C" NOT NULL,
    predicate_count BIGINT NOT NULL,
    computer_output_flow_id TEXT COLLATE "C" NOT NULL,
    concurrency BIGINT NOT NULL,
    plan_commitment TEXT COLLATE "C" NOT NULL UNIQUE,
    fingerprint TEXT COLLATE "C" NOT NULL,
    request_schema_id TEXT COLLATE "C" NOT NULL,
    computer_allowance BIGINT NOT NULL,
    delegation_lifetime_seconds BIGINT NOT NULL,
    issued_at TEXT COLLATE "C" NOT NULL,
    expires_at TEXT COLLATE "C" NOT NULL,
    state_changed_at TEXT COLLATE "C" NOT NULL,
    approved_at TEXT COLLATE "C",
    consumed_at TEXT COLLATE "C",
    job_id TEXT COLLATE "C" UNIQUE REFERENCES jobs(id) DEFERRABLE INITIALLY DEFERRED,
    run_id TEXT COLLATE "C" UNIQUE REFERENCES runs(id) DEFERRABLE INITIALLY DEFERRED,
    delegation_id TEXT COLLATE "C" UNIQUE REFERENCES agent_run_sequential_delegations(delegation_id) DEFERRABLE INITIALLY DEFERRED,
    invalidation_code TEXT COLLATE "C",
    response_construction_json TEXT COLLATE "C",
    response_construction_display_digest TEXT COLLATE "C",
    remote_channel_json TEXT COLLATE "C",
    CHECK (((schema_id IN ('agent.run.supervised_challenge.sequential_trusted_host.v1',
            'agent.run.remote_channel.supervised_challenge.v1') AND schema_version=1
            AND warning_id='agent.run.warning.trusted_host_delegation.v1'
            AND response_construction_json IS NULL AND response_construction_display_digest IS NULL
            AND invalidation_code IS DISTINCT FROM 'response_construction_changed')
        OR (schema_id='agent.run.supervised_challenge.sequential_trusted_host.v2' AND schema_version=2
            AND warning_id='agent.run.warning.trusted_host_delegation.v2'
            AND response_construction_json IS NOT NULL AND octet_length(response_construction_json) BETWEEN 2 AND 262144
            AND jsonb_typeof(response_construction_json::jsonb)='object'
            AND response_construction_display_digest ~ '^sha256:[0-9a-f]{64}$')) IS TRUE),
    CHECK (((command_origin IN ('local.cli','local.http') AND actor_id='local.node.operator'
            AND schema_id<>'agent.run.remote_channel.supervised_challenge.v1' AND remote_channel_json IS NULL)
        OR (command_origin='remote.channel' AND actor_id ~ '^remote\.channel:[0-9a-f]{64}$'
            AND schema_id='agent.run.remote_channel.supervised_challenge.v1'
            AND jsonb_typeof(remote_channel_json::jsonb)='object'
            AND remote_channel_json::jsonb ->> 'host_generation'=host_generation_id)) IS TRUE),
    CHECK (((command_origin IN ('local.cli','local.http') AND presenter_session_id IS NULL
            AND presenter_id='agent.run.presenter.local_cli_controlling_tty.v1'
            AND approval_method='agent.run.approval.controlling_tty_exact_phrase.v1')
        OR (command_origin='local.http' AND presenter_session_id IS NOT NULL
            AND presenter_id='agent.run.presenter.local_web_shell.v1'
            AND approval_method='agent.run.approval.local_web_shell_explicit_action.v1')
        OR (command_origin='remote.channel' AND presenter_session_id IS NOT NULL
            AND presenter_id='agent.run.presenter.remote_channel.v1'
            AND approval_method='exact_remote_channel_control')) IS TRUE),
    CHECK (((memory_mode='disabled' AND memory_plugin_id IS NULL AND memory_recall_provider_id IS NULL
            AND memory_observe_provider_id IS NULL AND memory_scope_id IS NULL)
        OR (memory_mode='bound' AND memory_plugin_id IS NOT NULL AND memory_recall_provider_id IS NOT NULL
            AND memory_observe_provider_id IS NOT NULL AND memory_scope_id IS NOT NULL)) IS TRUE),
    CHECK (command_name='kernel.agent_runs.invoke'),
    CHECK (request_schema_id<>'agent.run.contextual.request.v1'),
    CHECK (presenter_nonce ~ '^[A-Za-z0-9_-]{43}$'),
    CHECK (plan_commitment ~ '^hmac-sha256:[0-9a-f]{64}$'),
    CHECK (fingerprint=substring(plan_commitment from 13 for 16)),
    CHECK (invalidation_code IN ('expired','generation_changed','agent_binding_changed','computer_binding_changed',
        'policy_changed','limits_changed','predicate_changed','presenter_denied','replaced',
        'memory_owner_unavailable','response_construction_changed')),
    CHECK (state IN ('prepared','approved','consumed','expired','invalidated')),
    CHECK (predicate_count BETWEEN 1 AND 16 AND concurrency=1),
    CHECK (computer_allowance BETWEEN 1 AND 9007199254740991),
    CHECK (delegation_lifetime_seconds BETWEEN 1 AND 9007199254740991),
    CHECK (state_changed_at>=issued_at AND issued_at<expires_at),
    CHECK (((state='prepared' AND state_changed_at=issued_at AND approved_at IS NULL AND consumed_at IS NULL
            AND job_id IS NULL AND run_id IS NULL AND delegation_id IS NULL AND invalidation_code IS NULL)
        OR (state='approved' AND approved_at=state_changed_at AND approved_at<expires_at AND consumed_at IS NULL
            AND job_id IS NULL AND run_id IS NULL AND delegation_id IS NULL AND invalidation_code IS NULL)
        OR (state='consumed' AND consumed_at=state_changed_at AND approved_at<=consumed_at AND consumed_at<expires_at
            AND job_id IS NOT NULL AND run_id IS NOT NULL AND delegation_id IS NOT NULL AND invalidation_code IS NULL)
        OR (state='expired' AND state_changed_at>=expires_at AND consumed_at IS NULL
            AND job_id IS NULL AND run_id IS NULL AND delegation_id IS NULL AND invalidation_code='expired'
            AND (approved_at IS NULL OR approved_at<=state_changed_at))
        OR (state='invalidated' AND consumed_at IS NULL AND job_id IS NULL AND run_id IS NULL
            AND delegation_id IS NULL AND invalidation_code IS NOT NULL AND invalidation_code<>'expired'
            AND state_changed_at<expires_at AND (approved_at IS NULL OR approved_at<=state_changed_at)
            AND (invalidation_code<>'memory_owner_unavailable' OR memory_mode='bound'))) IS TRUE)
);
CREATE UNIQUE INDEX sequential_challenge_active_tuple ON agent_run_sequential_supervised_challenges
(authority_scope,physical_resource_lock_id) WHERE state IN ('prepared','approved');
CREATE INDEX sequential_challenge_expiry ON agent_run_sequential_supervised_challenges
(state,expires_at,challenge_id) WHERE state IN ('prepared','approved');
CREATE UNIQUE INDEX direct_challenge_active_tuple ON computer_supervised_challenges
(authority_scope,physical_resource_lock_id) WHERE state IN ('prepared','approved');
CREATE INDEX direct_challenge_expiry ON computer_supervised_challenges
(state,expires_at,challenge_id) WHERE state IN ('prepared','approved');

CREATE FUNCTION supervised_challenge_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- A physical no-op write serializes native inserts, including writers using
    -- an older repeatable-read snapshot (which must abort, never admit twice).
    -- The canonical event sequence itself remains unchanged.
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF NOT FOUND THEN RAISE EXCEPTION 'supervised challenge writer gate is unavailable'; END IF;
    IF EXISTS(SELECT 1 FROM computer_supervised_challenges WHERE authority_scope=NEW.authority_scope
        AND physical_resource_lock_id=NEW.physical_resource_lock_id AND state IN ('prepared','approved'))
        OR EXISTS(SELECT 1 FROM agent_run_sequential_supervised_challenges WHERE authority_scope=NEW.authority_scope
        AND physical_resource_lock_id=NEW.physical_resource_lock_id AND state IN ('prepared','approved')) THEN
        RAISE EXCEPTION 'supervised challenge tuple already active';
    END IF;
    IF (SELECT count(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
        +(SELECT count(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))>=256 THEN
        RAISE EXCEPTION 'supervised challenge active limit reached';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_challenge_insert_guard BEFORE INSERT ON agent_run_sequential_supervised_challenges
FOR EACH ROW EXECUTE FUNCTION supervised_challenge_insert_guard();
CREATE TRIGGER direct_challenge_insert_guard BEFORE INSERT ON computer_supervised_challenges
FOR EACH ROW EXECUTE FUNCTION supervised_challenge_insert_guard();

CREATE FUNCTION sequential_challenge_transition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE mutable TEXT[]:=ARRAY['state','state_changed_at','approved_at','consumed_at','job_id','run_id','delegation_id','invalidation_code'];
BEGIN
    IF to_jsonb(OLD)-mutable IS DISTINCT FROM to_jsonb(NEW)-mutable
        OR OLD.state IN ('consumed','expired','invalidated') OR NEW.state_changed_at<OLD.state_changed_at
        OR (OLD.state='prepared' AND NEW.state NOT IN ('approved','expired','invalidated'))
        OR (OLD.state='approved' AND NEW.state NOT IN ('consumed','expired','invalidated')) THEN
        RAISE EXCEPTION 'invalid sequential challenge transition';
    END IF;
    IF NEW.state='consumed' AND NOT EXISTS (
        SELECT 1 FROM agent_run_sequential_delegations d JOIN jobs j ON j.id=d.job_id JOIN runs r ON r.id=d.run_id
        WHERE d.delegation_id=NEW.delegation_id AND d.challenge_id=NEW.challenge_id AND d.invocation_id=NEW.invocation_id
            AND d.job_id=NEW.job_id AND d.run_id=NEW.run_id AND j.state='running' AND r.state='running'
            AND d.delegation_scope_json::jsonb ->> 'actor_id'=NEW.actor_id
            AND (d.delegation_scope_json::jsonb -> 'remote_channel') IS NOT DISTINCT FROM NEW.remote_channel_json::jsonb
            AND d.delegation_scope_json::jsonb ->> 'command_origin'=NEW.command_origin
            AND d.delegation_scope_json::jsonb ->> 'authority_scope'=NEW.authority_scope
            AND d.delegation_scope_json::jsonb ->> 'agent_binding_digest'=NEW.agent_binding_digest
            AND d.delegation_scope_json::jsonb ->> 'computer_binding_digest'=NEW.computer_binding_digest
            AND d.delegation_scope_json::jsonb ->> 'physical_resource_lock_id'=NEW.physical_resource_lock_id
            AND d.delegation_scope_json::jsonb ->> 'policy_digest'=NEW.policy_digest
            AND d.delegation_scope_json::jsonb ->> 'limits_digest'=NEW.limits_digest
            AND d.delegation_scope_json::jsonb ->> 'predicate_count'=NEW.predicate_count::text
            AND d.delegation_scope_json::jsonb ->> 'plan_commitment'=NEW.plan_commitment
            AND d.delegation_scope_json::jsonb ->> 'allowance_total'=NEW.computer_allowance::text
            AND d.delegation_scope_json::jsonb ->> 'issued_at'=NEW.issued_at
            AND d.delegation_scope_json::jsonb ->> 'approved_at'=NEW.approved_at
            AND d.delegation_scope_json::jsonb ->> 'consumed_at'=NEW.consumed_at
            AND extract(epoch FROM ((d.delegation_scope_json::jsonb ->> 'expires_at')::timestamptz-NEW.consumed_at::timestamptz))
                =NEW.delegation_lifetime_seconds
    ) THEN
        RAISE EXCEPTION 'consumed sequential challenge lacks its exact lifecycle';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_challenge_transition_guard BEFORE UPDATE ON agent_run_sequential_supervised_challenges
FOR EACH ROW EXECUTE FUNCTION sequential_challenge_transition_guard();
