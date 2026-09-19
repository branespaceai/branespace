from __future__ import annotations

import base64
import hmac
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Lock, RLock, Thread

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalDenied,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalOwnerIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    SequentialWebComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution import (
    resource_profile as computer_resource_profile,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    _SequentialRunWebPresenterContext,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionState,
    SequentialHttpOperationApprovalQueryState,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
)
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
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    clear_sequential_run_delegation_active_operation,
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
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_for_t1,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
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
_HANDOFF = base64.urlsafe_b64encode(bytes(range(32))).rstrip(b"=").decode("ascii")
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_ORIGIN = "http://127.0.0.1:8766"
_SCOPE = "app_home:/tmp/brane"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class _MutableUtc:
    def __init__(self, value: str) -> None:
        self._lock = Lock()
        self.set(value)

    def set(self, value: str) -> None:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        with getattr(self, "_lock", Lock()):
            self._value = parsed

    def __call__(self) -> datetime:
        with self._lock:
            return self._value


class _TimestampSequence:
    def __init__(self, *values: str) -> None:
        self._values = list(values)
        self._lock = Lock()

    def __call__(self) -> str:
        with self._lock:
            if len(self._values) > 1:
                return self._values.pop(0)
            return self._values[0]


class _ProcessGate:
    def is_physical_resource_quarantined(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> bool:
        if physical_resource_lock_id != _DIGEST_1:
            raise ValueError("unexpected physical lock")
        return False


class _WebPreparation:
    def __init__(
        self,
        *,
        operation_id: str,
        context: _SequentialRunWebPresenterContext,
    ) -> None:
        self._operation_id = operation_id
        self._context = context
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

    @property
    def operation_presenter_session_id(self) -> str:
        return self._context.session.presenter_session_id

    def create_operation_approval(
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
        session = self._context.session
        plan = build_sequential_computer_operation_approval_plan(
            delegation=delegation,
            approval_id=approval_id,
            worker_generation_id=worker_generation_id,
            callback_ordinal=callback_ordinal,
            predicate_ordinal=predicate_ordinal,
            operation_id=self._operation_id,
            operation_request_commitment=commitment,
            resource_reference=_id(5),
            presenter_session_id=session.presenter_session_id,
            presenter_nonce=presenter_nonce,
            issued_at=issued_at,
            request=request,
            presenter_session_expires_at=session.expires_at,
        )
        packet = build_sequential_computer_operation_approval_packet(
            plan,
            challenge_token=_TOKEN,
        )
        return packet, new_prepared_sequential_computer_operation_approval(
            packet,
            challenge_token=_TOKEN,
            delegation=delegation,
            presenter_session_expires_at=session.expires_at,
        )

    def validate_operation_approval_for_t1(
        self,
        *,
        approval: SequentialComputerOperationApproval,
        packet: SequentialComputerOperationApprovalPacket,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        observed_at: str,
    ) -> None:
        if packet.plan.payload["operation_id"] != self._operation_id:
            raise ValueError("operation changed")
        validate_sequential_computer_operation_approval_for_t1(
            approval,
            packet=packet,
            delegation=delegation,
            challenge_token=_TOKEN,
            observed_at=observed_at,
            presenter_session_expires_at=self._context.session.expires_at,
        )


class SequentialWebComputerOperationApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)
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
        self.delegation = _delegation()
        self._insert_run_root()
        self.utc = _MutableUtc("2026-07-26T12:00:00Z")
        presenter_session_ids = iter((_id(14), _id(15), _id(16)))
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=_id(4),
            shell_origin=_ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=_SCOPE,
            handoff_code=_HANDOFF,
            utc_now=self.utc,
            random_bytes=lambda count: bytes((77,)) * count,
            new_uuid=lambda: next(presenter_session_ids),
        )
        self.session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=_HANDOFF),
            shell_origin=_ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=_SCOPE,
            host_generation_id=_id(4),
        )
        binding = self.registry.resolve_session(
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=_ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=_SCOPE,
            host_generation_id=_id(4),
        )
        assert binding is not None
        self.context = _SequentialRunWebPresenterContext(
            registry=self.registry,
            session=binding,
            shell_origin=_ORIGIN,
        )
        self.utc.set("2026-07-26T12:01:00Z")

    def tearDown(self) -> None:
        self.registry.close()
        self.connection.close()
        self._tmpdir.cleanup()

    def test_web_prepare_query_approve_replay_and_t1_consumption(self) -> None:
        presenter = self._presenter()
        results: list[SequentialHttpOperationApprovalDecisionState] = []

        def decide() -> None:
            packet = self._wait_for_packet(presenter)
            self.assertIs(
                presenter.get_computer_operation_approval(presenter_session_id=_id(914)).state,
                SequentialHttpOperationApprovalQueryState.UNAVAILABLE,
            )
            command = self._command(packet, SequentialRunApprovalDecisionValue.APPROVE)
            results.append(presenter.decide_computer_operation_approval(command).state)
            results.append(presenter.decide_computer_operation_approval(command).state)
            self.assertIs(
                presenter.get_computer_operation_approval(
                    presenter_session_id=self.session.presenter_session_id
                ).state,
                SequentialHttpOperationApprovalQueryState.NONE,
            )

        decision_thread = Thread(target=decide)
        decision_thread.start()
        custody = self._ceremony(presenter).approve_operation(
            delegation=self.delegation,
            preparation=self._preparation(_id(101)),
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )
        self._join(decision_thread)
        self.assertEqual(
            results,
            [
                SequentialHttpOperationApprovalDecisionState.APPROVED,
                SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED,
            ],
        )
        reserved = reserve_sequential_run_delegation_operation(
            self.delegation,
            expected_revision=self.delegation.revision,
            operation_id=custody.operation_id,
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.transactions.transaction() as scope:
            consumed = custody.consume_in_current_transaction(
                scope=scope,
                preparation=self._preparation(custody.operation_id),
                delegation=self.delegation,
                request=_request(),
                transitioned_at="2026-07-26T12:02:00Z",
            )
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=self.delegation.revision,
                expected_state=self.delegation.state,
                replacement=reserved,
            )
        custody.require_consumed_readback()
        self.assertIs(consumed.state, SequentialComputerOperationApprovalState.CONSUMED)
        self.assertEqual(
            self.delegations.get(self.delegation.delegation_id).allowance_reserved,
            1,
        )

    def test_presenter_refresh_preserves_one_pending_operation_for_the_successor(self) -> None:
        presenter = self._presenter()
        observations: dict[str, object] = {}

        def refresh_and_approve() -> None:
            packet = self._wait_for_packet(presenter)
            original_session_id = self.session.presenter_session_id
            successor = self.registry.reissue_from_active_session(
                presenter_session_id=original_session_id,
                shell_origin=_ORIGIN,
                actor_id=SEQUENTIAL_RUN_ACTOR_ID,
                authority_scope=_SCOPE,
                host_generation_id=_id(4),
            )
            observations["packet_session_id"] = packet.plan.payload["presenter_session_id"]
            observations["old_state"] = presenter.get_computer_operation_approval(
                presenter_session_id=original_session_id
            ).state
            refreshed = presenter.get_computer_operation_approval(
                presenter_session_id=successor.presenter_session_id
            )
            observations["new_state"] = refreshed.state
            proof = _proof(
                packet,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                session_id=successor.presenter_session_id,
                session_key=successor.presenter_session_key,
                commitment=packet.approval_plan_commitment,
                changes={},
            )
            observations["decision"] = presenter.decide_computer_operation_approval(
                SequentialHttpOperationApprovalDecisionCommand(
                    approval_id=packet.plan.payload["approval_id"],
                    approval_plan_commitment=packet.approval_plan_commitment,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=proof,
                )
            ).state

        thread = Thread(target=refresh_and_approve)
        thread.start()
        custody = self._ceremony(presenter).approve_operation(
            delegation=self.delegation,
            preparation=self._preparation(_id(115)),
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )
        self._join(thread)

        self.assertEqual(observations["packet_session_id"], self.session.presenter_session_id)
        self.assertIs(
            observations["old_state"],
            SequentialHttpOperationApprovalQueryState.UNAVAILABLE,
        )
        self.assertIs(
            observations["new_state"],
            SequentialHttpOperationApprovalQueryState.PENDING,
        )
        self.assertIs(
            observations["decision"],
            SequentialHttpOperationApprovalDecisionState.APPROVED,
        )
        self.assertEqual(custody.operation_id, _id(115))

    def test_presenter_refresh_before_t0_preserves_request_bound_root(self) -> None:
        original_session_id = self.session.presenter_session_id
        successor = self.registry.reissue_from_active_session(
            presenter_session_id=original_session_id,
            shell_origin=_ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=_SCOPE,
            host_generation_id=_id(4),
        )
        preparation = SequentialRunComputerResourcePreparation(
            _guard=computer_resource_profile._PROFILE_PREPARATION_GUARD,
            app_home=self.app_home,
            catalog=object(),  # type: ignore[arg-type]
            prepared_resource=object(),  # type: ignore[arg-type]
            binding={"resource_reference": _id(5)},
            policy=object(),  # type: ignore[arg-type]
            limits=object(),  # type: ignore[arg-type]
            challenge_token=_TOKEN,
            delegation_id=self.delegation.delegation_id,
            operation_id=_id(116),
            lock=RLock(),
            web_presenter=self.context,
        )

        packet, approval = preparation.create_operation_approval(
            delegation=self.delegation,
            approval_id=_id(201),
            worker_generation_id=_id(13),
            callback_ordinal=1,
            predicate_ordinal=1,
            presenter_nonce=_nonce(201),
            issued_at="2026-07-26T12:01:00Z",
            request=_request(),
        )

        self.assertNotEqual(successor.presenter_session_id, original_session_id)
        self.assertEqual(packet.plan.payload["presenter_session_id"], original_session_id)
        self.assertEqual(approval.payload["presenter_session_id"], original_session_id)

    def test_web_deny_and_valid_replay_create_no_t1_facts(self) -> None:
        presenter = self._presenter()
        states: list[SequentialHttpOperationApprovalDecisionState] = []

        def deny() -> None:
            packet = self._wait_for_packet(presenter)
            command = self._command(packet, SequentialRunApprovalDecisionValue.DENY)
            states.append(presenter.decide_computer_operation_approval(command).state)
            states.append(presenter.decide_computer_operation_approval(command).state)

        thread = Thread(target=deny)
        thread.start()
        with self.assertRaises(SequentialComputerOperationApprovalDenied):
            self._ceremony(presenter).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(102)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._join(thread)
        self.assertEqual(
            states,
            [
                SequentialHttpOperationApprovalDecisionState.DENIED,
                SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED,
            ],
        )
        self._assert_no_t1_facts()

    def test_wrong_session_origin_scope_nonce_commitment_and_mac_mutate_nothing(self) -> None:
        presenter = self._presenter()
        invalid_states: list[SequentialHttpOperationApprovalDecisionState] = []

        def challenge() -> None:
            packet = self._wait_for_packet(presenter)
            mutations = (
                {"presenter_session_id": _id(914)},
                {"shell_origin": "http://localhost:9999"},
                {"authority_scope": "app_home:/tmp/other"},
                {"presenter_nonce": _nonce(91)},
                {"mac": "hmac-sha256:" + ("0" * 64)},
            )
            for changes in mutations:
                command = self._command(
                    packet,
                    SequentialRunApprovalDecisionValue.APPROVE,
                    proof_changes=changes,
                )
                invalid_states.append(presenter.decide_computer_operation_approval(command).state)
                current = self._read_approval(packet.plan.payload["approval_id"])
                self.assertIs(current.state, SequentialComputerOperationApprovalState.PREPARED)
            wrong_commitment = "hmac-sha256:" + ("f" * 64)
            invalid_states.append(
                presenter.decide_computer_operation_approval(
                    self._command(
                        packet,
                        SequentialRunApprovalDecisionValue.APPROVE,
                        commitment=wrong_commitment,
                    )
                ).state
            )
            current = self._read_approval(packet.plan.payload["approval_id"])
            self.assertIs(current.state, SequentialComputerOperationApprovalState.PREPARED)
            presenter.decide_computer_operation_approval(
                self._command(packet, SequentialRunApprovalDecisionValue.DENY)
            )

        thread = Thread(target=challenge)
        thread.start()
        with self.assertRaises(SequentialComputerOperationApprovalDenied):
            self._ceremony(presenter).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(103)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._join(thread)
        self.assertEqual(
            invalid_states,
            [SequentialHttpOperationApprovalDecisionState.UNAVAILABLE] * 6,
        )
        self._assert_no_t1_facts()

    def test_expiry_wakes_owner_and_creates_no_t1_facts(self) -> None:
        presenter = self._presenter(
            timestamps=_TimestampSequence(
                "2026-07-26T12:01:00Z",
                "2026-07-26T12:06:00Z",
            ),
            presenter_utc=lambda: datetime(2026, 7, 26, 12, 6, tzinfo=UTC),
        )
        with self.assertRaises(SequentialComputerOperationApprovalExpired):
            self._ceremony(
                presenter,
                timestamps=_TimestampSequence(
                    "2026-07-26T12:01:00Z",
                    "2026-07-26T12:06:00Z",
                ),
            ).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(104)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._assert_no_t1_facts()

    def test_cancellation_readback_wakes_owner_without_denial(self) -> None:
        presenter = self._presenter()

        def cancel() -> None:
            packet = self._wait_for_packet(presenter)
            with closing(connect_existing_database(database_path(self.app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                approvals = SQLiteSequentialComputerOperationApprovalStore(
                    connection,
                    transactions=transactions,
                )
                delegations = SQLiteSequentialRunDelegationStore(
                    connection,
                    transactions=transactions,
                )
                with transactions.transaction() as scope:
                    invalidated = approvals.invalidate_for_cancellation_in_current_transaction(
                        scope=scope,
                        run_id=self.delegation.scope.run_id,
                        transitioned_at="2026-07-26T12:01:30Z",
                    )
                    current = delegations.get(self.delegation.delegation_id)
                    assert current is not None
                    revoked = revoke_sequential_run_delegation(
                        current,
                        transitioned_at="2026-07-26T12:01:30Z",
                    )
                    delegations.compare_and_set(
                        scope=scope,
                        expected_revision=current.revision,
                        expected_state=current.state,
                        replacement=revoked,
                    )
            assert invalidated is not None
            self.assertEqual(invalidated.approval_id, packet.plan.payload["approval_id"])
            presenter.notify_durable_run_cancellation(invalidated)

        thread = Thread(target=cancel)
        thread.start()
        with self.assertRaises(SequentialComputerOperationApprovalCancelled):
            self._ceremony(
                presenter,
                timestamps=_TimestampSequence(
                    "2026-07-26T12:01:00Z",
                    "2026-07-26T12:01:30Z",
                ),
            ).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(105)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._join(thread)
        approval = self._read_approval(_id(200))
        self.assertEqual(approval.payload["invalidation_code"], "run_cancelled")
        self.assertIs(
            self.delegations.get(self.delegation.delegation_id).state,
            SequentialRunDelegationState.REVOKED,
        )
        self._assert_no_t1_facts(expect_delegation_unchanged=False)

    def test_concurrent_decisions_have_one_winner_and_one_replay(self) -> None:
        presenter = self._presenter()
        states: list[SequentialHttpOperationApprovalDecisionState] = []
        state_lock = Lock()

        def dispatch() -> None:
            packet = self._wait_for_packet(presenter)
            command = self._command(packet, SequentialRunApprovalDecisionValue.APPROVE)

            def decide() -> None:
                state = presenter.decide_computer_operation_approval(command).state
                with state_lock:
                    states.append(state)

            contenders = (Thread(target=decide), Thread(target=decide))
            for contender in contenders:
                contender.start()
            for contender in contenders:
                self._join(contender)

        thread = Thread(target=dispatch)
        thread.start()
        custody = self._ceremony(presenter).approve_operation(
            delegation=self.delegation,
            preparation=self._preparation(_id(106)),
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )
        self._join(thread)
        self.assertCountEqual(
            states,
            [
                SequentialHttpOperationApprovalDecisionState.APPROVED,
                SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED,
            ],
        )
        self.assertIs(
            self._read_approval(custody.approval_id).state,
            SequentialComputerOperationApprovalState.APPROVED,
        )

    def test_prior_replay_cannot_wake_a_later_pending_operation(self) -> None:
        presenter = self._presenter(
            timestamps=_TimestampSequence(
                "2026-07-26T12:01:00Z",
                "2026-07-26T12:03:00Z",
            )
        )
        prior_commands: list[SequentialHttpOperationApprovalDecisionCommand] = []

        def approve_first() -> None:
            packet = self._wait_for_packet(presenter)
            command = self._command(
                packet,
                SequentialRunApprovalDecisionValue.APPROVE,
                proof_changes={"expires_at": "2026-07-26T12:05:00Z"},
            )
            prior_commands.append(command)
            self.assertIs(
                presenter.decide_computer_operation_approval(command).state,
                SequentialHttpOperationApprovalDecisionState.APPROVED,
            )

        first_thread = Thread(target=approve_first)
        first_thread.start()
        first = self._ceremony(presenter, approval_id=_id(200)).approve_operation(
            delegation=self.delegation,
            preparation=self._preparation(_id(106)),
            request=_request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )
        self._join(first_thread)
        reserved = reserve_sequential_run_delegation_operation(
            self.delegation,
            expected_revision=self.delegation.revision,
            operation_id=first.operation_id,
            transitioned_at="2026-07-26T12:02:00Z",
        )
        with self.transactions.transaction() as scope:
            first.consume_in_current_transaction(
                scope=scope,
                preparation=self._preparation(first.operation_id),
                delegation=self.delegation,
                request=_request(),
                transitioned_at="2026-07-26T12:02:00Z",
            )
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=self.delegation.revision,
                expected_state=self.delegation.state,
                replacement=reserved,
            )
        cleared = clear_sequential_run_delegation_active_operation(
            reserved,
            expected_revision=reserved.revision,
            operation_id=first.operation_id,
            transitioned_at="2026-07-26T12:02:01Z",
        )
        with self.transactions.transaction() as scope:
            self.delegations.compare_and_set(
                scope=scope,
                expected_revision=reserved.revision,
                expected_state=reserved.state,
                replacement=cleared,
            )
        self.delegation = cleared
        self.utc.set("2026-07-26T12:03:00Z")

        observed: list[SequentialHttpOperationApprovalQueryState] = []

        def replay_then_approve_second() -> None:
            packet = self._wait_for_packet(presenter)
            self.assertIs(
                presenter.decide_computer_operation_approval(prior_commands[0]).state,
                SequentialHttpOperationApprovalDecisionState.ALREADY_DECIDED,
            )
            observed.append(
                presenter.get_computer_operation_approval(
                    presenter_session_id=self.session.presenter_session_id
                ).state
            )
            presenter.decide_computer_operation_approval(
                self._command(packet, SequentialRunApprovalDecisionValue.APPROVE)
            )

        second_thread = Thread(target=replay_then_approve_second)
        second_thread.start()
        second = self._ceremony(
            presenter,
            approval_id=_id(201),
            timestamps=_TimestampSequence("2026-07-26T12:03:00Z"),
        ).approve_operation(
            delegation=self.delegation,
            preparation=self._preparation(_id(107)),
            request=_request(),
            callback_ordinal=2,
            predicate_ordinal=1,
        )
        self._join(second_thread)
        self.assertEqual(observed, [SequentialHttpOperationApprovalQueryState.PENDING])
        self.assertEqual(second.approval_id, _id(201))

    def test_close_and_generation_loss_never_reconstruct_packet(self) -> None:
        presenter = self._presenter()
        observed: list[SequentialHttpOperationApprovalQueryState] = []

        def close() -> None:
            self._wait_for_packet(presenter)
            presenter.close()
            observed.append(
                presenter.get_computer_operation_approval(
                    presenter_session_id=self.session.presenter_session_id
                ).state
            )

        thread = Thread(target=close)
        thread.start()
        with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
            self._ceremony(presenter).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(107)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._join(thread)
        self.assertEqual(observed, [SequentialHttpOperationApprovalQueryState.UNAVAILABLE])
        prepared = self._read_approval(_id(200))
        self.assertIs(prepared.state, SequentialComputerOperationApprovalState.PREPARED)
        database_bytes = database_path(self.app_home).read_bytes()
        self.assertNotIn(b"/private/web-live-executable", database_bytes)
        self.assertNotIn(b"private-web-operation-argument", database_bytes)
        self.assertNotIn(_TOKEN.encode("ascii"), database_bytes)
        restarted = self._presenter()
        self.assertIs(
            restarted.get_computer_operation_approval(
                presenter_session_id=self.session.presenter_session_id
            ).state,
            SequentialHttpOperationApprovalQueryState.NONE,
        )
        self._assert_no_t1_facts()

    def test_registry_generation_loss_hides_packet_and_host_shutdown_wakes(self) -> None:
        presenter = self._presenter()
        observed: list[SequentialHttpOperationApprovalQueryState] = []

        def lose_generation() -> None:
            self._wait_for_packet(presenter)
            self.registry.close()
            observed.append(
                presenter.get_computer_operation_approval(
                    presenter_session_id=self.session.presenter_session_id
                ).state
            )
            presenter.request_host_shutdown()

        thread = Thread(target=lose_generation)
        thread.start()
        with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
            self._ceremony(presenter).approve_operation(
                delegation=self.delegation,
                preparation=self._preparation(_id(108)),
                request=_request(),
                callback_ordinal=1,
                predicate_ordinal=1,
            )
        self._join(thread)
        self.assertEqual(observed, [SequentialHttpOperationApprovalQueryState.UNAVAILABLE])
        self._assert_no_t1_facts()

    def _presenter(
        self,
        *,
        timestamps: _TimestampSequence | None = None,
        presenter_utc=None,
    ) -> SequentialWebComputerOperationApprovalPresenter:
        return SequentialWebComputerOperationApprovalPresenter(
            app_home=self.app_home,
            challenge_id=self.delegation.scope.challenge_id,
            identity=_identity(self.delegation),
            context=self.context,
            timestamp_now=(
                _TimestampSequence("2026-07-26T12:01:00Z") if timestamps is None else timestamps
            ),
            utc_now=self.utc if presenter_utc is None else presenter_utc,
        )

    def _ceremony(
        self,
        presenter: SequentialWebComputerOperationApprovalPresenter,
        *,
        timestamps: _TimestampSequence | None = None,
        approval_id: str = _id(200),
    ) -> SequentialComputerOperationApprovalCeremony:
        return SequentialComputerOperationApprovalCeremony(
            identity=_identity(self.delegation),
            transactions=self.transactions,
            delegations=self.delegations,
            approvals=self.approvals,
            process_gates=_ProcessGate(),
            presenter=presenter,
            timestamp_now=(
                _TimestampSequence("2026-07-26T12:01:00Z") if timestamps is None else timestamps
            ),
            new_uuid=lambda: approval_id,
            nonce_entropy=lambda count: bytes((int(approval_id[-3:]) % 256,)) * count,
        )

    def _preparation(self, operation_id: str) -> _WebPreparation:
        return _WebPreparation(operation_id=operation_id, context=self.context)

    def _wait_for_packet(
        self,
        presenter: SequentialWebComputerOperationApprovalPresenter,
    ) -> SequentialComputerOperationApprovalPacket:
        wait = ThreadEvent()
        for _ in range(1_000):
            result = presenter.get_computer_operation_approval(
                presenter_session_id=self.session.presenter_session_id
            )
            if result.state is SequentialHttpOperationApprovalQueryState.PENDING:
                assert result.packet is not None
                durable = self._read_approval(result.packet.plan.payload["approval_id"])
                self.assertIs(
                    durable.state,
                    SequentialComputerOperationApprovalState.PREPARED,
                )
                self.assertEqual(
                    durable.payload["presenter_session_id"],
                    self.session.presenter_session_id,
                )
                return result.packet
            wait.wait(0.005)
        raise AssertionError("pending Web operation approval did not appear")

    def _command(
        self,
        packet: SequentialComputerOperationApprovalPacket,
        decision: SequentialRunApprovalDecisionValue,
        *,
        proof_changes: dict[str, object] | None = None,
        commitment: str | None = None,
    ) -> SequentialHttpOperationApprovalDecisionCommand:
        exact_commitment = packet.approval_plan_commitment if commitment is None else commitment
        proof = _proof(
            packet,
            decision=decision,
            session_id=self.session.presenter_session_id,
            session_key=self.session.presenter_session_key,
            commitment=exact_commitment,
            changes={} if proof_changes is None else proof_changes,
        )
        return SequentialHttpOperationApprovalDecisionCommand(
            approval_id=packet.plan.payload["approval_id"],
            approval_plan_commitment=exact_commitment,
            decision=decision,
            presenter_proof=proof,
        )

    def _read_approval(self, approval_id: str) -> SequentialComputerOperationApproval:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            approval = SQLiteSequentialComputerOperationApprovalStore(connection).get_by_id(
                approval_id
            )
        assert approval is not None
        return approval

    def _assert_no_t1_facts(self, *, expect_delegation_unchanged: bool = True) -> None:
        for table in (
            "moves",
            "agent_run_sequential_computer_operations",
            "computer_execution_physical_resource_reservations",
        ):
            self.assertEqual(
                self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                0,
            )
        current = self.delegations.get(self.delegation.delegation_id)
        assert current is not None
        self.assertEqual(current.allowance_reserved, 0)
        self.assertIsNone(current.active_operation_id)
        if expect_delegation_unchanged:
            self.assertEqual(current, self.delegation)

    def _insert_run_root(self) -> None:
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": self.delegation.scope.invocation_id,
            "delegation_id": self.delegation.delegation_id,
            "delegation_scope_digest": self.delegation.delegation_scope_digest,
            "plan_commitment": _PLAN_COMMITMENT,
        }
        with self.transactions.transaction() as scope:
            self.connection.execute(
                "INSERT INTO jobs (id, job_type, state, payload_json) "
                "VALUES (?, 'agent.run.v1', 'running', ?)",
                (self.delegation.scope.job_id, encode_canonical_json(job_payload)),
            )
            self.connection.execute(
                "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                (self.delegation.scope.run_id, self.delegation.scope.job_id),
            )
            self.delegations.create(scope=scope, delegation=self.delegation)

    def _join(self, thread: Thread) -> None:
        thread.join(10.0)
        self.assertFalse(thread.is_alive(), "Web operation approval thread did not finish")


def _proof(
    packet: SequentialComputerOperationApprovalPacket,
    *,
    decision: SequentialRunApprovalDecisionValue,
    session_id: str,
    session_key: str,
    commitment: str,
    changes: dict[str, object],
) -> WebShellPresenterProof:
    plan = packet.plan.payload
    issued_at = datetime.strptime(plan["issued_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    proof_expires_at = (issued_at + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    unsigned: dict[str, object] = {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": session_id,
        "target_kind": "computer_operation",
        "target_id": plan["approval_id"],
        "decision": decision.value,
        "target_commitment": commitment,
        "fingerprint": commitment.removeprefix("hmac-sha256:")[:16],
        "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
        "authority_scope": _SCOPE,
        "shell_origin": _ORIGIN,
        "presenter_nonce": plan["presenter_nonce"],
        "issued_at": plan["issued_at"],
        "expires_at": proof_expires_at,
    }
    unsigned.update({key: value for key, value in changes.items() if key != "mac"})
    key = base64.b64decode(session_key + "=", altchars=b"-_")
    mac = "hmac-sha256:" + hmac.digest(key, canonical_json_bytes(unsigned), "sha256").hex()
    if "mac" in changes:
        mac = changes["mac"]
    return WebShellPresenterProof.from_payload({**unsigned, "mac": mac})


def _nonce(octet: int) -> str:
    return base64.urlsafe_b64encode(bytes((octet,)) * 32).rstrip(b"=").decode("ascii")


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/private/web-live-executable",
            "arguments": ["%s", "private-web-operation-argument"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _identity(
    delegation: SequentialRunDelegation,
) -> SequentialComputerOperationApprovalOwnerIdentity:
    return SequentialComputerOperationApprovalOwnerIdentity(
        invocation_id=delegation.scope.invocation_id,
        job_id=delegation.scope.job_id,
        run_id=delegation.scope.run_id,
        delegation_id=delegation.delegation_id,
        worker_generation_id=_id(13),
    )


def _delegation() -> SequentialRunDelegation:
    return new_active_sequential_run_delegation(
        SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": _id(11),
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": "local.http",
                "authority_scope": _SCOPE,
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
