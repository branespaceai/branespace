-- Admit only the optional-attachment profile and its exact v4 request pair.
-- Preserve the existing challenge lifecycle, commitments, resource exclusions
-- and every trigger/index. No approval, Run or authority is created.

DROP TRIGGER "agent_run_sequential_challenges_consumed_coherence";

DROP TRIGGER "agent_run_sequential_challenges_cross_profile_insert";

DROP TRIGGER "agent_run_sequential_challenges_legacy_schema_insert";

DROP TRIGGER "agent_run_sequential_challenges_transition_discipline";

DROP TRIGGER "agent_run_sequential_challenges_v2_display_insert";

DROP TRIGGER "computer_supervised_challenges_cross_profile_insert";

CREATE TABLE agent_run_sequential_supervised_challenges_v61 (
    schema_id TEXT NOT NULL CHECK (
        schema_id IN (
            'agent.run.supervised_challenge.sequential_trusted_host.v1',
            'agent.run.supervised_challenge.sequential_trusted_host.v2'
        )
    ),
    schema_version INTEGER NOT NULL,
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
        execution_profile IN (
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
            'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
        )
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
    warning_id TEXT NOT NULL,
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
    request_schema_id TEXT NOT NULL CHECK (
        (
            execution_profile = 'agent.run.sequential.trusted_host.v1'
            AND request_schema_id = 'agent.run.request.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.contextual.request.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v2'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v2'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v3'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v3'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v1'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_tools_trusted_host.v4'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v2'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v4'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v2'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_tools_trusted_host.v5'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v3'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_function_tools_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation.v2'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v3'
        ) OR (
            execution_profile = 'agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2'
            AND request_schema_id = 'agent.run.request.sequential_conversation_contextual.v4'
        )
    ),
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
            'memory_owner_unavailable', 'response_construction_changed'
        )
    ),
    response_construction_json TEXT,
    response_construction_display_digest TEXT,
    CHECK (
        (
            schema_id = 'agent.run.supervised_challenge.sequential_trusted_host.v1'
            AND schema_version = 1
            AND warning_id = 'agent.run.warning.trusted_host_delegation.v1'
            AND response_construction_json IS NULL
            AND response_construction_display_digest IS NULL
            AND invalidation_code IS NOT 'response_construction_changed'
        ) OR (
            schema_id = 'agent.run.supervised_challenge.sequential_trusted_host.v2'
            AND schema_version = 2
            AND warning_id = 'agent.run.warning.trusted_host_delegation.v2'
            AND response_construction_json IS NOT NULL
            AND length(CAST(response_construction_json AS BLOB)) BETWEEN 2 AND 262144
            AND json_valid(response_construction_json)
            AND json_type(response_construction_json) IS 'object'
            AND json(response_construction_json) IS response_construction_json
            AND response_construction_display_digest IS NOT NULL
            AND length(response_construction_display_digest) = 71
            AND substr(response_construction_display_digest, 1, 7) = 'sha256:'
            AND substr(response_construction_display_digest, 8)
                NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    CHECK (
        response_construction_json IS NULL
        OR (
            json_remove(
                response_construction_json,
                '$.schema_id', '$.schema_version', '$.profile_id', '$.profile_revision',
                '$.selection', '$.selection_digest', '$.source_adapter_id',
                '$.source_response_schema_id', '$.construction_port_id', '$.subject_id',
                '$.operator_capability_name', '$.operator_contract_id',
                '$.operator_contract_digest', '$.operator_request_schema_id',
                '$.operator_response_schema_id', '$.stages', '$.execution_location',
                '$.mediated_nested_effects', '$.containment', '$.purpose', '$.gate_id',
                '$.sink_contract_id', '$.sink_adapter_id', '$.command_result_schema_id',
                '$.failure_policy', '$.fallback_policy', '$.retry_policy'
            ) IS '{}'
            AND json_extract(response_construction_json, '$.schema_id')
                IS 'agent.run.sequential.response_construction_display.v1'
            AND json_extract(response_construction_json, '$.schema_version') IS 1
            AND json_extract(response_construction_json, '$.profile_id')
                IS 'agent.run.sequential.response_construction.explicit.v1'
            AND json_extract(response_construction_json, '$.profile_revision')
                IS 'sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596'
            AND json_extract(response_construction_json, '$.source_adapter_id')
                IS 'agent.run.sequential.response_source.v1'
            AND json_extract(response_construction_json, '$.source_response_schema_id')
                IS 'agent.run.sequential.response.v1'
            AND json_extract(response_construction_json, '$.construction_port_id')
                IS 'agent.run.sequential.response.before_disclosure.v1'
            AND json_extract(response_construction_json, '$.subject_id')
                IS 'agent.run.sequential.public_text_subject.v1'
            AND json_extract(response_construction_json, '$.operator_capability_name')
                IS 'agent.run.sequential.response.transform'
            AND json_extract(response_construction_json, '$.operator_contract_id')
                IS 'agent.run.sequential.response.transform.public_text.v1'
            AND json_extract(response_construction_json, '$.operator_contract_digest')
                IS 'sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b'
            AND json_extract(response_construction_json, '$.operator_request_schema_id')
                IS 'agent.run.sequential.response.transform.request.public_text.v1'
            AND json_extract(response_construction_json, '$.operator_response_schema_id')
                IS 'agent.run.sequential.response.transform.response.public_text.v1'
            AND json_type(response_construction_json, '$.selection') IS 'object'
            AND json_type(response_construction_json, '$.stages') IS 'array'
            AND json_array_length(response_construction_json, '$.stages') BETWEEN 0 AND 32
            AND json_array_length(response_construction_json, '$.stages')
                = json_array_length(
                    response_construction_json,
                    '$.selection.operator_provider_ids'
                )
            AND json_extract(response_construction_json, '$.execution_location')
                IS 'local_same_process'
            AND json_extract(response_construction_json, '$.mediated_nested_effects') IS 'none'
            AND json_extract(response_construction_json, '$.containment') IS 'none'
            AND json_extract(response_construction_json, '$.purpose')
                IS 'Transform the current public response candidate before mandatory host disclosure gating.'
            AND json_extract(response_construction_json, '$.gate_id')
                IS 'agent.run.sequential.public_response_gate.v1'
            AND json_extract(response_construction_json, '$.sink_contract_id')
                IS 'agent.run.sequential.public_response_disclosure.v1'
            AND (
                (command_origin = 'local.cli' AND json_extract(
                    response_construction_json, '$.sink_adapter_id'
                ) IS 'agent.run.sequential.public_response_sink.local_cli.v1')
                OR (command_origin = 'local.http' AND json_extract(
                    response_construction_json, '$.sink_adapter_id'
                ) IS 'agent.run.sequential.public_response_sink.local_http.v1')
            )
            AND json_extract(response_construction_json, '$.command_result_schema_id')
                IS 'agent.run.sequential.command_result.v2'
            AND json_extract(response_construction_json, '$.failure_policy') IS 'withhold'
            AND json_extract(response_construction_json, '$.fallback_policy') IS 'none'
            AND json_extract(response_construction_json, '$.retry_policy') IS 'none'
        )
    ),
    CHECK (
        response_construction_json IS NULL
        OR (
            json_remove(
                json_extract(response_construction_json, '$.selection'),
                '$.schema_id', '$.schema_version', '$.operator_provider_ids'
            ) IS '{}'
            AND json_extract(response_construction_json, '$.selection.schema_id')
                IS 'agent.run.sequential.response_construction_selection.v1'
            AND json_extract(response_construction_json, '$.selection.schema_version') IS 1
            AND json_type(
                response_construction_json,
                '$.selection.operator_provider_ids'
            ) IS 'array'
            AND json_array_length(
                response_construction_json,
                '$.selection.operator_provider_ids'
            ) BETWEEN 0 AND 32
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

INSERT INTO agent_run_sequential_supervised_challenges_v61 (
    "schema_id", "schema_version", "challenge_id", "invocation_id",
    "execution_profile", "state", "actor_id", "command_name",
    "command_origin", "authority_scope", "presenter_id", "approval_method",
    "warning_id", "presenter_nonce", "presenter_session_id", "host_generation_id",
    "agent_provider_id", "agent_provider_plugin_id", "agent_runtime_artifact_revision", "model_provider_id",
    "model_provider_plugin_id", "model_id", "model_provider_class", "model_data_egress_class",
    "memory_mode", "memory_plugin_id", "memory_recall_provider_id", "memory_observe_provider_id",
    "memory_scope_id", "resource_reference", "resource_descriptor_digest", "principal_class",
    "agent_binding_digest", "computer_binding_digest", "physical_resource_lock_id", "policy_digest",
    "limits_digest", "predicate_count", "computer_output_flow_id", "concurrency",
    "plan_commitment", "fingerprint", "request_schema_id", "computer_allowance",
    "delegation_lifetime_seconds", "issued_at", "expires_at", "state_changed_at",
    "approved_at", "consumed_at", "job_id", "run_id",
    "delegation_id", "invalidation_code", "response_construction_json", "response_construction_display_digest"
)
SELECT
    "schema_id", "schema_version", "challenge_id", "invocation_id",
    "execution_profile", "state", "actor_id", "command_name",
    "command_origin", "authority_scope", "presenter_id", "approval_method",
    "warning_id", "presenter_nonce", "presenter_session_id", "host_generation_id",
    "agent_provider_id", "agent_provider_plugin_id", "agent_runtime_artifact_revision", "model_provider_id",
    "model_provider_plugin_id", "model_id", "model_provider_class", "model_data_egress_class",
    "memory_mode", "memory_plugin_id", "memory_recall_provider_id", "memory_observe_provider_id",
    "memory_scope_id", "resource_reference", "resource_descriptor_digest", "principal_class",
    "agent_binding_digest", "computer_binding_digest", "physical_resource_lock_id", "policy_digest",
    "limits_digest", "predicate_count", "computer_output_flow_id", "concurrency",
    "plan_commitment", "fingerprint", "request_schema_id", "computer_allowance",
    "delegation_lifetime_seconds", "issued_at", "expires_at", "state_changed_at",
    "approved_at", "consumed_at", "job_id", "run_id",
    "delegation_id", "invalidation_code", "response_construction_json", "response_construction_display_digest"
FROM agent_run_sequential_supervised_challenges;

DROP TABLE agent_run_sequential_supervised_challenges;

ALTER TABLE agent_run_sequential_supervised_challenges_v61 RENAME TO agent_run_sequential_supervised_challenges;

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
        OR NEW.response_construction_json IS NOT OLD.response_construction_json
        OR NEW.response_construction_display_digest
            IS NOT OLD.response_construction_display_digest
        OR NEW.state_changed_at < OLD.state_changed_at
        OR (OLD.state = 'prepared' AND NEW.state NOT IN ('approved', 'expired', 'invalidated'))
        OR (OLD.state = 'approved' AND NEW.state NOT IN ('consumed', 'expired', 'invalidated'))
    THEN RAISE(ABORT, 'invalid sequential Run challenge transition') END;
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
