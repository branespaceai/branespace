"""Shared delegation and SQLite run roots for the operation approval cases."""

from __future__ import annotations

from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    new_active_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_SCOPE = "app_home:/tmp/brane"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def approval_delegation(
    *, command_origin: str, physical_resource_lock_id: str = _DIGEST_1
) -> SequentialRunDelegation:
    return new_active_sequential_run_delegation(
        SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": _id(11),
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": command_origin,
                "authority_scope": _SCOPE,
                "challenge_id": _id(1),
                "invocation_id": _id(15),
                "job_id": _id(20),
                "run_id": _id(21),
                "execution_profile": "agent.run.sequential.trusted_host.v1",
                "agent_binding_digest": _DIGEST_1,
                "computer_binding_digest": _DIGEST_2,
                "physical_resource_lock_id": physical_resource_lock_id,
                "principal_digest": _DIGEST_2,
                "policy_digest": _DIGEST_1,
                "limits_digest": _DIGEST_2,
                "predicate_count": 2,
                "plan_commitment": _PLAN_COMMITMENT,
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "allowance_total": 2,
                "concurrency": 1,
                "issued_at": "2026-07-26T12:00:00Z",
                "approved_at": "2026-07-26T12:00:01Z",
                "consumed_at": "2026-07-26T12:00:02Z",
                "expires_at": "2026-07-26T12:10:02Z",
            }
        )
    )


def insert_run_root(
    connection, transactions, delegations, delegation: SequentialRunDelegation
) -> None:
    job_payload = {
        "schema_id": "agent.run.sequential.job_metadata.v1",
        "invocation_id": delegation.scope.invocation_id,
        "delegation_id": delegation.delegation_id,
        "delegation_scope_digest": delegation.delegation_scope_digest,
        "plan_commitment": _PLAN_COMMITMENT,
    }
    with transactions.transaction() as scope:
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES (?, 'agent.run.v1', 'running', ?)",
            (delegation.scope.job_id, encode_canonical_json(job_payload)),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
            (delegation.scope.run_id, delegation.scope.job_id),
        )
        delegations.create(scope=scope, delegation=delegation)
