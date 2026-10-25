CREATE TABLE agent_run_sequential_delegations (
    schema_id TEXT NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version INTEGER NOT NULL CHECK (schema_version=1),
    delegation_id TEXT COLLATE "C" PRIMARY KEY,
    challenge_id TEXT COLLATE "C" NOT NULL UNIQUE,
    invocation_id TEXT COLLATE "C" NOT NULL UNIQUE,
    job_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES jobs(id),
    run_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json TEXT NOT NULL CHECK (jsonb_typeof(delegation_scope_json::jsonb)='object'),
    delegation_scope_digest TEXT NOT NULL CHECK (delegation_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision BIGINT NOT NULL CHECK (revision>0),
    allowance_reserved BIGINT NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal BIGINT NOT NULL CHECK (next_allowance_ordinal=allowance_reserved+1),
    active_operation_id TEXT COLLATE "C",
    state_changed_at TEXT COLLATE "C" NOT NULL,
    terminal_at TEXT COLLATE "C",
    terminal_reason TEXT CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK ((delegation_scope_json::jsonb ->> 'delegation_id' = delegation_id
        AND delegation_scope_json::jsonb ->> 'challenge_id' = challenge_id
        AND delegation_scope_json::jsonb ->> 'invocation_id' = invocation_id
        AND delegation_scope_json::jsonb ->> 'job_id' = job_id
        AND delegation_scope_json::jsonb ->> 'run_id' = run_id
        AND delegation_scope_json::jsonb ->> 'schema_id' IN (
            'computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1')
        AND delegation_scope_json::jsonb -> 'schema_version' = '1'::jsonb
        AND delegation_scope_json::jsonb -> 'concurrency' = '1'::jsonb
        AND delegation_scope_json::jsonb ->> 'allowance_total' ~ '^[1-9][0-9]*$'
        AND (delegation_scope_json::jsonb ->> 'allowance_total')::bigint BETWEEN 1 AND 9007199254740991
        AND delegation_scope_json::jsonb ->> 'predicate_count' ~ '^[1-9][0-9]*$'
        AND (delegation_scope_json::jsonb ->> 'predicate_count')::integer BETWEEN 1 AND 16
        AND state_changed_at >= delegation_scope_json::jsonb ->> 'consumed_at') IS TRUE),
    CHECK (allowance_reserved <= (delegation_scope_json::jsonb ->> 'allowance_total')::bigint),
    CHECK (state NOT IN ('active','exhausted','expired') OR
        ((state IN ('active','expired') AND allowance_reserved < (delegation_scope_json::jsonb ->> 'allowance_total')::bigint)
        OR (state='exhausted' AND allowance_reserved = (delegation_scope_json::jsonb ->> 'allowance_total')::bigint))),
    CHECK (((state IN ('active','exhausted','expired','revoked') AND terminal_at IS NULL AND terminal_reason IS NULL)
        OR (state='closed' AND active_operation_id IS NULL AND terminal_at=state_changed_at
            AND terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (state='quarantined' AND active_operation_id IS NOT NULL AND terminal_at=state_changed_at
            AND terminal_reason='computer_outcome_unknown')) IS TRUE)
);

CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations(state,state_changed_at,delegation_id);

CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES agent_run_sequential_delegations(delegation_id),
    run_id TEXT COLLATE "C" PRIMARY KEY REFERENCES runs(id),
    move_count BIGINT NOT NULL DEFAULT 0 CHECK (move_count>=0),
    last_move_id TEXT COLLATE "C" UNIQUE REFERENCES moves(id),
    last_move_state TEXT CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL))
);

