from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialComputerOperationApprovalStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    new_active_sequential_run_delegation,
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
    approve_sequential_computer_operation_approval,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    deny_sequential_computer_operation_approval,
    new_prepared_sequential_computer_operation_approval,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
    SequentialComputerOperationApprovalPersistenceError,
)
from tests.support.computer.persistence.sqlite import (
    ONE_MINUTE_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
    _uuid,
)

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_APPROVAL_COLUMNS = {
    "schema_id",
    "schema_version",
    "approval_id",
    "invocation_id",
    "job_id",
    "run_id",
    "delegation_id",
    "worker_generation_id",
    "callback_ordinal",
    "predicate_ordinal",
    "expected_delegation_revision",
    "operation_id",
    "prospective_allowance_ordinal",
    "operation_request_commitment",
    "approval_plan_commitment",
    "fingerprint",
    "presenter_session_id",
    "presenter_nonce",
    "presenter_id",
    "approval_method",
    "state",
    "issued_at",
    "expires_at",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "invalidation_code",
    "remote_channel_json",
    "presenter_decision_proof_digest",
}


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class SequentialComputerOperationApprovalSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)
        self._open_database()
        self.active = _delegation()
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": self.active.scope.invocation_id,
            "delegation_id": self.active.delegation_id,
            "delegation_scope_digest": self.active.delegation_scope_digest,
            "plan_commitment": _PLAN_COMMITMENT,
        }
        with self.transactions.transaction() as scope:
            self.connection.execute(
                """
                INSERT INTO jobs (id, job_type, state, payload_json)
                VALUES (?, 'agent.run.v1', 'running', ?)
                """,
                (
                    self.active.scope.job_id,
                    encode_canonical_json(job_payload),
                ),
            )
            self.connection.execute(
                "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                (self.active.scope.run_id, self.active.scope.job_id),
            )
            self.delegations.create(scope=scope, delegation=self.active)

    def tearDown(self) -> None:
        self.connection.close()
        self._tmpdir.cleanup()

    def test_prepared_round_trip_restart_schema_and_private_bytes(self) -> None:
        _, prepared = _prepared(
            self.active,
            ordinal=1,
            executable="/private/t0-secret-executable",
            argument="t0-private-argument-sentinel",
        )
        with self.transactions.transaction() as scope:
            persisted = self.approvals.create_prepared(
                scope=scope,
                approval=prepared,
            )
        self.assertEqual(persisted, prepared)
        self.assertEqual(
            self.approvals.get_nonterminal_for_run(self.active.scope.run_id),
            prepared,
        )

        columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(agent_run_sequential_computer_operation_approvals)"
            ).fetchall()
        }
        self.assertEqual(columns, _APPROVAL_COLUMNS)
        self._reopen_database()
        self.assertEqual(self.approvals.get_by_id(prepared.approval_id), prepared)

        database_bytes = database_path(self.app_home).read_bytes()
        for forbidden in (
            b"t0-secret-executable",
            b"t0-private-argument-sentinel",
            _TOKEN.encode("ascii"),
        ):
            self.assertNotIn(forbidden, database_bytes)

    def test_presenter_decisions_are_exact_cas_and_nonterminal_is_unique(self) -> None:
        packet, prepared = _prepared(self.active, ordinal=1)
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)

        _, competing = _prepared(self.active, ordinal=2)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(SequentialComputerOperationApprovalActiveError),
        ):
            self.approvals.create_prepared(scope=scope, approval=competing)

        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.transactions.transaction() as scope:
            self.assertEqual(
                self.approvals.compare_and_set(
                    scope=scope,
                    expected=prepared,
                    replacement=approved,
                ),
                approved,
            )
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(SequentialComputerOperationApprovalCompareAndSetError),
        ):
            self.approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )

        with self.transactions.transaction() as scope:
            invalidated = self.approvals.invalidate_for_cancellation_in_current_transaction(
                scope=scope,
                run_id=self.active.scope.run_id,
                transitioned_at="2026-07-26T12:03:00Z",
            )
        self.assertIsNotNone(invalidated)
        assert invalidated is not None
        self.assertEqual(
            invalidated.invalidation_code,
            SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED,
        )

        packet_2, prepared_2 = _prepared(self.active, ordinal=2)
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared_2)
        denied = deny_sequential_computer_operation_approval(
            prepared_2,
            approval_id=prepared_2.approval_id,
            approval_plan_commitment=packet_2.approval_plan_commitment,
            presenter_nonce=packet_2.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:03:30Z",
        )
        with self.transactions.transaction() as scope:
            persisted_denial = self.approvals.compare_and_set(
                scope=scope,
                expected=prepared_2,
                replacement=denied,
            )
        self.assertEqual(
            persisted_denial.invalidation_code,
            SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED,
        )

    def test_access_expiry_and_cancellation_invalidation_are_durable(self) -> None:
        _, prepared = _prepared(self.active, ordinal=1)
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
        self._reopen_database()
        with self.transactions.transaction() as scope:
            expired = self.approvals.access_by_id(
                scope=scope,
                approval_id=prepared.approval_id,
                observed_at=prepared.payload["expires_at"],
            )
        self.assertIsNotNone(expired)
        assert expired is not None
        self.assertIs(expired.state, SequentialComputerOperationApprovalState.EXPIRED)
        self.assertIsNone(self.approvals.get_nonterminal_for_run(self.active.scope.run_id))

        _, next_prepared = _prepared(self.active, ordinal=2)
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=next_prepared)
            cancelled = self.approvals.invalidate_for_cancellation_in_current_transaction(
                scope=scope,
                run_id=self.active.scope.run_id,
                transitioned_at="2026-07-26T12:03:00Z",
            )
        self.assertIsNotNone(cancelled)
        assert cancelled is not None
        self.assertEqual(
            cancelled.invalidation_code,
            SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED,
        )

    def test_t1_consumption_and_delegation_reservation_share_one_transaction(self) -> None:
        packet, prepared = _prepared(self.active, ordinal=1)
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
            self.approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
        reserved = reserve_sequential_run_delegation_operation(
            self.active,
            expected_revision=1,
            operation_id=prepared.payload["operation_id"],
            transitioned_at="2026-07-26T12:03:00Z",
        )

        with (
            self.assertRaisesRegex(RuntimeError, "prove rollback"),
            self.transactions.transaction() as scope,
        ):
            self.approvals.consume_in_current_transaction(
                scope=scope,
                expected=approved,
                transitioned_at="2026-07-26T12:03:00Z",
            )
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=1,
                expected_state=SequentialRunDelegationState.ACTIVE,
                replacement=reserved,
            )
            raise RuntimeError("prove rollback")

        self.assertEqual(self.approvals.get_by_id(approved.approval_id), approved)
        self.assertEqual(self.delegations.get(self.active.delegation_id), self.active)

        with self.transactions.transaction() as scope:
            consumed = self.approvals.consume_in_current_transaction(
                scope=scope,
                expected=approved,
                transitioned_at="2026-07-26T12:03:00Z",
            )
            persisted_delegation = self.delegations.compare_and_set(
                scope=scope,
                expected_revision=1,
                expected_state=SequentialRunDelegationState.ACTIVE,
                replacement=reserved,
            )
        self.assertIs(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(persisted_delegation, reserved)
        self.assertIsNone(self.approvals.get_nonterminal_for_run(self.active.scope.run_id))

    def test_t0_rejects_a_prepared_record_after_delegation_revision_changes(self) -> None:
        _, prepared = _prepared(self.active, ordinal=1)
        reserved = reserve_sequential_run_delegation_operation(
            self.active,
            expected_revision=1,
            operation_id=_id(150),
            transitioned_at="2026-07-26T12:01:00Z",
        )
        with self.transactions.transaction() as scope:
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=1,
                expected_state=SequentialRunDelegationState.ACTIVE,
                replacement=reserved,
            )
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
        ):
            self.approvals.create_prepared(scope=scope, approval=prepared)
        self.assertIsNone(self.approvals.get_by_id(prepared.approval_id))

    def test_t0_rejects_cross_connection_shared_reservations_without_a_prefix(
        self,
    ) -> None:
        competitor = connect_existing_database(database_path(self.app_home))
        try:
            for ordinal, schema_id in enumerate(
                (
                    "computer.execute.operation_record.v1",
                    "computer.execute.operation_record.run_delegated.v1",
                ),
                start=1,
            ):
                with self.subTest(schema_id=schema_id):
                    competitor.execute(
                        """
                        INSERT INTO computer_execution_physical_resource_reservations (
                            physical_resource_lock_id,
                            operation_schema_id,
                            operation_id,
                            reserved_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            self.active.scope.payload["physical_resource_lock_id"],
                            schema_id,
                            _id(300 + ordinal),
                            "2026-07-26T12:00:30Z",
                        ),
                    )
                    _, prepared = _prepared(self.active, ordinal=ordinal)
                    columns = tuple(prepared.payload)
                    with (
                        self.assertRaises(sqlite3.IntegrityError),
                        self.transactions.transaction(),
                    ):
                        self.connection.execute(
                            """
                            INSERT INTO agent_run_sequential_computer_operation_approvals
                                ({columns})
                            VALUES ({placeholders})
                            """.format(
                                columns=", ".join(columns),
                                placeholders=", ".join("?" for _ in columns),
                            ),
                            tuple(prepared.payload[column] for column in columns),
                        )
                    with (
                        self.transactions.transaction() as scope,
                        self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
                    ):
                        self.approvals.create_prepared(
                            scope=scope,
                            approval=prepared,
                        )
                    self.assertIsNone(self.approvals.get_by_id(prepared.approval_id))
                    self.assertEqual(
                        self.delegations.get(self.active.delegation_id),
                        self.active,
                    )
                    competitor.execute(
                        """
                        DELETE FROM computer_execution_physical_resource_reservations
                        WHERE physical_resource_lock_id = ?
                        """,
                        (self.active.scope.payload["physical_resource_lock_id"],),
                    )
        finally:
            competitor.close()

    def test_t1_rejects_an_approved_record_after_delegation_revision_changes(self) -> None:
        packet, prepared = _prepared(self.active, ordinal=1)
        approved = approve_sequential_computer_operation_approval(
            prepared,
            approval_id=prepared.approval_id,
            approval_plan_commitment=packet.approval_plan_commitment,
            presenter_nonce=packet.plan.payload["presenter_nonce"],
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
            self.approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
            reserved = reserve_sequential_run_delegation_operation(
                self.active,
                expected_revision=1,
                operation_id=_id(151),
                transitioned_at="2026-07-26T12:02:30Z",
            )
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=1,
                expected_state=SequentialRunDelegationState.ACTIVE,
                replacement=reserved,
            )
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
        ):
            self.approvals.consume_in_current_transaction(
                scope=scope,
                expected=approved,
                transitioned_at="2026-07-26T12:03:00Z",
            )
        self.assertEqual(self.approvals.get_by_id(approved.approval_id), approved)

    def test_sql_trigger_rejects_presenter_denial_at_or_after_expiry(self) -> None:
        _, prepared = _prepared(self.active, ordinal=1)
        with self.transactions.transaction() as scope:
            self.approvals.create_prepared(scope=scope, approval=prepared)
        with (
            self.assertRaises(sqlite3.IntegrityError),
            self.transactions.transaction(),
        ):
            self.connection.execute(
                """
                UPDATE agent_run_sequential_computer_operation_approvals
                SET state = 'invalidated',
                    state_changed_at = expires_at,
                    invalidation_code = 'presenter_denied'
                WHERE approval_id = ?
                """,
                (prepared.approval_id,),
            )
        self.assertEqual(self.approvals.get_by_id(prepared.approval_id), prepared)

    def _open_database(self) -> None:
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.delegations = SQLiteSequentialRunDelegationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.approvals = SQLiteSequentialComputerOperationApprovalStore(
            self.connection,
            transactions=self.transactions,
        )

    def _reopen_database(self) -> None:
        self.connection.close()
        self._open_database()


class SequentialComputerOperationApprovalCanonicalQuarantineTests(
    _ComputerExecutionSQLiteFixtureMixin,
    unittest.TestCase,
):
    def test_t0_rejects_a_direct_canonical_intent_after_lock_projection_loss(
        self,
    ) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    950,
                    physical_resource_lock_id="t0-lost-direct-projections",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            direct,
            authority_id=_uuid(950_001),
            operation_id=_uuid(950_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute(
            "DELETE FROM computer_execution_operations WHERE operation_id = ?",
            (operation.operation_id,),
        )
        self.connection.execute(
            """
            DELETE FROM computer_execution_physical_resource_reservations
            WHERE physical_resource_lock_id = ?
            """,
            (direct.physical_resource_lock_id,),
        )
        self.connection.execute("PRAGMA foreign_keys = ON")

        active = _delegation(physical_resource_lock_id=direct.physical_resource_lock_id)
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": active.scope.invocation_id,
            "delegation_id": active.delegation_id,
            "delegation_scope_digest": active.delegation_scope_digest,
            "plan_commitment": _PLAN_COMMITMENT,
        }
        delegations = SQLiteSequentialRunDelegationStore(
            self.connection,
            transactions=self.transactions,
        )
        approvals = SQLiteSequentialComputerOperationApprovalStore(
            self.connection,
            transactions=self.transactions,
        )
        with self.transactions.transaction() as scope:
            self.connection.execute(
                """
                INSERT INTO jobs (id, job_type, state, payload_json)
                VALUES (?, 'agent.run.v1', 'running', ?)
                """,
                (active.scope.job_id, encode_canonical_json(job_payload)),
            )
            self.connection.execute(
                "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                (active.scope.run_id, active.scope.job_id),
            )
            delegations.create(scope=scope, delegation=active)

        _, prepared = _prepared(active, ordinal=1)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(SequentialComputerOperationApprovalPersistenceError),
        ):
            approvals.create_prepared(scope=scope, approval=prepared)

        self.assertIsNone(approvals.get_by_id(prepared.approval_id))
        self.assertEqual(delegations.get(active.delegation_id), active)
        self.assertEqual(
            self.connection.execute(
                """
                SELECT COUNT(*)
                FROM computer_execution_physical_resource_reservations
                WHERE physical_resource_lock_id = ?
                """,
                (direct.physical_resource_lock_id,),
            ).fetchone()[0],
            0,
        )


def _delegation(*, physical_resource_lock_id: str = _DIGEST_1) -> SequentialRunDelegation:
    return new_active_sequential_run_delegation(
        SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": _id(11),
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": "local.cli",
                "authority_scope": "app_home:/tmp/brane",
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


def _prepared(
    delegation: SequentialRunDelegation,
    *,
    ordinal: int,
    executable: str = "/bin/printf",
    argument: str = "hello",
):
    request = ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": executable,
            "arguments": ["%s", argument],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    operation_id = _id(100 + ordinal)
    plan = build_sequential_computer_operation_approval_plan(
        delegation=delegation,
        approval_id=_id(200 + ordinal),
        worker_generation_id=_id(13),
        callback_ordinal=ordinal,
        predicate_ordinal=1,
        operation_id=operation_id,
        operation_request_commitment=(
            sequential_run_computer_operation_request_commitment(
                challenge_token=_TOKEN,
                operation_id=operation_id,
                delegation_id=delegation.delegation_id,
                allowance_ordinal=delegation.next_allowance_ordinal,
                request=request,
            )
        ),
        resource_reference=_id(5),
        presenter_session_id=None,
        presenter_nonce=(
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
            if ordinal == 1
            else "AgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgI"
        ),
        issued_at=("2026-07-26T12:01:00Z" if ordinal == 1 else "2026-07-26T12:02:30Z"),
        request=request,
    )
    packet = build_sequential_computer_operation_approval_packet(
        plan,
        challenge_token=_TOKEN,
    )
    return packet, new_prepared_sequential_computer_operation_approval(
        packet,
        challenge_token=_TOKEN,
        delegation=delegation,
    )


if __name__ == "__main__":
    unittest.main()
