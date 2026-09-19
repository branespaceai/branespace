-- Content-free initial consent state for ADR-123 sequential Runs.  The table
-- intentionally has no column capable of retaining a challenge token, goal,
-- request, cwd, predicate, displayed plan, or provider response.

CREATE TABLE agent_run_sequential_supervised_challenges (
    schema_id TEXT NOT NULL CHECK (
        schema_id = 'agent.run.supervised_challenge.sequential_trusted_host.v1'
    ),
    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
    challenge_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(challenge_id) = 36
        AND challenge_id = lower(challenge_id)
        AND challenge_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    invocation_id TEXT NOT NULL UNIQUE CHECK (
        length(invocation_id) = 36
        AND invocation_id = lower(invocation_id)
        AND invocation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    execution_profile TEXT NOT NULL CHECK (
        execution_profile = 'agent.run.sequential.trusted_host.v1'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')
    ),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    command_name TEXT NOT NULL CHECK (command_name = 'kernel.agent_runs.invoke'),
    command_origin TEXT NOT NULL CHECK (command_origin IN ('local.cli', 'local.http')),
    authority_scope TEXT NOT NULL CHECK (
        length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 8192
        AND instr(authority_scope, char(0)) = 0
        AND authority_scope = trim(authority_scope)
    ),
    presenter_id TEXT NOT NULL CHECK (
        presenter_id IN (
            'agent.run.presenter.local_cli_controlling_tty.v1',
            'agent.run.presenter.local_web_shell.v1'
        )
    ),
    approval_method TEXT NOT NULL CHECK (
        approval_method IN (
            'agent.run.approval.controlling_tty_exact_phrase.v1',
            'agent.run.approval.local_web_shell_explicit_action.v1'
        )
    ),
    warning_id TEXT NOT NULL CHECK (
        warning_id = 'agent.run.warning.trusted_host_delegation.v1'
    ),
    presenter_nonce TEXT NOT NULL UNIQUE CHECK (
        length(presenter_nonce) = 43
        AND presenter_nonce
            NOT GLOB '*[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-]*'
    ),
    presenter_session_id TEXT CHECK (
        presenter_session_id IS NULL
        OR (
            length(presenter_session_id) = 36
            AND presenter_session_id = lower(presenter_session_id)
            AND presenter_session_id NOT GLOB '*[^0123456789abcdef-]*'
        )
    ),
    host_generation_id TEXT NOT NULL CHECK (
        length(host_generation_id) = 36
        AND host_generation_id = lower(host_generation_id)
        AND host_generation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    agent_provider_id TEXT NOT NULL CHECK (
        length(CAST(agent_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(agent_provider_id, char(0)) = 0
    ),
    agent_provider_plugin_id TEXT NOT NULL CHECK (
        length(CAST(agent_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(agent_provider_plugin_id, char(0)) = 0
    ),
    agent_runtime_artifact_revision TEXT NOT NULL CHECK (
        length(agent_runtime_artifact_revision) = 71
        AND substr(agent_runtime_artifact_revision, 1, 7) = 'sha256:'
        AND substr(agent_runtime_artifact_revision, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    model_provider_id TEXT NOT NULL CHECK (
        length(CAST(model_provider_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_id, char(0)) = 0
    ),
    model_provider_plugin_id TEXT NOT NULL CHECK (
        length(CAST(model_provider_plugin_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_plugin_id, char(0)) = 0
    ),
    model_id TEXT NOT NULL CHECK (
        length(CAST(model_id AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_id, char(0)) = 0
    ),
    model_provider_class TEXT NOT NULL CHECK (
        length(CAST(model_provider_class AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_provider_class, char(0)) = 0
    ),
    model_data_egress_class TEXT NOT NULL CHECK (
        length(CAST(model_data_egress_class AS BLOB)) BETWEEN 1 AND 255
        AND instr(model_data_egress_class, char(0)) = 0
    ),
    memory_mode TEXT NOT NULL CHECK (memory_mode IN ('disabled', 'bound')),
    memory_plugin_id TEXT,
    memory_recall_provider_id TEXT,
    memory_observe_provider_id TEXT,
    memory_scope_id TEXT,
    resource_reference TEXT NOT NULL CHECK (
        length(resource_reference) = 36
        AND resource_reference = lower(resource_reference)
        AND resource_reference NOT GLOB '*[^0123456789abcdef-]*'
    ),
    resource_descriptor_digest TEXT NOT NULL CHECK (
        length(resource_descriptor_digest) = 71
        AND substr(resource_descriptor_digest, 1, 7) = 'sha256:'
        AND substr(resource_descriptor_digest, 8)
            NOT GLOB '*[^0123456789abcdef]*'
    ),
    principal_class TEXT NOT NULL CHECK (principal_class = 'current_user'),
    agent_binding_digest TEXT NOT NULL CHECK (
        length(agent_binding_digest) = 71
        AND substr(agent_binding_digest, 1, 7) = 'sha256:'
        AND substr(agent_binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    computer_binding_digest TEXT NOT NULL CHECK (
        length(computer_binding_digest) = 71
        AND substr(computer_binding_digest, 1, 7) = 'sha256:'
        AND substr(computer_binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    physical_resource_lock_id TEXT NOT NULL CHECK (
        length(physical_resource_lock_id) = 71
        AND substr(physical_resource_lock_id, 1, 7) = 'sha256:'
        AND substr(physical_resource_lock_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    policy_digest TEXT NOT NULL CHECK (
        length(policy_digest) = 71
        AND substr(policy_digest, 1, 7) = 'sha256:'
        AND substr(policy_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    limits_digest TEXT NOT NULL CHECK (
        length(limits_digest) = 71
        AND substr(limits_digest, 1, 7) = 'sha256:'
        AND substr(limits_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    predicate_count INTEGER NOT NULL CHECK (predicate_count BETWEEN 1 AND 16),
    computer_output_flow_id TEXT NOT NULL CHECK (
        computer_output_flow_id
            = 'computer.output_to_agent_bound_model_and_local_operator.v1'
    ),
    concurrency INTEGER NOT NULL CHECK (concurrency = 1),
    plan_commitment TEXT NOT NULL UNIQUE CHECK (
        length(plan_commitment) = 76
        AND substr(plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(plan_commitment, 13) NOT GLOB '*[^0123456789abcdef]*'
    ),
    fingerprint TEXT NOT NULL CHECK (
        length(fingerprint) = 16
        AND fingerprint NOT GLOB '*[^0123456789abcdef]*'
        AND fingerprint = substr(plan_commitment, 13, 16)
    ),
    request_schema_id TEXT NOT NULL CHECK (request_schema_id = 'agent.run.request.v1'),
    computer_allowance INTEGER NOT NULL CHECK (computer_allowance BETWEEN 1 AND 16),
    delegation_lifetime_seconds INTEGER NOT NULL CHECK (
        delegation_lifetime_seconds BETWEEN 1 AND 3600
    ),
    issued_at TEXT NOT NULL CHECK (
        length(issued_at) = 20
        AND unixepoch(issued_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', issued_at) = issued_at
    ),
    expires_at TEXT NOT NULL CHECK (
        length(expires_at) = 20
        AND unixepoch(expires_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', expires_at) = expires_at
        AND unixepoch(expires_at) - unixepoch(issued_at) = 300
    ),
    state_changed_at TEXT NOT NULL CHECK (
        length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= issued_at
    ),
    approved_at TEXT CHECK (
        approved_at IS NULL
        OR (
            length(approved_at) = 20
            AND unixepoch(approved_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', approved_at) = approved_at
        )
    ),
    consumed_at TEXT CHECK (
        consumed_at IS NULL
        OR (
            length(consumed_at) = 20
            AND unixepoch(consumed_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', consumed_at) = consumed_at
        )
    ),
    job_id TEXT UNIQUE REFERENCES jobs(id) DEFERRABLE INITIALLY DEFERRED,
    run_id TEXT UNIQUE REFERENCES runs(id) DEFERRABLE INITIALLY DEFERRED,
    delegation_id TEXT UNIQUE
        REFERENCES agent_run_sequential_delegations(delegation_id)
        DEFERRABLE INITIALLY DEFERRED,
    invalidation_code TEXT CHECK (
        invalidation_code IS NULL
        OR invalidation_code IN (
            'expired', 'generation_changed', 'agent_binding_changed',
            'computer_binding_changed', 'policy_changed', 'limits_changed',
            'predicate_changed', 'presenter_denied', 'replaced',
            'memory_owner_unavailable'
        )
    ),
    CHECK (
        (
            presenter_session_id IS NULL
            AND presenter_id = 'agent.run.presenter.local_cli_controlling_tty.v1'
            AND approval_method
                = 'agent.run.approval.controlling_tty_exact_phrase.v1'
        ) OR (
            command_origin = 'local.http'
            AND presenter_session_id IS NOT NULL
            AND presenter_id = 'agent.run.presenter.local_web_shell.v1'
            AND approval_method
                = 'agent.run.approval.local_web_shell_explicit_action.v1'
        )
    ),
    CHECK (
        (
            memory_mode = 'disabled'
            AND memory_plugin_id IS NULL
            AND memory_recall_provider_id IS NULL
            AND memory_observe_provider_id IS NULL
            AND memory_scope_id IS NULL
        ) OR (
            memory_mode = 'bound'
            AND memory_plugin_id IS NOT NULL
            AND memory_recall_provider_id IS NOT NULL
            AND memory_observe_provider_id IS NOT NULL
            AND memory_scope_id IS NOT NULL
        )
    ),
    CHECK (
        (
            state = 'prepared'
            AND state_changed_at = issued_at
            AND state_changed_at < expires_at
            AND approved_at IS NULL
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'approved'
            AND approved_at = state_changed_at
            AND approved_at < expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'consumed'
            AND approved_at IS NOT NULL
            AND consumed_at = state_changed_at
            AND approved_at <= consumed_at
            AND consumed_at < expires_at
            AND job_id IS NOT NULL
            AND run_id IS NOT NULL
            AND delegation_id IS NOT NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'expired'
            AND state_changed_at >= expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code = 'expired'
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
        ) OR (
            state = 'invalidated'
            AND state_changed_at < expires_at
            AND consumed_at IS NULL
            AND job_id IS NULL
            AND run_id IS NULL
            AND delegation_id IS NULL
            AND invalidation_code IS NOT NULL
            AND invalidation_code != 'expired'
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
            AND (
                invalidation_code != 'memory_owner_unavailable'
                OR memory_mode = 'bound'
            )
        )
    )
);

CREATE UNIQUE INDEX agent_run_sequential_challenges_active_scope_resource_uq
ON agent_run_sequential_supervised_challenges (
    authority_scope, physical_resource_lock_id
)
WHERE state IN ('prepared', 'approved');

CREATE INDEX agent_run_sequential_challenges_state_expiry_idx
ON agent_run_sequential_supervised_challenges (
    state, expires_at, challenge_id
)
WHERE state IN ('prepared', 'approved');

-- The two supervised challenge profiles share the DB-wide active ceiling and
-- cannot simultaneously own the same authority-scope/resource tuple.  The
-- application store performs replacement; these triggers are the fail-closed
-- invariant for every other writer.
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

CREATE TRIGGER computer_supervised_challenges_cross_profile_insert
BEFORE INSERT ON computer_supervised_challenges
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM agent_run_sequential_supervised_challenges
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

CREATE TRIGGER agent_run_sequential_challenges_transition_discipline
BEFORE UPDATE ON agent_run_sequential_supervised_challenges
BEGIN
    SELECT CASE WHEN OLD.state IN ('consumed', 'expired', 'invalidated')
        OR NEW.schema_id != OLD.schema_id
        OR NEW.schema_version != OLD.schema_version
        OR NEW.challenge_id != OLD.challenge_id
        OR NEW.invocation_id != OLD.invocation_id
        OR NEW.execution_profile != OLD.execution_profile
        OR NEW.actor_id != OLD.actor_id
        OR NEW.command_name != OLD.command_name
        OR NEW.command_origin != OLD.command_origin
        OR NEW.authority_scope != OLD.authority_scope
        OR NEW.presenter_id != OLD.presenter_id
        OR NEW.approval_method != OLD.approval_method
        OR NEW.warning_id != OLD.warning_id
        OR NEW.presenter_nonce != OLD.presenter_nonce
        OR NEW.presenter_session_id IS NOT OLD.presenter_session_id
        OR NEW.host_generation_id != OLD.host_generation_id
        OR NEW.agent_provider_id != OLD.agent_provider_id
        OR NEW.agent_provider_plugin_id != OLD.agent_provider_plugin_id
        OR NEW.agent_runtime_artifact_revision != OLD.agent_runtime_artifact_revision
        OR NEW.model_provider_id != OLD.model_provider_id
        OR NEW.model_provider_plugin_id != OLD.model_provider_plugin_id
        OR NEW.model_id != OLD.model_id
        OR NEW.model_provider_class != OLD.model_provider_class
        OR NEW.model_data_egress_class != OLD.model_data_egress_class
        OR NEW.memory_mode != OLD.memory_mode
        OR NEW.memory_plugin_id IS NOT OLD.memory_plugin_id
        OR NEW.memory_recall_provider_id IS NOT OLD.memory_recall_provider_id
        OR NEW.memory_observe_provider_id IS NOT OLD.memory_observe_provider_id
        OR NEW.memory_scope_id IS NOT OLD.memory_scope_id
        OR NEW.resource_reference != OLD.resource_reference
        OR NEW.resource_descriptor_digest != OLD.resource_descriptor_digest
        OR NEW.principal_class != OLD.principal_class
        OR NEW.agent_binding_digest != OLD.agent_binding_digest
        OR NEW.computer_binding_digest != OLD.computer_binding_digest
        OR NEW.physical_resource_lock_id != OLD.physical_resource_lock_id
        OR NEW.policy_digest != OLD.policy_digest
        OR NEW.limits_digest != OLD.limits_digest
        OR NEW.predicate_count != OLD.predicate_count
        OR NEW.computer_output_flow_id != OLD.computer_output_flow_id
        OR NEW.concurrency != OLD.concurrency
        OR NEW.plan_commitment != OLD.plan_commitment
        OR NEW.fingerprint != OLD.fingerprint
        OR NEW.request_schema_id != OLD.request_schema_id
        OR NEW.computer_allowance != OLD.computer_allowance
        OR NEW.delegation_lifetime_seconds != OLD.delegation_lifetime_seconds
        OR NEW.issued_at != OLD.issued_at
        OR NEW.expires_at != OLD.expires_at
        OR NEW.state_changed_at < OLD.state_changed_at
        OR (OLD.state = 'prepared' AND NEW.state NOT IN ('approved', 'expired', 'invalidated'))
        OR (OLD.state = 'approved' AND NEW.state NOT IN ('consumed', 'expired', 'invalidated'))
    THEN RAISE(ABORT, 'invalid sequential Run challenge transition') END;
END;

CREATE TRIGGER agent_run_sequential_challenges_consumed_coherence
BEFORE UPDATE ON agent_run_sequential_supervised_challenges
WHEN NEW.state = 'consumed'
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM agent_run_sequential_delegations AS delegation
        JOIN jobs ON jobs.id = delegation.job_id
        JOIN runs ON runs.id = delegation.run_id
        WHERE delegation.delegation_id = NEW.delegation_id
          AND delegation.challenge_id = NEW.challenge_id
          AND delegation.invocation_id = NEW.invocation_id
          AND delegation.job_id = NEW.job_id
          AND delegation.run_id = NEW.run_id
          AND json_extract(delegation.delegation_scope_json, '$.command_origin')
              = NEW.command_origin
          AND json_extract(delegation.delegation_scope_json, '$.authority_scope')
              = NEW.authority_scope
          AND json_extract(delegation.delegation_scope_json, '$.agent_binding_digest')
              = NEW.agent_binding_digest
          AND json_extract(delegation.delegation_scope_json, '$.computer_binding_digest')
              = NEW.computer_binding_digest
          AND json_extract(delegation.delegation_scope_json, '$.physical_resource_lock_id')
              = NEW.physical_resource_lock_id
          AND json_extract(delegation.delegation_scope_json, '$.policy_digest')
              = NEW.policy_digest
          AND json_extract(delegation.delegation_scope_json, '$.limits_digest')
              = NEW.limits_digest
          AND json_extract(delegation.delegation_scope_json, '$.predicate_count')
              = NEW.predicate_count
          AND json_extract(delegation.delegation_scope_json, '$.plan_commitment')
              = NEW.plan_commitment
          AND json_extract(delegation.delegation_scope_json, '$.allowance_total')
              = NEW.computer_allowance
          AND json_extract(delegation.delegation_scope_json, '$.issued_at')
              = NEW.issued_at
          AND json_extract(delegation.delegation_scope_json, '$.approved_at')
              = NEW.approved_at
          AND json_extract(delegation.delegation_scope_json, '$.consumed_at')
              = NEW.consumed_at
          AND unixepoch(json_extract(delegation.delegation_scope_json, '$.expires_at'))
              - unixepoch(NEW.consumed_at) = NEW.delegation_lifetime_seconds
          AND jobs.state = 'running'
          AND runs.state = 'running'
    ) THEN RAISE(ABORT, 'consumed sequential Run challenge lacks its lifecycle') END;
END;