CREATE FUNCTION sequential_delegation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'sequential delegation records are durable';
    ELSIF TG_OP='UPDATE' THEN
        IF ROW(NEW.schema_id,NEW.schema_version,NEW.delegation_id,NEW.challenge_id,NEW.invocation_id,
            NEW.job_id,NEW.run_id,NEW.delegation_scope_json,NEW.delegation_scope_digest)
            IS DISTINCT FROM ROW(OLD.schema_id,OLD.schema_version,OLD.delegation_id,OLD.challenge_id,OLD.invocation_id,
            OLD.job_id,OLD.run_id,OLD.delegation_scope_json,OLD.delegation_scope_digest)
            OR OLD.state IN ('closed','quarantined') OR NEW.revision<>OLD.revision+1
            OR NEW.state_changed_at<OLD.state_changed_at OR NEW.allowance_reserved<OLD.allowance_reserved THEN
            RAISE EXCEPTION 'sequential delegation mutation is incoherent';
        END IF;
    ELSE
        IF NOT EXISTS (
            SELECT 1 FROM jobs j JOIN runs r ON r.job_id=j.id
            WHERE j.id=NEW.job_id AND r.id=NEW.run_id AND j.job_type='agent.run.v1'
                AND j.state='running' AND r.state='running'
                AND ((j.payload_json::jsonb ->> 'schema_id'='agent.run.sequential.job_metadata.v1'
                    AND NEW.delegation_scope_json::jsonb ->> 'command_origin' IN ('local.cli','local.http'))
                    OR (j.payload_json::jsonb ->> 'schema_id'='agent.run.remote_channel.job_metadata.v1'
                    AND NEW.delegation_scope_json::jsonb ->> 'command_origin'='remote.channel'
                    AND j.payload_json::jsonb #>> '{initiator,actor_id}'=NEW.delegation_scope_json::jsonb ->> 'actor_id'
                    AND j.payload_json::jsonb #> '{initiator,remote_channel}'=NEW.delegation_scope_json::jsonb -> 'remote_channel'))
                AND j.payload_json::jsonb ->> 'invocation_id'=NEW.invocation_id
                AND j.payload_json::jsonb ->> 'delegation_id'=NEW.delegation_id
                AND j.payload_json::jsonb ->> 'delegation_scope_digest'=NEW.delegation_scope_digest
                AND j.payload_json::jsonb ->> 'plan_commitment'=NEW.delegation_scope_json::jsonb ->> 'plan_commitment'
        ) OR EXISTS(SELECT 1 FROM moves WHERE run_id=NEW.run_id) THEN
            RAISE EXCEPTION 'sequential delegation requires the exact zero-Move lifecycle';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER sequential_delegation_guard BEFORE INSERT OR UPDATE OR DELETE ON agent_run_sequential_delegations
FOR EACH ROW EXECUTE FUNCTION sequential_delegation_guard();

CREATE FUNCTION sequential_prefix_initialize() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (NEW.delegation_id,NEW.run_id);
    RETURN NEW;
END;
$$;

CREATE TRIGGER sequential_prefix_initialize AFTER INSERT ON agent_run_sequential_delegations
FOR EACH ROW EXECUTE FUNCTION sequential_prefix_initialize();

CREATE FUNCTION sequential_move_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prefix agent_run_sequential_move_prefixes%ROWTYPE;
BEGIN
    SELECT * INTO prefix FROM agent_run_sequential_move_prefixes
        WHERE run_id=CASE WHEN TG_OP='INSERT' THEN NEW.run_id ELSE OLD.run_id END;
    IF NOT FOUND THEN
        -- A Move from an unrelated Run cannot be moved into this protected lane.
        IF TG_OP='UPDATE' AND NEW.run_id IS DISTINCT FROM OLD.run_id
            AND EXISTS(SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id=NEW.run_id) THEN
            RAISE EXCEPTION 'sequential Move identity is immutable';
        END IF;
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END IF;
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'sequential Moves are durable'; END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.sequence<>prefix.move_count+1 OR NEW.state<>'pending'
            OR (prefix.move_count>0 AND prefix.last_move_state<>'completed') THEN
            RAISE EXCEPTION 'sequential Move does not extend the completed prefix';
        END IF;
    ELSE
        IF ROW(NEW.id,NEW.run_id,NEW.sequence,NEW.move_type,NEW.payload_json)
            IS DISTINCT FROM ROW(OLD.id,OLD.run_id,OLD.sequence,OLD.move_type,OLD.payload_json) THEN
            RAISE EXCEPTION 'sequential Move identity is immutable';
        END IF;
        IF prefix.last_move_id<>OLD.id
            OR prefix.last_move_state<>OLD.state OR NOT (
                (OLD.state='pending' AND NEW.state='running')
                OR (OLD.state='running' AND NEW.state IN ('completed','failed'))) THEN
            RAISE EXCEPTION 'sequential Move transition is not the live tail';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER sequential_move_guard BEFORE INSERT OR DELETE OR UPDATE OF id,run_id,sequence,move_type,payload_json,state ON moves
FOR EACH ROW EXECUTE FUNCTION sequential_move_guard();

CREATE FUNCTION sequential_move_prefix_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,
            last_move_id=NEW.id,last_move_state=NEW.state WHERE run_id=NEW.run_id;
    ELSE
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=NEW.state
            WHERE run_id=NEW.run_id AND last_move_id=NEW.id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER sequential_move_prefix_update AFTER INSERT OR UPDATE OF state ON moves
FOR EACH ROW EXECUTE FUNCTION sequential_move_prefix_update();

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

CREATE TABLE agent_tool_operation_approvals (
    approval_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id),
    source_model_move_id TEXT COLLATE "C" NOT NULL REFERENCES moves(id),
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'denied', 'expired', 'invalidated')),
    revision INTEGER NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest TEXT COLLATE "C" NOT NULL CHECK (record_digest ~ '^sha256:[0-9a-f]{64}$'),
    record_json TEXT NOT NULL CHECK (
        octet_length(record_json) <= 16384
        AND jsonb_typeof(record_json::jsonb) = 'object'
        AND (record_json::jsonb ->> 'schema_id' IN (
            'agent.run.tool_operation_approval.v1',
            'agent.run.tool_delegated_operation_approval.v1',
            'agent.run.tool_remembered_operation_approval.v1',
            'agent.run.remote_tool_operation_approval.v1',
            'agent.run.typed_tool_remembered_operation_approval.v1'
        )
        AND record_json::jsonb -> 'schema_version' = '1'::jsonb
        AND record_json::jsonb ->> 'approval_id' = approval_id
        AND record_json::jsonb ->> 'run_id' = run_id
        AND record_json::jsonb ->> 'source_model_move_id' = source_model_move_id
        AND record_json::jsonb ->> 'state' = state
        AND record_json::jsonb -> 'revision' = to_jsonb(revision)) IS TRUE
    ),
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);

