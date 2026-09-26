"""Exact local-surface composition gate for ADR-123 initial Run challenges."""

from __future__ import annotations

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    is_function_tool_variant,
)


def _require_initial_composition(
    *,
    authority_scope: str,
    prepare_result: SequentialRunPrepareResult,
    binding: SequentialAgentRunBinding,
    computer_policy: SequentialRunComputerPolicy,
    computer_limits: SequentialRunComputerLimits,
    expected_command_origin: str,
) -> SequentialRunPrepareResult:
    if (
        type(prepare_result) is not SequentialRunPrepareResult
        or type(binding) is not SequentialAgentRunBinding
        or type(computer_policy) is not SequentialRunComputerPolicy
        or type(computer_limits) is not SequentialRunComputerLimits
        or type(authority_scope) is not str
        or expected_command_origin not in {"local.cli", "local.http", "remote.channel"}
    ):
        raise TypeError("initial Run composition values are not exact.")
    parsed = parse_sequential_run_prepare_result(prepare_result.to_transport_payload())
    if parsed.to_transport_payload() != prepare_result.to_transport_payload():
        raise ValueError("initial Run prepare result failed strict round-trip.")
    plan = prepare_result.plan.payload
    computer = binding.computer_binding
    policy = computer_policy.payload
    descriptor = prepare_result.challenge_packet.safe_computer_resource_descriptor.payload
    function_tools = is_function_tool_variant(plan, "plan")
    if function_tools != (binding.payload["schema_id"] == "agent.run.sequential.binding.v2") or (
        function_tools
        and (
            plan["execution_profile"] != binding.payload["execution_profile"]
            or plan["function_tool_binding_set_digest"]
            != binding.payload["function_tool_binding_set_digest"]
            or plan["function_tool_bindings"] != binding.payload["function_tool_bindings"]
        )
    ):
        raise ValueError("initial Run function-tool composition is inconsistent.")
    if function_tools:
        request = prepare_result.challenge_packet.prepare_request.payload
        for name in ("image_generation", "web_search"):
            native = binding.payload[name + "_binding"]
            if any(
                request[name + "_" + key] != (None if native is None else native[key])
                for key in ("provider_id", "provider_plugin_id", "model_id")
            ):
                raise ValueError("initial Run native-tool composition is inconsistent.")
    pairs = (
        (plan["command_origin"], expected_command_origin),
        (plan["authority_scope"], authority_scope),
        (plan["warning_id"], SEQUENTIAL_RUN_COMPUTER_WARNING_ID),
        (plan["host_generation_id"], binding.payload["host_generation_id"]),
        (plan["agent_provider_id"], binding.payload["agent_provider_id"]),
        (
            plan["agent_provider_plugin_id"],
            binding.payload["agent_provider_plugin_id"],
        ),
        (
            plan["agent_runtime_artifact_revision"],
            binding.payload["agent_runtime_artifact_revision"],
        ),
        (plan["model_provider_id"], binding.payload["model_provider_id"]),
        (
            plan["model_provider_plugin_id"],
            binding.payload["model_provider_plugin_id"],
        ),
        (plan["model_id"], binding.payload["model_id"]),
        (plan["memory_mode"], binding.payload["memory_mode"]),
        (plan["memory_plugin_id"], binding.payload["memory_plugin_id"]),
        (
            plan["memory_recall_provider_id"],
            binding.payload["memory_recall_provider_id"],
        ),
        (
            plan["memory_observe_provider_id"],
            binding.payload["memory_observe_provider_id"],
        ),
        (plan["memory_scope_id"], binding.payload["memory_scope_id"]),
        (plan["agent_binding_digest"], binding.digest),
        (plan["computer_binding_digest"], binding.computer_binding_digest),
        (plan["resource_reference"], computer["resource_reference"]),
        (
            plan["resource_descriptor_digest"],
            computer["resource_descriptor_digest"],
        ),
        (plan["principal_class"], computer["principal_class"]),
        (plan["policy_digest"], computer_policy.digest),
        (plan["limits_digest"], computer_limits.digest),
        (plan["computer_output_flow_id"], SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID),
        (plan["concurrency"], 1),
        (policy["presenter_id"], plan["presenter_id"]),
        (policy["approval_method"], plan["approval_method"]),
        (policy["warning_id"], plan["warning_id"]),
        (policy["limits_digest"], computer_limits.digest),
        (policy["predicate_count"], len(plan["computer_predicates"])),
        (policy["computer_allowance"], plan["computer_allowance"]),
        (
            policy["delegation_lifetime_seconds"],
            plan["delegation_lifetime_seconds"],
        ),
        (policy["computer_output_flow_id"], plan["computer_output_flow_id"]),
        (computer["policy_digest"], computer_policy.digest),
        (computer["limits_digest"], computer_limits.digest),
        (descriptor["resource_reference"], computer["resource_reference"]),
        (descriptor["descriptor_digest"], computer["resource_descriptor_digest"]),
        (
            descriptor["descriptor_revision"],
            computer["resource_descriptor_revision"],
        ),
        (descriptor["principal_class"], computer["principal_class"]),
        (descriptor["trust_class"], computer["trust_class"]),
        (descriptor["containment"], computer["containment"]),
        (descriptor["contract_id"], computer["contract_id"]),
        (descriptor["contract_digest"], computer["contract_digest"]),
        (
            descriptor["contract_steward_plugin_id"],
            computer["contract_steward_plugin_id"],
        ),
    )
    presenter_pair = (plan["presenter_id"], plan["approval_method"])
    cli_pair = (
        SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    )
    web_pair = (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    )
    presenter_is_exact = (
        expected_command_origin == "local.cli"
        and presenter_pair == cli_pair
        and plan["presenter_session_id"] is None
    ) or (
        expected_command_origin == "local.http"
        and (
            (
                presenter_pair == cli_pair
                and plan["presenter_session_id"] is None
                and all(
                    predicate["approval_requirement"] == "run_delegated"
                    for predicate in plan["computer_predicates"]
                )
            )
            or (presenter_pair == web_pair and plan["presenter_session_id"] is not None)
        )
    )
    if expected_command_origin == "remote.channel":
        from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
            REMOTE_RUN_APPROVAL_METHOD,
            REMOTE_RUN_PRESENTER_ID,
            require_per_operation_run_plan,
        )

        require_per_operation_run_plan(plan, remote=True)
        presenter_is_exact = (
            presenter_pair == (REMOTE_RUN_PRESENTER_ID, REMOTE_RUN_APPROVAL_METHOD)
            and policy["actor_id"] == plan["actor_id"]
        )
    if (
        any(left != right for left, right in pairs)
        or not presenter_is_exact
        or presenter_pair != (policy["presenter_id"], policy["approval_method"])
        or expected_command_origin not in tuple(policy["allowed_origins"])
    ):
        raise ValueError("initial Run surface composition is inconsistent.")
    return prepare_result


__all__: tuple[str, ...] = ()
