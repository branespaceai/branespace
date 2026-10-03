-- ADR-159: admit the additive unified function-tool profile.
-- Preserve existing records, authority, current triggers and profile identities.

CREATE TABLE migration_0087_agent_run_sequential_delegations AS SELECT * FROM agent_run_sequential_delegations;

CREATE TABLE migration_0087_agent_run_sequential_supervised_challenges AS SELECT * FROM agent_run_sequential_supervised_challenges;

CREATE TABLE migration_0087_agent_run_sequential_move_prefixes AS SELECT * FROM agent_run_sequential_move_prefixes;

CREATE TABLE migration_0087_agent_run_sequential_computer_operations AS SELECT * FROM agent_run_sequential_computer_operations;

CREATE TABLE migration_0087_agent_run_sequential_computer_operation_approvals AS SELECT * FROM agent_run_sequential_computer_operation_approvals;

DROP TRIGGER agent_run_sequential_delegations_insert_coherence;

DROP TRIGGER agent_run_sequential_move_prefix_initialize;

DROP TRIGGER agent_run_sequential_delegations_scope_immutable;

DROP TRIGGER agent_run_sequential_delegations_revision_discipline;

DROP TRIGGER agent_run_sequential_delegations_delete_forbidden;

DROP TRIGGER agent_run_sequential_challenges_cross_profile_insert;

DROP TRIGGER agent_run_sequential_challenges_legacy_schema_insert;

DROP TRIGGER agent_run_sequential_challenges_v2_display_insert;

DROP TRIGGER agent_run_sequential_computer_operations_insert_coherence;

DROP TRIGGER computer_execution_run_delegated_reservation_acquire;

DROP TRIGGER agent_run_sequential_computer_approvals_insert_coherence;

DELETE FROM agent_run_sequential_computer_operation_approvals;

DELETE FROM agent_run_sequential_computer_operations;

DELETE FROM agent_run_sequential_move_prefixes;

DELETE FROM agent_run_sequential_supervised_challenges;

DELETE FROM agent_run_sequential_delegations;

DROP TABLE agent_run_sequential_delegations;

