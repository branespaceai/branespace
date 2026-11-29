from __future__ import annotations

import pickle
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Lock, Thread
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalDenied,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalOwnerIdentity,
    SequentialComputerOperationApprovalUnavailable,
    SequentialComputerOperationDelegationExpired,
    render_sequential_computer_operation_approval,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialComputerOperationApprovalStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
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
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_for_t1,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
)

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_PRIVATE_EXECUTABLE = "/private/t0-live-executable"
_PRIVATE_ARGUMENT = "operation-private-argument-sentinel"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _Clock:
    def __init__(self, *values: str) -> None:
        self._values = list(values)

    def __call__(self) -> str:
        if not self._values:
            raise RuntimeError("test clock was exhausted")
        return self._values.pop(0)


class _BoundaryClock:
    def __init__(self, value: str) -> None:
        self._value = value
        self._calls = 0
        self._lock = Lock()

    @property
    def calls(self) -> int:
        with self._lock:
            return self._calls

    def advance(self, value: str) -> None:
        with self._lock:
            self._value = value

    def __call__(self) -> str:
        with self._lock:
            self._calls += 1
            return self._value


@contextmanager
def _write_lock_boundary(
    *,
    storage: RunStorage,
    database: Path,
    operation: str,
    clock: _BoundaryClock,
    boundary_time: str,
):
    original_write = RunStorage.write
    boundary_count = 0
    errors: list[BaseException] = []

    @contextmanager
    def boundary_transaction(owner, selected_operation):
        nonlocal boundary_count
        holder: Thread | None = None
        if owner is storage and selected_operation == operation:
            boundary_count += 1
            held = ThreadEvent()
            attempted = ThreadEvent()

            def hold_write_slot() -> None:
                connection = connect_existing_database(database)
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    held.set()
                    if not attempted.wait(10.0):
                        raise AssertionError("write-lock boundary attempt timed out")
                    clock.advance(boundary_time)
                    connection.execute("COMMIT")
                except BaseException as exc:
                    errors.append(exc)
                    held.set()
                finally:
                    connection.close()

            holder = Thread(target=hold_write_slot)
            holder.start()
            if not held.wait(10.0):
                raise AssertionError("write-lock boundary acquisition timed out")
            if errors:
                raise errors[0]
            attempted.set()
        try:
            with original_write(owner, selected_operation) as phase:
                yield phase
        finally:
            if holder is not None:
                holder.join(10.0)
                if holder.is_alive():
                    raise AssertionError("write-lock boundary holder did not finish")
                if errors:
                    raise errors[0]

    with patch.object(RunStorage, "write", boundary_transaction):
        yield
    if boundary_count != 1:
        raise AssertionError("approval writer boundary was not reached exactly once")


