"""Fixed challenge inputs shared by ordinary and response-construction plans."""

from __future__ import annotations

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
)

_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _request() -> dict[str, object]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "vector"}]}


def _predicates() -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def prepare_payload(*, presenter_session_id: str | None = None) -> dict[str, object]:
    return {
        "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "example-model",
        "presenter_session_id": presenter_session_id,
        "memory_mode": "bound",
        "memory_recall_provider_id": "memory.recall.example",
        "memory_observe_provider_id": "memory.observe.example",
        "memory_scope_id": "memory.scope.example",
        "resource_reference": _id(5),
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": _request(),
    }


def plan_payload(
    *,
    descriptor_digest: str,
    command_origin: str = "local.cli",
    presenter_id: str = SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    approval_method: str = SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    presenter_session_id: str | None = None,
) -> dict[str, object]:
    return {
        "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 1,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": _id(4),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": command_origin,
        "actor_id": "local.node.operator",
        "authority_scope": "app_home:/tmp/brane",
        "presenter_id": presenter_id,
        "approval_method": approval_method,
        "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
        "presenter_nonce": _NONCE,
        "presenter_session_id": presenter_session_id,
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": _DIGEST_1,
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "bound",
        "memory_plugin_id": "plugin.memory.example",
        "memory_recall_provider_id": "memory.recall.example",
        "memory_observe_provider_id": "memory.observe.example",
        "memory_scope_id": "memory.scope.example",
        "resource_reference": _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": _DIGEST_3,
        "computer_binding_digest": _DIGEST_4,
        "policy_digest": _DIGEST_5,
        "limits_digest": _DIGEST_6,
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "issued_at": "2026-07-26T12:00:00Z",
        "challenge_expires_at": "2026-07-26T12:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": _request(),
    }