CREATE TABLE agent_run_sequential_delegations (
    schema_id TEXT NOT NULL CHECK (schema_id = 'computer.execute.run_delegation.v1'),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    delegation_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(delegation_id) = 36
        AND delegation_id = lower(delegation_id)
    ),
    challenge_id TEXT NOT NULL UNIQUE CHECK (
        length(challenge_id) = 36
        AND challenge_id = lower(challenge_id)
    ),
    invocation_id TEXT NOT NULL UNIQUE CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
    ),
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json TEXT NOT NULL CHECK (
        json_valid(delegation_scope_json)
        AND json_type(delegation_scope_json) = 'object'
        AND json_remove(
            delegation_scope_json,
            '$.schema_id', '$.schema_version', '$.delegation_id',
            '$.actor_id', '$.command_origin', '$.authority_scope',
            '$.challenge_id', '$.invocation_id', '$.job_id', '$.run_id',
            '$.execution_profile', '$.agent_binding_digest',
            '$.computer_binding_digest', '$.physical_resource_lock_id',
            '$.principal_digest', '$.policy_digest', '$.limits_digest',
            '$.predicate_count', '$.plan_commitment', '$.computer_output_flow_id',
            '$.allowance_total', '$.concurrency', '$.issued_at', '$.approved_at',
            '$.consumed_at', '$.expires_at', '$.remote_channel'
        ) = '{}'
        AND json_extract(delegation_scope_json, '$.schema_id')
            IN ('computer.execute.run_delegation_scope.v1', 'computer.execute.remote_channel.run_scope.v1')
        AND json_extract(delegation_scope_json, '$.schema_version') = 1
        AND json_extract(delegation_scope_json, '$.delegation_id') = delegation_id
        AND json_extract(delegation_scope_json, '$.challenge_id') = challenge_id
        AND json_extract(delegation_scope_json, '$.invocation_id') = invocation_id
        AND json_extract(delegation_scope_json, '$.job_id') = job_id
        AND json_extract(delegation_scope_json, '$.run_id') = run_id
        AND (
            (json_extract(delegation_scope_json, '$.schema_id') = 'computer.execute.run_delegation_scope.v1'
                AND json_extract(delegation_scope_json, '$.actor_id') = 'local.node.operator'
                AND json_extract(delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http')
                AND json_type(delegation_scope_json, '$.remote_channel') IS NULL)
            OR (json_extract(delegation_scope_json, '$.schema_id') = 'computer.execute.remote_channel.run_scope.v1'
                AND json_extract(delegation_scope_json, '$.command_origin') = 'remote.channel'
                AND json_type(delegation_scope_json, '$.remote_channel') IS 'object'
                AND length(json_extract(delegation_scope_json, '$.actor_id')) = 79
                AND substr(json_extract(delegation_scope_json, '$.actor_id'), 1, 15) = 'remote.channel:'
                AND substr(json_extract(delegation_scope_json, '$.actor_id'), 16) NOT GLOB '*[^0123456789abcdef]*')
        )
        AND json_type(delegation_scope_json, '$.authority_scope') = 'text'
        AND length(json_extract(delegation_scope_json, '$.authority_scope')) BETWEEN 1 AND 8192
        AND json_extract(delegation_scope_json, '$.execution_profile') IN (
            'agent.run.sequential.trusted_host.v1',
            'agent.run.sequential.contextual_trusted_host.v1',
            'agent.run.sequential.conversation_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_trusted_host.v1',
            'agent.run.sequential.conversation_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v2',
            'agent.run.sequential.conversation_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v3',
            'agent.run.sequential.conversation_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v4',
            'agent.run.sequential.conversation_contextual_tools_trusted_host.v5',
            'agent.run.sequential.conversation_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3',
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4'
        )
        AND json_extract(delegation_scope_json, '$.computer_output_flow_id')
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
        AND json_type(delegation_scope_json, '$.predicate_count') = 'integer'
        AND json_extract(delegation_scope_json, '$.predicate_count') BETWEEN 1 AND 16
        AND json_type(delegation_scope_json, '$.allowance_total') = 'integer'
        AND json_extract(delegation_scope_json, '$.allowance_total') BETWEEN 1 AND 9007199254740991
        AND json_extract(delegation_scope_json, '$.concurrency') = 1
        AND length(json_extract(delegation_scope_json, '$.plan_commitment')) = 76
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 1, 12)
            = 'hmac-sha256:'
        AND substr(json_extract(delegation_scope_json, '$.plan_commitment'), 13)
            NOT GLOB '*[^0-9a-f]*'
        AND length(json_extract(delegation_scope_json, '$.agent_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.computer_binding_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.physical_resource_lock_id')) = 71
        AND length(json_extract(delegation_scope_json, '$.principal_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.policy_digest')) = 71
        AND length(json_extract(delegation_scope_json, '$.limits_digest')) = 71
        AND json_extract(delegation_scope_json, '$.issued_at')
            <= json_extract(delegation_scope_json, '$.approved_at')
        AND json_extract(delegation_scope_json, '$.approved_at')
            <= json_extract(delegation_scope_json, '$.consumed_at')
        AND json_extract(delegation_scope_json, '$.consumed_at')
            < json_extract(delegation_scope_json, '$.expires_at')
        AND unixepoch(json_extract(delegation_scope_json, '$.expires_at'))
            - unixepoch(json_extract(delegation_scope_json, '$.consumed_at'))
            BETWEEN 1 AND 9007199254740991
    ),
    delegation_scope_digest TEXT NOT NULL CHECK (
        length(delegation_scope_digest) = 71
        AND substr(delegation_scope_digest, 1, 7) = 'sha256:'
        AND substr(delegation_scope_digest, 8) NOT GLOB '*[^0-9a-f]*'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('active', 'exhausted', 'expired', 'revoked', 'closed', 'quarantined')
    ),
    revision INTEGER NOT NULL CHECK (typeof(revision) = 'integer' AND revision > 0),
    allowance_reserved INTEGER NOT NULL CHECK (
        typeof(allowance_reserved) = 'integer'
        AND allowance_reserved >= 0
        AND allowance_reserved <= json_extract(delegation_scope_json, '$.allowance_total')
    ),
    next_allowance_ordinal INTEGER NOT NULL CHECK (
        typeof(next_allowance_ordinal) = 'integer'
        AND next_allowance_ordinal = allowance_reserved + 1
    ),
    active_operation_id TEXT CHECK (
        active_operation_id IS NULL
        OR (length(active_operation_id) = 36 AND active_operation_id = lower(active_operation_id))
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= json_extract(delegation_scope_json, '$.consumed_at')
    ),
    terminal_at TEXT CHECK (
        terminal_at IS NULL
        OR (
            length(terminal_at) = 20
            AND unixepoch(terminal_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', terminal_at) = terminal_at
        )
    ),
    terminal_reason TEXT CHECK (
        terminal_reason IS NULL
        OR terminal_reason IN (
            'run_completed', 'run_failed', 'run_cancelled', 'computer_outcome_unknown'
        )
    ),
    CHECK (
        (state = 'active' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'exhausted' AND allowance_reserved = json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR (state = 'expired' AND allowance_reserved < json_extract(
            delegation_scope_json, '$.allowance_total'
        ))
        OR state IN ('revoked', 'closed', 'quarantined')
    ),
    CHECK (
        (
            state IN ('active', 'exhausted', 'expired', 'revoked')
            AND terminal_at IS NULL
            AND terminal_reason IS NULL
        )
        OR (
            state = 'closed'
            AND active_operation_id IS NULL
            AND terminal_at = state_changed_at
            AND terminal_reason IN ('run_completed', 'run_failed', 'run_cancelled')
        )
        OR (
            state = 'quarantined'
            AND active_operation_id IS NOT NULL
            AND terminal_at = state_changed_at
            AND terminal_reason = 'computer_outcome_unknown'
        )
    )
);

INSERT INTO agent_run_sequential_delegations SELECT * FROM migration_0087_agent_run_sequential_delegations;

INSERT INTO agent_run_sequential_supervised_challenges SELECT * FROM migration_0087_agent_run_sequential_supervised_challenges;

INSERT INTO agent_run_sequential_move_prefixes SELECT * FROM migration_0087_agent_run_sequential_move_prefixes;

INSERT INTO agent_run_sequential_computer_operations SELECT * FROM migration_0087_agent_run_sequential_computer_operations;

INSERT INTO agent_run_sequential_computer_operation_approvals SELECT * FROM migration_0087_agent_run_sequential_computer_operation_approvals;

DROP TABLE migration_0087_agent_run_sequential_computer_operation_approvals;

DROP TABLE migration_0087_agent_run_sequential_computer_operations;

DROP TABLE migration_0087_agent_run_sequential_move_prefixes;

DROP TABLE migration_0087_agent_run_sequential_supervised_challenges;

DROP TABLE migration_0087_agent_run_sequential_delegations;

CREATE INDEX agent_run_sequential_delegations_state_idx
ON agent_run_sequential_delegations (state, state_changed_at, delegation_id);

CREATE TRIGGER agent_run_sequential_delegations_insert_coherence
BEFORE INSERT ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM jobs
        JOIN runs ON runs.job_id = jobs.id
        WHERE jobs.id = NEW.job_id
          AND runs.id = NEW.run_id
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.state = 'running'
          AND (
              (json_extract(jobs.payload_json, '$.schema_id') = 'agent.run.sequential.job_metadata.v1'
                  AND json_extract(NEW.delegation_scope_json, '$.command_origin') IN ('local.cli', 'local.http'))
              OR (json_extract(jobs.payload_json, '$.schema_id') = 'agent.run.remote_channel.job_metadata.v1'
                  AND json_extract(NEW.delegation_scope_json, '$.command_origin') = 'remote.channel'
                  AND json_extract(jobs.payload_json, '$.initiator.actor_id')
                      = json_extract(NEW.delegation_scope_json, '$.actor_id')
                  AND json_extract(jobs.payload_json, '$.initiator.remote_channel')
                      IS json_extract(NEW.delegation_scope_json, '$.remote_channel'))
          )
          AND json_extract(jobs.payload_json, '$.invocation_id') = NEW.invocation_id
          AND json_extract(jobs.payload_json, '$.delegation_id') = NEW.delegation_id
          AND json_extract(jobs.payload_json, '$.delegation_scope_digest')
              = NEW.delegation_scope_digest
          AND json_extract(jobs.payload_json, '$.plan_commitment')
              = json_extract(NEW.delegation_scope_json, '$.plan_commitment')
    ) THEN RAISE(ABORT, 'sequential delegation lifecycle is incoherent') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM moves WHERE moves.run_id = NEW.run_id
    ) THEN RAISE(ABORT, 'sequential delegation initialization must have zero moves') END;