class _ProcessGate:
    def __init__(self, *, quarantined: bool = False) -> None:
        self.quarantined = quarantined
        self.inspections = 0

    def is_physical_resource_quarantined(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> bool:
        if physical_resource_lock_id != _DIGEST_1:
            raise ValueError("unexpected lock")
        self.inspections += 1
        return self.quarantined


class _Presenter:
    def __init__(self, decision: bool, *, on_present=None) -> None:
        self._decision = decision
        self._on_present = on_present
        self.packet: SequentialComputerOperationApprovalPacket | None = None

    def present(self, packet: SequentialComputerOperationApprovalPacket) -> bool:
        self.packet = packet
        if self._on_present is not None:
            self._on_present(packet)
        return self._decision


class _UnavailablePresenter:
    def present(self, packet: SequentialComputerOperationApprovalPacket) -> bool:
        del packet
        raise SequentialComputerOperationApprovalUnavailable("terminal unavailable")


class _Preparation:
    def __init__(self, operation_id: str) -> None:
        self._operation_id = operation_id
        self._limits = ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120_000,
            stdout_bytes=786_432,
            stderr_bytes=786_432,
            argument_count=128,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=None,
            command_line_unit="none",
            concurrency=1,
        )

    @property
    def binding(self):
        return {"resource_reference": _id(5)}

    @property
    def provider_limits(self) -> ComputerExecutionLimits:
        return self._limits

    @property
    def physical_resource_lock_id(self) -> str:
        return _DIGEST_1

    @property
    def operation_id(self) -> str:
        return self._operation_id

    def create_cli_operation_approval(
        self,
        *,
        delegation: SequentialRunDelegation,
        approval_id: str,
        worker_generation_id: str,
        callback_ordinal: int,
        predicate_ordinal: int,
        presenter_nonce: str,
        issued_at: str,
        request: ComputerExecutionRequest,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]:
        commitment = sequential_run_computer_operation_request_commitment(
            challenge_token=_TOKEN,
            operation_id=self._operation_id,
            delegation_id=delegation.delegation_id,
            allowance_ordinal=delegation.next_allowance_ordinal,
            request=request,
        )
        plan = build_sequential_computer_operation_approval_plan(
            delegation=delegation,
            approval_id=approval_id,
            worker_generation_id=worker_generation_id,
            callback_ordinal=callback_ordinal,
            predicate_ordinal=predicate_ordinal,
            operation_id=self._operation_id,
            operation_request_commitment=commitment,
            resource_reference=_id(5),
            presenter_session_id=None,
            presenter_nonce=presenter_nonce,
            issued_at=issued_at,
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

    def validate_cli_operation_approval_for_t1(
        self,
        *,
        approval: SequentialComputerOperationApproval,
        packet: SequentialComputerOperationApprovalPacket,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        observed_at: str,
    ) -> None:
        if (
            packet.plan.payload["operation_id"] != self._operation_id
            or packet.plan.payload["request"] != request.payload
            or packet.plan.payload["resource_reference"] != _id(5)
        ):
            raise ValueError("approval changed")
        validate_sequential_computer_operation_approval_for_t1(
            approval,
            packet=packet,
            delegation=delegation,
            challenge_token=_TOKEN,
            observed_at=observed_at,
        )


class SequentialComputerOperationApprovalCeremonyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_selected_core(self.app_home)
        self._open_database()
        self.delegation = _delegation()
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": self.delegation.scope.invocation_id,
            "delegation_id": self.delegation.delegation_id,
            "delegation_scope_digest": self.delegation.delegation_scope_digest,
            "plan_commitment": _PLAN_COMMITMENT,
        }
        with self.transactions.transaction() as scope:
            self.connection.execute(
                """
                INSERT INTO jobs (id, job_type, state, payload_json)
                VALUES (?, 'agent.run.v1', 'running', ?)
                """,
                (
                    self.delegation.scope.job_id,
                    encode_canonical_json(job_payload),
                ),
            )
            self.connection.execute(
                "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                (self.delegation.scope.run_id, self.delegation.scope.job_id),
            )
            self.delegations.create(scope=scope, delegation=self.delegation)
        selected = self.enterContext(select_core_storage(self.app_home))
        provider = selected.conversation_storage()
        with closing(provider.preparation_reader()) as reader:
            history = reader.observe_current().history
        self.run_storage = self.enterContext(closing(RunStorage(provider, history)))

    def tearDown(self) -> None:
        self.connection.close()
        self._tmpdir.cleanup()

    def test_t0_parks_content_free_then_t1_consumes_with_same_reservation(self) -> None:
        def assert_parked(packet: SequentialComputerOperationApprovalPacket) -> None:
            approval = self._read_approval(packet.plan.payload["approval_id"])
            self.assertIsNotNone(approval)
            assert approval is not None
            self.assertIs(
                approval.state,
                SequentialComputerOperationApprovalState.PREPARED,
            )
            self.assertEqual(
                self._read_delegation(),
                self.delegation,
            )
            self.assertEqual(self._count("moves"), 0)
            self.assertEqual(
                self._count("agent_run_sequential_computer_operations"),
                0,
            )
            self.assertEqual(
                self._count("computer_execution_physical_resource_reservations"),
                0,
            )

        presenter = _Presenter(True, on_present=assert_parked)
        preparation = _Preparation(_id(101))
        custody = self._ceremony(
            presenter=presenter,
            clock=_Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
        ).approve_operation(
            delegation=self.delegation,
            preparation=preparation,
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )

        approved = self._read_approval(custody.approval_id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertIs(approved.state, SequentialComputerOperationApprovalState.APPROVED)
        self.assertEqual(custody.operation_id, _id(101))
        self.assertEqual(custody.callback_ordinal, 1)
        self.assertEqual(custody.prospective_allowance_ordinal, 1)
        self.assertNotIn(_PRIVATE_EXECUTABLE, repr(custody))
        with self.assertRaises(TypeError):
            pickle.dumps(custody)

        reserved = reserve_sequential_run_delegation_operation(
            self.delegation,
            expected_revision=self.delegation.revision,
            operation_id=custody.operation_id,
            transitioned_at="2026-07-26T12:03:00Z",
        )
        with self.run_storage.write("fixture.approval.consume") as phase:
            scope = phase.scope
            consumed = custody.consume_in_current_transaction(
                scope=scope,
                storage_phase=phase,
                preparation=_Preparation(custody.operation_id),
                delegation=self.delegation,
                request=_request(),
                transitioned_at="2026-07-26T12:03:00Z",
            )
            persisted_delegation = phase.session.sequential_delegations.compare_and_set(
                scope=scope,
                expected_revision=self.delegation.revision,
                expected_state=self.delegation.state,
                replacement=reserved,
            )
        with self.run_storage.read("fixture.approval.readback") as phase:
            custody.require_consumed_readback(storage_phase=phase)
        self.assertIs(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(persisted_delegation, reserved)
        with (
            self.run_storage.write("fixture.approval.reuse") as phase,
            self.assertRaises(SequentialComputerOperationApprovalUnavailable),
        ):
            custody.consume_in_current_transaction(
                scope=phase.scope,
                storage_phase=phase,
                preparation=_Preparation(custody.operation_id),
                delegation=self.delegation,
                request=_request(),
                transitioned_at="2026-07-26T12:03:01Z",
            )

        assert presenter.packet is not None
        display, phrase = render_sequential_computer_operation_approval(presenter.packet)
        self.assertEqual(phrase, b"execute " + presenter.packet.fingerprint.encode("ascii"))
        self.assertIn(b'executable = "' + _PRIVATE_EXECUTABLE.encode("ascii") + b'"\n', display)
        self.assertIn(b'argument[1] = "' + _PRIVATE_ARGUMENT.encode("ascii") + b'"\n', display)
        self.assertTrue(all(byte == 0x0A or 0x20 <= byte <= 0x7E for byte in display))

    def test_exact_denial_and_expiry_create_no_t1_facts(self) -> None:
        with self.assertRaises(SequentialComputerOperationApprovalDenied):
            self._ceremony(
                presenter=_Presenter(False),
                clock=_Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
                approval_id=_id(201),
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        denied = self._read_approval(_id(201))
        self.assertIsNotNone(denied)
        assert denied is not None
        self.assertIs(denied.state, SequentialComputerOperationApprovalState.INVALIDATED)
        self.assertEqual(denied.payload["invalidation_code"], "presenter_denied")
        self._assert_no_t1_facts()

        with self.assertRaises(SequentialComputerOperationApprovalExpired):
            self._ceremony(
                presenter=_Presenter(True),
                clock=_Clock("2026-07-26T12:03:00Z", "2026-07-26T12:08:00Z"),
                approval_id=_id(202),
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(102)),
                request=_request(),
                callback_ordinal=2,
                predicate_ordinal=1,
            )
        expired = self._read_approval(_id(202))
        self.assertIsNotNone(expired)
        assert expired is not None
        self.assertIs(expired.state, SequentialComputerOperationApprovalState.EXPIRED)
        self._assert_no_t1_facts()

    def test_explicit_absent_presenter_fails_before_t0(self) -> None:
        with self.assertRaises(SequentialComputerOperationApprovalUnavailable):
            self._ceremony(
                presenter=None,
                clock=_Clock("2026-07-26T12:01:00Z"),
                allow_absent_presenter=True,
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self.assertEqual(self._count("agent_run_sequential_computer_operation_approvals"), 0)
        self._assert_no_t1_facts()

    def test_approved_custody_expiry_before_t1_terminalizes_without_facts(self) -> None:
        custody = self._ceremony(
            presenter=_Presenter(True),
            clock=_Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
        ).approve_operation(
            delegation=self.delegation,
            preparation=_Preparation(_id(101)),
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )
        with self.assertRaises(SequentialComputerOperationApprovalExpired):
            custody.invalidate_before_t1(
                invalidation_code=(
                    SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED
                ),
                transitioned_at="2026-07-26T12:06:00Z",
            )
        expired = self._read_approval(custody.approval_id)
        self.assertIsNotNone(expired)
        assert expired is not None
        self.assertIs(expired.state, SequentialComputerOperationApprovalState.EXPIRED)
        self.assertIsNone(expired.invalidation_code)
        self._assert_no_t1_facts()

    def test_cancellation_wins_while_callback_is_parked(self) -> None:
        def cancel(_: SequentialComputerOperationApprovalPacket) -> None:
            with self.run_storage.write("fixture.approval.cancel") as phase:
                scope = phase.scope
                approvals = phase.session.sequential_computer_approvals
                invalidated = approvals.invalidate_for_cancellation_in_current_transaction(
                    scope=scope,
                    run_id=self.delegation.scope.run_id,
                    transitioned_at="2026-07-26T12:01:30Z",
                )
                self.assertIsNotNone(invalidated)
                revoked = revoke_sequential_run_delegation(
                    self.delegation,
                    transitioned_at="2026-07-26T12:01:30Z",
                )
                phase.session.sequential_delegations.compare_and_set(
                    scope=scope,
                    expected_revision=self.delegation.revision,
                    expected_state=self.delegation.state,
                    replacement=revoked,
                )

        with self.assertRaises(SequentialComputerOperationApprovalCancelled):
            self._ceremony(
                presenter=_Presenter(True, on_present=cancel),
                clock=_Clock("2026-07-26T12:01:00Z", "2026-07-26T12:02:00Z"),
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        approval = self._read_approval(_id(200))
        self.assertIsNotNone(approval)
        assert approval is not None
        self.assertEqual(approval.payload["invalidation_code"], "run_cancelled")
        self.assertIs(
            self._read_delegation().state,
            SequentialRunDelegationState.REVOKED,
        )
        self._assert_no_t1_facts()

    def test_cancelled_packet_without_matching_revocation_remains_uncertain(self) -> None:
        def incomplete_cancellation(packet: SequentialComputerOperationApprovalPacket) -> None:
            with self.run_storage.write("fixture.approval.incomplete_cancel") as phase:
                record = phase.session.sequential_computer_approvals.invalidate_for_cancellation_in_current_transaction(
                    scope=phase.scope,
                    run_id=self.delegation.scope.run_id,
                    transitioned_at="2026-07-26T12:01:30Z",
                )
                self.assertEqual(record.approval_id, packet.plan.payload["approval_id"])
            raise SequentialComputerOperationApprovalCancelled("presenter interrupted")

        with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
            self._ceremony(
                presenter=_Presenter(False, on_present=incomplete_cancellation),
                clock=_Clock("2026-07-26T12:01:00Z", "2026-07-26T12:01:30Z"),
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._assert_no_t1_facts()

    def test_presenter_loss_and_restart_never_reconstruct_packet_or_execute(self) -> None:
        with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
            self._ceremony(
                presenter=_UnavailablePresenter(),
                clock=_Clock("2026-07-26T12:01:00Z"),
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        prepared = self._read_approval(_id(200))
        self.assertIsNotNone(prepared)
        assert prepared is not None
        self.assertIs(prepared.state, SequentialComputerOperationApprovalState.PREPARED)
        self.assertNotIn("request", prepared.payload)

        self.connection.close()
        self._open_database()
        restarted = self._read_approval(_id(200))
        self.assertEqual(restarted, prepared)
        self.assertNotIn(_PRIVATE_EXECUTABLE, repr(restarted.payload))
        self.assertNotIn(_PRIVATE_ARGUMENT, repr(restarted.payload))
        database_bytes = database_path(self.app_home).read_bytes()
        self.assertNotIn(_PRIVATE_EXECUTABLE.encode("ascii"), database_bytes)
        self.assertNotIn(_PRIVATE_ARGUMENT.encode("ascii"), database_bytes)
        self.assertNotIn(_TOKEN.encode("ascii"), database_bytes)
        self._assert_no_t1_facts()

    def test_process_quarantine_rejects_before_t0(self) -> None:
        gate = _ProcessGate(quarantined=True)
        with self.assertRaises(SequentialComputerOperationApprovalUnavailable):
            self._ceremony(
                presenter=_Presenter(True),
                clock=_Clock("2026-07-26T12:01:00Z"),
                gate=gate,
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self.assertEqual(gate.inspections, 1)
        self.assertIsNone(self._read_approval(_id(200)))
        self._assert_no_t1_facts()

    def test_durable_shared_reservation_overrides_stale_process_gate_at_t0(
        self,
    ) -> None:
        competitor = connect_existing_database(database_path(self.app_home))
        try:
            competitor.execute(
                """
                INSERT INTO computer_execution_physical_resource_reservations (
                    physical_resource_lock_id,
                    operation_schema_id,
                    operation_id,
                    reserved_at
                ) VALUES (?, 'computer.execute.operation_record.v1', ?, ?)
                """,
                (_DIGEST_1, _id(301), "2026-07-26T12:00:30Z"),
            )
            gate = _ProcessGate(quarantined=False)
            with self.assertRaises(SequentialComputerOperationApprovalUnavailable):
                self._ceremony(
                    presenter=_Presenter(True),
                    clock=_Clock("2026-07-26T12:01:00Z"),
                    gate=gate,
                ).approve_operation(
                    delegation=self.delegation,
                    preparation=_Preparation(_id(101)),
                    request=_request(),
                    callback_ordinal=1,
                    predicate_ordinal=1,
                )
        finally:
            competitor.close()

        self.assertEqual(gate.inspections, 2)
        self.assertIsNone(self._read_approval(_id(200)))
        self.assertEqual(self._count("moves"), 0)
        self.assertEqual(self._count("agent_run_sequential_computer_operations"), 0)
        self.assertEqual(
            self._count("computer_execution_physical_resource_reservations"),
            1,
        )
        self.assertEqual(
            self._read_delegation(),
            self.delegation,
        )

    def test_cross_connection_t0_write_race_is_outcome_unknown_without_a_prefix(
        self,
    ) -> None:
        competitor = connect_existing_database(database_path(self.app_home))
        with self.run_storage.provider.session() as fixture_session:
            fixture_session._connection.execute("PRAGMA busy_timeout = 1")
        competitor.execute("BEGIN IMMEDIATE")
        try:
            competitor.execute(
                """
                INSERT INTO computer_execution_physical_resource_reservations (
                    physical_resource_lock_id,
                    operation_schema_id,
                    operation_id,
                    reserved_at
                ) VALUES (?, 'computer.execute.operation_record.v1', ?, ?)
                """,
                (_DIGEST_1, _id(302), "2026-07-26T12:00:30Z"),
            )
            with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
                self._ceremony(
                    presenter=_Presenter(True),
                    clock=_Clock("2026-07-26T12:01:00Z"),
                ).approve_operation(
                    delegation=self.delegation,
                    preparation=_Preparation(_id(101)),
                    request=_request(),
                    callback_ordinal=1,
                    predicate_ordinal=1,
                )
        finally:
            competitor.execute("ROLLBACK")
            competitor.close()

        self.assertIsNone(self._read_approval(_id(200)))
        self._assert_no_t1_facts()

    def test_t0_uses_host_time_after_waiting_for_the_write_slot(self) -> None:
        clock = _BoundaryClock("2026-07-26T12:10:01Z")
        presenter = _Presenter(True)
        with (
            _write_lock_boundary(
                storage=self.run_storage,
                database=database_path(self.app_home),
                operation="computer_approval_prepare",
                clock=clock,
                boundary_time="2026-07-26T12:10:02Z",
            ),
            self.assertRaises(SequentialComputerOperationDelegationExpired),
        ):
            self._ceremony(presenter=presenter, clock=clock).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )

        self.assertEqual(clock.calls, 1)
        self.assertIsNone(presenter.packet)
        self.assertIsNone(self._read_approval(_id(200)))
        current = self._read_delegation()
        self.assertIsNotNone(current)
        assert current is not None
        self.assertIs(current.state, SequentialRunDelegationState.EXPIRED)
        self.assertEqual(current.state_changed_at, "2026-07-26T12:10:02Z")
        self._assert_no_t1_facts()

    def test_decision_uses_host_time_after_waiting_for_the_write_slot(self) -> None:
        clock = _BoundaryClock("2026-07-26T12:01:00Z")
        with (
            _write_lock_boundary(
                storage=self.run_storage,
                database=database_path(self.app_home),
                operation="computer_approval_decide",
                clock=clock,
                boundary_time="2026-07-26T12:06:00Z",
            ),
            self.assertRaises(SequentialComputerOperationApprovalExpired),
        ):
            self._ceremony(
                presenter=_Presenter(True),
                clock=clock,
            ).approve_operation(
                delegation=self.delegation,
                preparation=_Preparation(_id(101)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )

        self.assertEqual(clock.calls, 2)
        expired = self._read_approval(_id(200))
        self.assertIsNotNone(expired)
        assert expired is not None
        self.assertIs(expired.state, SequentialComputerOperationApprovalState.EXPIRED)
        self.assertIsNone(expired.payload["approved_at"])
        self.assertEqual(expired.payload["state_changed_at"], "2026-07-26T12:06:00Z")
        self._assert_no_t1_facts()

    def _ceremony(
        self,
        *,
        presenter,
        clock: _Clock,
        approval_id: str = _id(200),
        gate: _ProcessGate | None = None,
        allow_absent_presenter: bool = False,
    ) -> SequentialComputerOperationApprovalCeremony:
        nonce_octet = int(approval_id[-3:]) % 256
        return SequentialComputerOperationApprovalCeremony(
            identity=SequentialComputerOperationApprovalOwnerIdentity(
                invocation_id=self.delegation.scope.invocation_id,
                job_id=self.delegation.scope.job_id,
                run_id=self.delegation.scope.run_id,
                delegation_id=self.delegation.delegation_id,
                worker_generation_id=_id(13),
            ),
            storage=self.run_storage,
            process_gates=_ProcessGate() if gate is None else gate,
            presenter=presenter,
            allow_absent_presenter=allow_absent_presenter,
            timestamp_now=clock,
            new_uuid=lambda: approval_id,
            nonce_entropy=lambda count: bytes((nonce_octet,)) * count,
        )

    def _assert_no_t1_facts(self) -> None:
        self.assertEqual(self._count("moves"), 0)
        self.assertEqual(self._count("agent_run_sequential_computer_operations"), 0)
        self.assertEqual(
            self._count("computer_execution_physical_resource_reservations"),
            0,
        )
        current = self._read_delegation()
        assert current is not None
        self.assertEqual(current.allowance_reserved, 0)
        self.assertIsNone(current.active_operation_id)

    def _read_approval(self, approval_id):
        with self.run_storage.read("fixture.inspect.approval") as phase:
            return phase.session.sequential_computer_approvals.get_by_id(approval_id)

    def _read_delegation(self):
        with self.run_storage.read("fixture.inspect.delegation") as phase:
            return phase.session.sequential_delegations.get(self.delegation.delegation_id)

    def _count(self, table: str) -> int:
        return self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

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


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": _PRIVATE_EXECUTABLE,
            "arguments": ["%s", _PRIVATE_ARGUMENT],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _delegation() -> SequentialRunDelegation:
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
                "physical_resource_lock_id": _DIGEST_1,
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


if __name__ == "__main__":
    unittest.main()
