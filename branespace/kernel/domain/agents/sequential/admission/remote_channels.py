"""ADR-170 remote presenter identities; value validation never admits an effect."""

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    literal,
    uuid,
)
from branespace.kernel.domain.governance.remote_channels import (
    require_remote_approval_context,
    text_commitment,
)

REMOTE_RUN_PRESENTER_ID = "agent.run.presenter.remote_channel.v1"
REMOTE_RUN_APPROVAL_METHOD = "exact_remote_channel_control"
REMOTE_RUN_CHALLENGE_SCHEMA_ID = "agent.run.remote_channel.supervised_challenge.v1"
REMOTE_COMPUTER_POLICY_SCHEMA_ID = "computer.execute.remote_channel.policy.v1"
REMOTE_DELEGATION_SCOPE_SCHEMA_ID = "computer.execute.remote_channel.run_scope.v1"
REMOTE_COMPUTER_APPROVAL_SCHEMA_ID = "agent.run.remote_channel.computer_approval.v1"
REMOTE_COMPUTER_PLAN_SCHEMA_ID = "agent.run.remote_channel.computer_approval_plan.v1"
REMOTE_COMPUTER_PACKET_SCHEMA_ID = "agent.run.remote_channel.computer_approval_packet.v1"


def remote_actor(context):
    from branespace.kernel.domain.governance.remote_channels import (
        require_remote_approval_context,
        text_commitment,
    )

    require_remote_approval_context(context)
    return "remote.channel:" + text_commitment(context["route_id"])[7:]


def validate_remote_presenter_fields(payload):
    context = payload["remote_channel"]
    require_remote_approval_context(context)
    literal("command_origin", payload["command_origin"], "remote.channel")
    literal(
        "actor_id",
        payload["actor_id"],
        "remote.channel:" + text_commitment(context["route_id"])[7:],
    )
    literal("presenter_id", payload["presenter_id"], REMOTE_RUN_PRESENTER_ID)
    literal("approval_method", payload["approval_method"], REMOTE_RUN_APPROVAL_METHOD)
    uuid("presenter_session_id", payload["presenter_session_id"])
    if payload["host_generation_id"] != context["host_generation"]:
        raise ValueError("remote presenter generation differs")


def validate_remote_prepare_context(payload):
    context = payload["remote_channel"]
    require_remote_approval_context(context)
    uuid("presenter_session_id", payload["presenter_session_id"])
    turn = payload["request"].get("metadata", {}).get("branespace.conversation_turn.v1")
    if turn is None or (
        turn["conversation_id"],
        turn["turn_id"],
    ) != (context["conversation_id"], context["turn_id"]):
        raise ValueError("remote conversation turn differs")
    if any(
        item["approval_requirement"] != "per_operation" for item in payload["computer_predicates"]
    ):
        raise ValueError("remote computer effects require one-use approval")


def require_per_operation_run_plan(plan, *, remote):
    """Initial consent cannot delegate any effect to either interactive presenter."""
    from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
        SequentialRunChallengeValidationError,
    )
    from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
    )
    from branespace.kernel.domain.tools.agent.authority.initial_consent import (
        FUNCTION_TOOL_PLAN_SCHEMA_ID,
        FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS,
        is_function_tool_variant,
    )

    if (
        plan["command_origin"] != ("remote.channel" if remote else "local.http")
        or plan["presenter_id"]
        != (REMOTE_RUN_PRESENTER_ID if remote else SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID)
        or plan["approval_method"]
        != (REMOTE_RUN_APPROVAL_METHOD if remote else SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD)
        or plan["presenter_session_id"] is None
        or not plan["computer_predicates"]
        or any(
            predicate["approval_requirement"] != "per_operation"
            for predicate in plan["computer_predicates"]
        )
        or "function_tool_delegations" in plan
        or "response_construction" in plan
        or (
            is_function_tool_variant(plan, "plan")
            and (
                plan["schema_id"]
                != (
                    FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS["plan"]
                    if remote
                    else FUNCTION_TOOL_PLAN_SCHEMA_ID
                )
                or any(
                    binding["effective_policy"]["operation_approval_class"] != "per_operation"
                    for binding in plan["function_tool_bindings"]
                )
            )
        )
    ):
        raise SequentialRunChallengeValidationError(
            "implicit outer approval requires exact one-use approval for every effect."
        )