END;

CREATE TRIGGER agent_run_sequential_move_prefix_initialize
AFTER INSERT ON agent_run_sequential_delegations
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes (
        delegation_id, run_id, move_count, last_move_id, last_move_state
    ) VALUES (NEW.delegation_id, NEW.run_id, 0, NULL, NULL);
END;

CREATE TRIGGER agent_run_sequential_delegations_scope_immutable
BEFORE UPDATE OF
    schema_id, schema_version, delegation_id, challenge_id, invocation_id,
    job_id, run_id, delegation_scope_json, delegation_scope_digest
ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation scope is immutable');
END;

CREATE TRIGGER agent_run_sequential_delegations_revision_discipline
BEFORE UPDATE ON agent_run_sequential_delegations
BEGIN
    SELECT CASE WHEN OLD.state IN ('closed', 'quarantined')
        THEN RAISE(ABORT, 'terminal sequential delegation cannot change') END;
    SELECT CASE WHEN NEW.revision != OLD.revision + 1
        THEN RAISE(ABORT, 'sequential delegation revision must increment once') END;
    SELECT CASE WHEN NEW.state_changed_at < OLD.state_changed_at
        THEN RAISE(ABORT, 'sequential delegation time cannot move backwards') END;
    SELECT CASE WHEN NEW.allowance_reserved < OLD.allowance_reserved
        THEN RAISE(ABORT, 'sequential delegation allowance cannot be refunded') END;
