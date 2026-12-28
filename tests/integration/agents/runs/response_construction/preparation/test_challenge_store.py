from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.agents.challenges.store import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.computer_executions.store import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as construction,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.ports.computer.computer_executions import ComputerChallengePreparationState
from tests.support.agents.sequential.response_vectors import (
    display_payload,
    selection_payload,
)
from tests.support.computer.persistence.sqlite import (
    _prepared_challenge as _prepared_direct_challenge,
)

_ISSUED = "2026-07-26T12:00:00Z"
_AFTER_ISSUED = "2026-07-26T12:00:01Z"
_EXPIRES = "2026-07-26T12:05:00Z"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)


class SequentialResponseConstructionChallengePersistenceTests(unittest.TestCase):
    def test_direct_profile_atomically_replaces_active_v2_tuple(self) -> None:
        challenge = _v2_challenge()
        direct_candidate = replace(
            _prepared_direct_challenge(9_501, issued_at=_AFTER_ISSUED),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            sequential = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                sequential.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            with transactions.transaction() as scope:
                result = direct.prepare_challenge(
                    scope=scope,
                    challenge=direct_candidate,
                    now=_AFTER_ISSUED,
                )
            replaced = sequential.get(challenge.challenge_id)

        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, direct_candidate)
        self.assertIsInstance(
            replaced,
            SequentialRunResponseConstructionSupervisedChallenge,
        )
        self.assertIs(
            replaced.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
        )

    def test_direct_profile_expires_stale_v2_before_admission(self) -> None:
        challenge = _v2_challenge()
        direct_candidate = replace(
            _prepared_direct_challenge(9_502, issued_at=_EXPIRES),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            sequential = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                sequential.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            with transactions.transaction() as scope:
                result = direct.prepare_challenge(
                    scope=scope,
                    challenge=direct_candidate,
                    now=_EXPIRES,
                )
            expired = sequential.get(challenge.challenge_id)

        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, direct_candidate)
        self.assertIsInstance(
            expired,
            SequentialRunResponseConstructionSupervisedChallenge,
        )
        self.assertIs(
            expired.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.EXPIRED,
        )


def _v1_challenge() -> SequentialRunSupervisedChallenge:
    return SequentialRunSupervisedChallenge(
        {
            "schema_id": SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
            "schema_version": 1,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "state": "prepared",
            "actor_id": "local.node.operator",
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "authority_scope": "app_home:/tmp/brane",
            "presenter_id": "agent.run.presenter.local_cli_controlling_tty.v1",
            "approval_method": "agent.run.approval.controlling_tty_exact_phrase.v1",
            "warning_id": "agent.run.warning.trusted_host_delegation.v1",
            "presenter_nonce": "A" * 43,
            "presenter_session_id": None,
            "host_generation_id": _id(4),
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
            "resource_descriptor_digest": _DIGEST_2,
            "principal_class": "current_user",
            "agent_binding_digest": _DIGEST_3,
            "computer_binding_digest": _DIGEST_4,
            "physical_resource_lock_id": _DIGEST_2,
            "policy_digest": _DIGEST_5,
            "limits_digest": _DIGEST_6,
            "predicate_count": 1,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "concurrency": 1,
            "plan_commitment": _PLAN_COMMITMENT,
            "fingerprint": "a" * 16,
            "request_schema_id": "agent.run.request.v1",
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "issued_at": _ISSUED,
            "expires_at": _EXPIRES,
            "state_changed_at": _ISSUED,
            "approved_at": None,
            "consumed_at": None,
            "job_id": None,
            "run_id": None,
            "delegation_id": None,
            "invalidation_code": None,
        }
    )


def _v2_challenge(
    *,
    display: construction.AgentRunSequentialResponseConstructionDisplay | None = None,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact_display = _zero_stage_display() if display is None else display
    payload = dict(_v1_challenge().payload)
    payload.update(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
            "schema_version": 2,
            "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
            "response_construction": exact_display.payload,
            "response_construction_display_digest": (
                construction.agent_run_sequential_response_construction_display_digest(
                    exact_display
                )
            ),
        }
    )
    return SequentialRunResponseConstructionSupervisedChallenge(payload)


def _zero_stage_display() -> construction.AgentRunSequentialResponseConstructionDisplay:
    return construction.AgentRunSequentialResponseConstructionDisplay(
        display_payload(selection=selection_payload([]), stages=[])
    )


class _Database:
    def __enter__(self) -> sqlite3.Connection:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._path = Path(self._tmpdir.name) / "branespace.sqlite3"
        self._connection = connect_database(self._path)
        run_migrations(self._connection, load_migrations())
        return self._connection

    def __exit__(self, *_: object) -> None:
        self._connection.close()
        self._tmpdir.cleanup()


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


if __name__ == "__main__":
    unittest.main()