CREATE UNIQUE INDEX agent_tool_one_pending_approval_per_run
    ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared', 'approved');

CREATE INDEX agent_tool_approval_event_lineage
    ON events((payload_json::jsonb ->> 'approval_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.operation_approval.transitioned';

CREATE INDEX events_run_type_sequence
    ON events((payload_json::jsonb ->> 'run_id'), event_type, sequence);

CREATE INDEX agent_tool_invocation_event_lineage
    ON events((payload_json::jsonb ->> 'invocation_id'), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.invocation.reserved',
        'kernel.agent_tool.invocation.dispatch_started',
        'kernel.agent_tool.invocation.settled'
    );

CREATE UNIQUE INDEX agent_tool_invocation_call_reservation
    ON events((payload_json::jsonb ->> 'run_id'), (payload_json::jsonb ->> 'call_ordinal'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE UNIQUE INDEX agent_tool_invocation_identity_reservation
    ON events((payload_json::jsonb ->> 'invocation_id'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE UNIQUE INDEX agent_tool_invocation_approval_consumption
    ON events((payload_json::jsonb #>> '{record,approved_record,approval_id}'))
    WHERE source = 'kernel.agent_tools' AND event_type = 'kernel.agent_tool.invocation.reserved';

CREATE INDEX events_model_move_lineage
    ON events(((payload_json::jsonb->>'move_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'move_id') = 'string';

CREATE INDEX events_model_invocation_lineage
    ON events(((payload_json::jsonb->>'invocation_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'invocation_id') = 'string';

CREATE INDEX events_source_model_type_sequence
    ON events(((payload_json::jsonb ->> 'source_model_move_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb -> 'source_model_move_id') = 'string';

CREATE TABLE agent_run_sequential_computer_operation_approvals (
    schema_id TEXT COLLATE "C" NOT NULL CHECK (schema_id IN ('agent.run.computer_operation_approval.v1', 'agent.run.remote_channel.computer_approval.v1')),
    schema_version BIGINT NOT NULL CHECK (schema_version = 1),
    approval_id TEXT COLLATE "C" PRIMARY KEY,
    invocation_id TEXT COLLATE "C" NOT NULL,
    job_id TEXT COLLATE "C" NOT NULL REFERENCES jobs(id),
    run_id TEXT COLLATE "C" NOT NULL REFERENCES runs(id),
    delegation_id TEXT COLLATE "C" NOT NULL REFERENCES agent_run_sequential_delegations(delegation_id),
    worker_generation_id TEXT COLLATE "C" NOT NULL,
    callback_ordinal BIGINT NOT NULL CHECK (callback_ordinal > 0),
    predicate_ordinal BIGINT NOT NULL CHECK (predicate_ordinal BETWEEN 1 AND 16),
    expected_delegation_revision BIGINT NOT NULL CHECK (expected_delegation_revision > 0),
    operation_id TEXT COLLATE "C" NOT NULL UNIQUE,
    prospective_allowance_ordinal BIGINT NOT NULL CHECK (prospective_allowance_ordinal BETWEEN 1 AND 9007199254740991),
    operation_request_commitment TEXT COLLATE "C" NOT NULL UNIQUE,
    approval_plan_commitment TEXT COLLATE "C" NOT NULL UNIQUE,
    fingerprint TEXT COLLATE "C" NOT NULL,
    presenter_session_id TEXT COLLATE "C",
    presenter_nonce TEXT COLLATE "C" NOT NULL UNIQUE,
    presenter_id TEXT COLLATE "C" NOT NULL,
    approval_method TEXT COLLATE "C" NOT NULL,
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')),
    issued_at TEXT COLLATE "C" NOT NULL,
    expires_at TEXT COLLATE "C" NOT NULL,
    state_changed_at TEXT COLLATE "C" NOT NULL,
    approved_at TEXT COLLATE "C",
    consumed_at TEXT COLLATE "C",
    invalidation_code TEXT COLLATE "C",
    remote_channel_json TEXT CHECK (remote_channel_json IS NULL OR jsonb_typeof(remote_channel_json::jsonb) = 'object'),
    presenter_decision_proof_digest TEXT COLLATE "C",
    UNIQUE (run_id, callback_ordinal)
);

CREATE UNIQUE INDEX sequential_computer_approval_pending_run
    ON agent_run_sequential_computer_operation_approvals(run_id)
    WHERE state IN ('prepared', 'approved');

CREATE INDEX sequential_computer_approval_run_history
    ON agent_run_sequential_computer_operation_approvals(run_id, issued_at, approval_id);

CREATE INDEX events_memory_parent_lineage
    ON events(((payload_json::jsonb->>'parent_operation_id') COLLATE "C"),
              ((payload_json::jsonb->>'capability_name') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'parent_operation_id') = 'string'
      AND jsonb_typeof(payload_json::jsonb->'capability_name') = 'string';

CREATE INDEX events_runtime_run_lineage
    ON events(((payload_json::jsonb->>'run_id') COLLATE "C"), event_type, sequence)
    WHERE jsonb_typeof(payload_json::jsonb->'run_id') = 'string';

CREATE TABLE notifications (
    notification_id TEXT COLLATE "C" NOT NULL PRIMARY KEY REFERENCES branes(id),
    source_kind TEXT COLLATE "C" NOT NULL CHECK(source_kind IN ('kernel','plugin')),
    source_id TEXT COLLATE "C" NOT NULL CHECK(length(source_id) BETWEEN 1 AND 256),
    source_key TEXT COLLATE "C" NOT NULL CHECK(length(source_key) BETWEEN 1 AND 128),
    source_scope TEXT COLLATE "C" NOT NULL CHECK(length(source_scope) <= 256),
    release_id TEXT COLLATE "C" NOT NULL CHECK(length(release_id) <= 256),
    title TEXT COLLATE "C" NOT NULL CHECK(length(title) BETWEEN 1 AND 160),
    body TEXT COLLATE "C" NOT NULL CHECK(length(body) <= 2000),
    severity TEXT COLLATE "C" NOT NULL CHECK(severity IN ('info','success','warning','error')),
    evidence_json TEXT COLLATE "C" NOT NULL CHECK(jsonb_typeof(evidence_json::jsonb)='array'
        AND jsonb_array_length(evidence_json::jsonb)<=8),
    published_event_sequence BIGINT NOT NULL UNIQUE REFERENCES events(sequence),
    UNIQUE(source_kind,source_id,source_key)
);

CREATE TABLE notification_attention (
    notification_id TEXT COLLATE "C" NOT NULL PRIMARY KEY REFERENCES notifications(notification_id),
    recipient_scope TEXT COLLATE "C" NOT NULL CHECK(recipient_scope='local.operator'),
    read_event_sequence BIGINT REFERENCES events(sequence),
    dismissed_event_sequence BIGINT REFERENCES events(sequence),
    revision BIGINT NOT NULL CHECK(revision BETWEEN 1 AND 3),
    last_event_sequence BIGINT NOT NULL REFERENCES events(sequence),
    CHECK(dismissed_event_sequence IS NULL OR read_event_sequence IS NOT NULL),
    CHECK(read_event_sequence IS NULL OR read_event_sequence<=last_event_sequence),
    CHECK(dismissed_event_sequence IS NULL OR dismissed_event_sequence=last_event_sequence)
);

CREATE INDEX notification_inbox_idx ON notification_attention(notification_id)
    WHERE dismissed_event_sequence IS NULL;

CREATE INDEX notification_unread_idx ON notification_attention(notification_id)
    WHERE read_event_sequence IS NULL AND dismissed_event_sequence IS NULL;

CREATE INDEX notification_last_event_idx ON notification_attention(last_event_sequence);

CREATE TABLE notification_projection (
    singleton BIGINT NOT NULL PRIMARY KEY CHECK(singleton=1),
    event_sequence BIGINT NOT NULL DEFAULT 0 CHECK(event_sequence>=0),
    notice_count BIGINT NOT NULL DEFAULT 0 CHECK(notice_count>=0),
    inbox_count BIGINT NOT NULL DEFAULT 0 CHECK(inbox_count>=0),
    unread_count BIGINT NOT NULL DEFAULT 0 CHECK(unread_count>=0)
);

INSERT INTO notification_projection(singleton) VALUES(1);

CREATE INDEX notification_canonical_sequence_idx ON events(sequence)
    WHERE source='kernel.notifications';

CREATE TABLE agent_tool_remote_sources (
    source_brane_id TEXT COLLATE "C" PRIMARY KEY REFERENCES branes(id),
    revision BIGINT NOT NULL CHECK (revision > 0),
    state TEXT COLLATE "C" NOT NULL CHECK (state IN ('active', 'disabled', 'deleted')),
    content_json TEXT NOT NULL CHECK (
        octet_length(content_json) <= 8192
        AND jsonb_typeof(content_json::jsonb) = 'object'
        AND (content_json::jsonb ->> 'schema_id') IS NOT DISTINCT FROM 'agent.tool.remote_source.custom.v1'
        AND (content_json::jsonb -> 'schema_version') IS NOT DISTINCT FROM '1'::jsonb
    ),
    content_digest TEXT COLLATE "C" NOT NULL,
    connection_id TEXT COLLATE "C" NOT NULL REFERENCES connections(connection_id),
    connection_created_event_id TEXT COLLATE "C" NOT NULL REFERENCES events(id),
    source_binding_digest TEXT COLLATE "C" NOT NULL,
    source_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);

CREATE INDEX agent_tool_remote_source_event_lineage
    ON events(((payload_json::jsonb ->> 'source_brane_id') COLLATE "C"), sequence)
    WHERE source = 'kernel.agent_tools' AND event_type IN (
        'kernel.agent_tool.remote_source.created', 'kernel.agent_tool.remote_source.updated',
        'kernel.agent_tool.remote_source.disabled', 'kernel.agent_tool.remote_source.deleted'
    );