END;

CREATE TRIGGER agent_run_sequential_delegations_delete_forbidden
BEFORE DELETE ON agent_run_sequential_delegations
BEGIN
    SELECT RAISE(ABORT, 'sequential delegation records are durable');
END;

CREATE TRIGGER agent_run_sequential_challenges_cross_profile_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM computer_supervised_challenges
        WHERE authority_scope = NEW.authority_scope
          AND physical_resource_lock_id = NEW.physical_resource_lock_id
          AND state IN ('prepared', 'approved')
    ) THEN RAISE(ABORT, 'supervised challenge tuple already active') END;
    SELECT CASE WHEN (
        (SELECT COUNT(*) FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
    ) >= 256 THEN RAISE(ABORT, 'supervised challenge active limit reached') END;
END;

CREATE TRIGGER agent_run_sequential_challenges_legacy_schema_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
WHEN NEW.request_schema_id = 'agent.run.contextual.request.v1'
BEGIN
    SELECT RAISE(ABORT, 'legacy sequential request schema is preservation-only');
END;

CREATE TRIGGER agent_run_sequential_challenges_v2_display_insert
BEFORE INSERT ON agent_run_sequential_supervised_challenges
WHEN NEW.schema_version = 2
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM json_each(NEW.response_construction_json, '$.selection.operator_provider_ids')
        AS provider
        WHERE provider.type IS NOT 'text'
          OR length(CAST(provider.value AS BLOB)) NOT BETWEEN 1 AND 255
          OR provider.value GLOB '*[^a-z0-9._-]*'
          OR provider.value GLOB '*[._-][._-]*'
          OR substr(provider.value, 1, 1) GLOB '[._-]'
          OR substr(provider.value, -1, 1) GLOB '[._-]'
    ) THEN RAISE(ABORT, 'invalid construction provider selection') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM json_each(NEW.response_construction_json, '$.stages') AS stage
        WHERE stage.type IS NOT 'object'
           OR json_remove(
                stage.value,
                '$.ordinal', '$.provider_id', '$.provider_plugin_id',
                '$.capability_name', '$.risk_class', '$.activated_manifest_digest',
                '$.runtime_artifact_revision', '$.steward_plugin_id', '$.contract_id',
                '$.contract_digest', '$.handler_shape', '$.configuration_digest'
           ) IS NOT '{}'
           OR json_extract(stage.value, '$.ordinal')
                IS NOT CAST(stage.key AS INTEGER) + 1
           OR json_extract(stage.value, '$.provider_id') IS NOT json_extract(
                NEW.response_construction_json,
                '$.selection.operator_provider_ids[' || stage.key || ']'
           )
           OR json_extract(stage.value, '$.capability_name')
                IS NOT 'agent.run.sequential.response.transform'
           OR json_extract(stage.value, '$.steward_plugin_id')
                IS NOT 'ai.branespace.core.agent_runtime'
           OR json_extract(stage.value, '$.contract_id')
                IS NOT 'agent.run.sequential.response.transform.public_text.v1'
           OR json_extract(stage.value, '$.contract_digest')
                IS NOT 'sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b'
           OR json_extract(stage.value, '$.handler_shape')
                IS NOT 'immutable_subject_transform.v1'
           OR json_extract(stage.value, '$.configuration_digest')
                IS NOT 'sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7'
    ) THEN RAISE(ABORT, 'invalid construction stage display') END;
END;

CREATE TRIGGER agent_run_sequential_computer_operations_insert_coherence
BEFORE INSERT ON agent_run_sequential_computer_operations
BEGIN
    SELECT CASE WHEN NEW.state != 'intent_recorded'
        THEN RAISE(ABORT, 'new run-delegated computer operation must record intent') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegations
        JOIN jobs ON jobs.id = delegations.job_id
        JOIN runs ON runs.id = delegations.run_id
        JOIN moves ON moves.id = NEW.move_id
        JOIN events ON events.id = NEW.intent_event_id
        WHERE delegations.delegation_id = NEW.delegation_id
          AND delegations.invocation_id = NEW.invocation_id
          AND delegations.job_id = NEW.job_id
          AND delegations.run_id = NEW.run_id
          AND delegations.delegation_scope_digest = NEW.delegation_scope_digest
          AND delegations.active_operation_id = NEW.operation_id
          AND delegations.allowance_reserved = NEW.allowance_ordinal
          AND delegations.next_allowance_ordinal = NEW.allowance_ordinal + 1
          AND delegations.state IN ('active', 'exhausted')
          AND json_extract(delegations.delegation_scope_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(delegations.delegation_scope_json, '$.computer_binding_digest')
              = NEW.binding_digest
          AND json_extract(delegations.delegation_scope_json, '$.policy_digest')
              = NEW.policy_digest
          AND json_extract(delegations.delegation_scope_json, '$.limits_digest')
              = NEW.limits_digest
          AND json_extract(delegations.delegation_scope_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND jobs.id = NEW.job_id
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.id = NEW.run_id
          AND runs.job_id = NEW.job_id
          AND runs.state = 'running'
          AND moves.run_id = NEW.run_id
          AND moves.sequence = NEW.move_sequence
          AND moves.move_type = 'agent.run.computer_execution.v1'
          AND moves.state = 'running'
          AND events.event_type
              = 'kernel.computer.execution.run_delegated.intent_recorded'
          AND events.source = 'kernel.computer.execution'
          AND json_extract(events.payload_json, '$.schema_id')
              = CASE json_extract(delegations.delegation_scope_json, '$.command_origin')
                  WHEN 'remote.channel' THEN 'computer.execute.intent.remote_channel.v1'
                  ELSE 'computer.execute.intent.run_delegated.v1' END
          AND json_extract(events.payload_json, '$.schema_version') = 1
          AND json_extract(events.payload_json, '$.operation_id') = NEW.operation_id
          AND json_extract(events.payload_json, '$.invocation_id') = NEW.invocation_id
          AND json_extract(events.payload_json, '$.job_id') = NEW.job_id
          AND json_extract(events.payload_json, '$.run_id') = NEW.run_id
          AND json_extract(events.payload_json, '$.move_id') = NEW.move_id
          AND json_extract(events.payload_json, '$.move_sequence') = NEW.move_sequence
          AND json_extract(events.payload_json, '$.delegation_id') = NEW.delegation_id
          AND json_extract(events.payload_json, '$.delegation_scope_digest')
              = NEW.delegation_scope_digest
          AND json_extract(events.payload_json, '$.allowance_ordinal')
              = NEW.allowance_ordinal
          AND json_extract(events.payload_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(events.payload_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND json_extract(events.payload_json, '$.operation_request_commitment')
              = NEW.operation_request_commitment
          AND json_extract(events.payload_json, '$.recorded_at') = NEW.created_at
    ) THEN RAISE(ABORT, 'run-delegated computer intent projection is incoherent') END;
END;

CREATE TRIGGER computer_execution_run_delegated_reservation_acquire
AFTER INSERT ON agent_run_sequential_computer_operations
WHEN NEW.state = 'intent_recorded'
BEGIN
    INSERT INTO computer_execution_physical_resource_reservations (
        physical_resource_lock_id,
        operation_schema_id,
        operation_id,
        reserved_at
    ) VALUES (
        NEW.physical_resource_lock_id,
        NEW.schema_id,
        NEW.operation_id,
        NEW.created_at
    );
END;

CREATE TRIGGER agent_run_sequential_computer_approvals_insert_coherence
BEFORE INSERT ON agent_run_sequential_computer_operation_approvals
BEGIN
    SELECT CASE WHEN NEW.state != 'prepared'
        THEN RAISE(ABORT, 'new computer operation approval must be prepared') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = NEW.delegation_id
          AND delegation.invocation_id = NEW.invocation_id
          AND json_extract(delegation.delegation_scope_json, '$.remote_channel') IS json(NEW.remote_channel_json)
          AND delegation.job_id = NEW.job_id
          AND delegation.run_id = NEW.run_id
          AND delegation.state = 'active'
          AND delegation.revision = NEW.expected_delegation_revision
          AND delegation.active_operation_id IS NULL
          AND delegation.allowance_reserved
              < json_extract(delegation.delegation_scope_json, '$.allowance_total')
          AND delegation.next_allowance_ordinal = NEW.prospective_allowance_ordinal
          AND NEW.predicate_ordinal
              <= json_extract(delegation.delegation_scope_json, '$.predicate_count')
          AND NEW.issued_at >= delegation.state_changed_at
          AND NEW.issued_at
              < json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NEW.expires_at
              <= json_extract(delegation.delegation_scope_json, '$.expires_at')
          AND NOT EXISTS (
              SELECT 1
              FROM computer_execution_physical_resource_reservations AS reservation
              WHERE reservation.physical_resource_lock_id = json_extract(
                  delegation.delegation_scope_json,
                  '$.physical_resource_lock_id'
              )
          )
          AND jobs.job_type = 'agent.run.v1'
          AND jobs.state = 'running'
          AND runs.job_id = NEW.job_id
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'computer operation approval T0 predicate failed') END;
END;
