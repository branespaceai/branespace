from __future__ import annotations

import copy
import dataclasses
import pickle
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval import (
    web_presenter as web_approval_module,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    SequentialComputerOperationApprovalCeremony,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalOwnerIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    SequentialWebComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    _SequentialRunWebPresenterContext,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionState,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    _SequentialHttpLiveControlSlot,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _ProductionSequentialHttpLiveRunControl,
    _TerminalSettlement,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_inspection import (
    SequentialHttpLiveInspectionProbe,
    SequentialHttpLiveInspector,
    _mint_sequential_http_live_inspection_probe,
    _owner_aware_snapshot,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialComputerOperationApprovalStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalState,
    build_sequential_computer_operation_approval_packet,
    build_sequential_computer_operation_approval_plan,
    new_prepared_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_for_t1,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from tests.integration.agents.runs.sequential.computer import (
    web_operation_fixtures as approval_cases,
)
from tests.integration.agents.runs.sequential.execution import test_currentness as currentness_cases
from tests.integration.agents.runs.sequential.http import (
    test_sqlite_metadata as http_metadata_cases,
)
from tests.support.agents.storage_inspection.runs import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    SQLiteSequentialInspectionSnapshotReader,
)
from tests.support.substrate.home import sqlite_storage_provider

_WORKER_GENERATION_ID = "60000000-0000-4000-8000-000000000001"


class SequentialHttpLiveInspectionTests(unittest.TestCase):
    def test_exact_http_live_slot_projects_current_running_aggregate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            control = _control_for_http_lifecycle(arranged)
            result = _inspect_slot(_published_slot(control), arranged)

        self.assertEqual(result.classification, "running")
        self.assertEqual(result.reason_code, "run_in_progress")
        assert result.record is not None
        self.assertEqual(result.record["worker_custody_state"], "active_current")
        self.assertEqual(result.record["move_count"], 0)
        self.assertIsNone(result.record["pending_computer_approval_id"])

    def test_origin_authority_and_identity_drift_fall_back_canonically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            for field_name in (
                "challenge_id",
                "invocation_id",
                "run_id",
                "delegation_id",
                "authority_scope",
                "host_generation_id",
            ):
                with self.subTest(field_name=field_name):
                    control = _control_for_http_lifecycle(
                        arranged,
                        probe_overrides={field_name: _different_value(field_name)},
                    )
                    result = _inspect_slot(_published_slot(control), arranged)
                    _assert_canonical_unknown(self, result)

    def test_direct_probe_cannot_promote_a_cli_origin(self) -> None:
        with currentness_cases._currentness_harness() as harness:
            delegation = harness.claim.delegation
            probe = _mint_sequential_http_live_inspection_probe(
                challenge_id=delegation.scope.challenge_id,
                invocation_id=delegation.scope.invocation_id,
                job_id=delegation.scope.job_id,
                run_id=delegation.scope.run_id,
                delegation_id=delegation.delegation_id,
                authority_scope=delegation.scope.payload["authority_scope"],
                host_generation_id=harness.claim.binding.payload["host_generation_id"],
                worker_generation_id=currentness_cases._WORKER_GENERATION_ID,
                prior_effect_or_commit_uncertainty_recorded=False,
            )
            candidate = SequentialHttpLiveInspector(
                storage_provider=sqlite_storage_provider(harness.app_home), expected_history=None
            )._read_live_candidate(
                probe=probe,
                job_id=delegation.scope.job_id,
                after_sequence=0,
                page_limit=32,
            )
            result = candidate._resolve_after_revalidation(probe)

        _assert_canonical_unknown(self, result)

    def test_prior_uncertainty_preserves_active_effect_flags_or_commit_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            control = _control_for_http_lifecycle(arranged, prior_uncertainty=True)
            no_active = _inspect_slot(_published_slot(control), arranged)
            probe = control.inspection_probe()
            reader = SQLiteSequentialInspectionSnapshotReader(app_home=arranged.app_home)
            snapshot = reader.read_sequential_inspection_snapshot(
                job_id=arranged.job_id,
                after_sequence=0,
                page_limit=32,
            )
            rows = SQLiteSequentialInspectionReader(
                database_path(arranged.app_home),
                vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
            ).read(job_id=arranged.job_id, after_sequence=0, page_limit=32)
            assert snapshot is not None and rows is not None
            active_moves = replace(snapshot.moves, active_move=object())
            active_model = replace(
                snapshot,
                moves=active_moves,
                computer_effect_outcome_unknown=False,
                role_effect_outcome_unknown=True,
            )
            active_computer = replace(
                active_model,
                computer_effect_outcome_unknown=True,
            )
            model_overlay = _owner_aware_snapshot(
                snapshot=active_model,
                rows=rows,
                probe=probe,
            )
            computer_overlay = _owner_aware_snapshot(
                snapshot=active_computer,
                rows=rows,
                probe=probe,
            )

        self.assertEqual(no_active.classification, "outcome_unknown")
        self.assertEqual(no_active.reason_code, "commit_or_readback_unknown")
        assert no_active.record is not None
        self.assertEqual(no_active.record["worker_custody_state"], "active_current")
        self.assertTrue(model_overlay.role_effect_outcome_unknown)
        self.assertFalse(model_overlay.computer_effect_outcome_unknown)
        self.assertFalse(model_overlay.commit_or_readback_unknown)
        self.assertTrue(computer_overlay.role_effect_outcome_unknown)
        self.assertTrue(computer_overlay.computer_effect_outcome_unknown)
        self.assertFalse(computer_overlay.commit_or_readback_unknown)

    def test_close_completes_during_blocked_read_and_discards_stale_live_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            slot = _published_slot(_control_for_http_lifecycle(arranged))
            inspector = SequentialHttpLiveInspector(
                storage_provider=sqlite_storage_provider(arranged.app_home), expected_history=None
            )
            original_reader = inspector._reader
            entered = Event()
            release = Event()
            closed = Event()
            results = []
            failures: list[BaseException] = []

            class _BlockingReader:
                def read(blocking_self, **kwargs):
                    del blocking_self
                    entered.set()
                    if not release.wait(timeout=2):
                        raise AssertionError("blocked inspection was not released")
                    return original_reader.read(**kwargs)

            inspector._reader = _BlockingReader()

            def inspect() -> None:
                try:
                    results.append(
                        slot.inspect_current_run(
                            inspector=inspector,
                            job_id=arranged.job_id,
                            after_sequence=0,
                            page_limit=32,
                        )
                    )
                except BaseException as exc:
                    failures.append(exc)

            inspection_thread = Thread(target=inspect)
            inspection_thread.start()
            self.assertTrue(entered.wait(timeout=2))

            def close_slot() -> None:
                slot.close_from_owner_thread()
                closed.set()

            close_thread = Thread(target=close_slot)
            close_thread.start()
            self.assertTrue(closed.wait(timeout=0.5))
            self.assertFalse(release.is_set())
            release.set()
            inspection_thread.join(timeout=2)
            close_thread.join(timeout=2)

        self.assertFalse(inspection_thread.is_alive())
        self.assertFalse(close_thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        assert results[0] is not None
        _assert_canonical_unknown(self, results[0])

    def test_probe_rejects_copy_dataclass_pickle_and_corruption_at_use(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = http_metadata_cases._http_running_lifecycle(
                Path(temporary), resources=resources
            )
            probe = _control_for_http_lifecycle(arranged).inspection_probe()
            _assert_noncopyable_nonserializable(self, probe)
            corrupted = _control_for_http_lifecycle(arranged).inspection_probe()
            object.__setattr__(corrupted, "_guard", object())
            with self.assertRaises(TypeError):
                SequentialHttpLiveInspector(
                    storage_provider=sqlite_storage_provider(arranged.app_home),
                    expected_history=None,
                )._read_live_candidate(
                    probe=corrupted,
                    job_id=arranged.job_id,
                    after_sequence=0,
                    page_limit=32,
                )


class SequentialHttpLiveInspectionWebApprovalTests(unittest.TestCase):
    def test_exact_web_presenter_exposes_prepared_and_approved_same_snapshot(self) -> None:
        with _WebLiveFixture() as fixture:
            uncertainty = {"recorded": False}
            slot = fixture.composite_slot(uncertainty=uncertainty)
            inspector = SequentialHttpLiveInspector(
                storage_provider=sqlite_storage_provider(fixture.app_home), expected_history=None
            )
            results: dict[str, object] = {}
            failures: list[BaseException] = []
            original_wake = web_approval_module._wake_from_approval

            def inspect() -> object:
                return slot.inspect_current_run(
                    inspector=inspector,
                    job_id=fixture.delegation.scope.job_id,
                    after_sequence=0,
                    page_limit=32,
                )

            def capture_approved(approval):
                results["approved"] = inspect()
                results["approved_mismatch"] = fixture.mismatched_pending_inspection(
                    inspector,
                    approval_id=approval.approval_id,
                    approval_state="prepared",
                    presenter_session_id=fixture.session.presenter_session_id,
                )
                return original_wake(approval)

            def decide() -> None:
                try:
                    packet = fixture.wait_for_packet()
                    attestation = fixture.presenter._inspection_attestation()
                    self.assertIsNotNone(attestation)
                    _assert_noncopyable_nonserializable(self, attestation)
                    uncertainty["recorded"] = True
                    results["uncertain"] = inspect()
                    uncertainty["recorded"] = False
                    results["prepared"] = inspect()
                    results["prepared_mismatch"] = fixture.mismatched_pending_inspection(
                        inspector,
                        approval_id=packet.plan.payload["approval_id"],
                        approval_state="prepared",
                        presenter_session_id=approval_cases._id(999),
                    )
                    results["decision"] = fixture.presenter.decide_computer_operation_approval(
                        fixture.command(packet)
                    )
                except BaseException as exc:
                    failures.append(exc)

            with patch.object(
                web_approval_module,
                "_wake_from_approval",
                side_effect=capture_approved,
            ):
                thread = Thread(target=decide)
                thread.start()
                fixture.approve_operation(operation_id=approval_cases._id(101))
                _join(thread)

            self.assertEqual(failures, [])
            for state in ("prepared", "approved"):
                result = results[state]
                assert result is not None
                self.assertEqual(result.classification, "running")
                self.assertEqual(result.reason_code, "run_in_progress")
                assert result.record is not None
                self.assertEqual(result.record["worker_custody_state"], "active_current")
                self.assertEqual(result.record["pending_computer_approval_state"], state)
                self.assertIsNotNone(result.record["pending_computer_approval_id"])
                mismatch = results[f"{state}_mismatch"]
                assert mismatch is not None
                _assert_canonical_unknown(self, mismatch)
            uncertain = results["uncertain"]
            assert uncertain is not None and uncertain.record is not None
            self.assertEqual(uncertain.classification, "outcome_unknown")
            self.assertEqual(uncertain.reason_code, "commit_or_readback_unknown")
            self.assertEqual(uncertain.record["worker_custody_state"], "active_current")
            self.assertIsNone(uncertain.record["pending_computer_approval_id"])

    def test_web_cas_uncertainty_stays_active_current_without_pending_metadata(
        self,
    ) -> None:
        with _WebLiveFixture() as fixture:
            slot = fixture.composite_slot()
            inspector = SequentialHttpLiveInspector(
                storage_provider=sqlite_storage_provider(fixture.app_home), expected_history=None
            )
            results: dict[str, object] = {}
            failures: list[BaseException] = []

            def inspect() -> object:
                return slot.inspect_current_run(
                    inspector=inspector,
                    job_id=fixture.delegation.scope.job_id,
                    after_sequence=0,
                    page_limit=32,
                )

            def decide() -> None:
                try:
                    packet = fixture.wait_for_packet()
                    results["decision"] = fixture.presenter.decide_computer_operation_approval(
                        fixture.command(packet)
                    )
                    attestation = fixture.presenter._inspection_attestation()
                    self.assertIsNotNone(attestation)
                    assert attestation is not None
                    self.assertTrue(attestation.prior_effect_or_commit_uncertainty_recorded)
                    self.assertIsNone(attestation.approval_id)
                    self.assertIsNone(attestation.approval_state)
                    _assert_noncopyable_nonserializable(self, attestation)
                    results["uncertain"] = inspect()
                    fixture.presenter.close()
                    results["closed"] = inspect()
                except BaseException as exc:
                    failures.append(exc)

            with patch.object(
                SequentialWebComputerOperationApprovalPresenter,
                "_decide_pending",
                side_effect=RuntimeError("operation approval CAS outcome is uncertain"),
            ):
                thread = Thread(target=decide)
                thread.start()
                with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
                    fixture.approve_operation(operation_id=approval_cases._id(109))
                _join(thread)

            self.assertEqual(failures, [])
            decision = results["decision"]
            self.assertIs(
                decision.state,
                SequentialHttpOperationApprovalDecisionState.OUTCOME_UNKNOWN,
            )
            uncertain = results["uncertain"]
            assert uncertain is not None and uncertain.record is not None
            self.assertEqual(uncertain.classification, "outcome_unknown")
            self.assertEqual(uncertain.reason_code, "commit_or_readback_unknown")
            self.assertEqual(
                uncertain.record["worker_custody_state"],
                "active_current",
            )
            self.assertIsNone(uncertain.record["pending_computer_approval_id"])
            self.assertIsNone(uncertain.record["pending_computer_approval_state"])
            _assert_canonical_unknown(self, results["closed"])

    def test_closed_or_stale_web_presenter_hides_durable_pending_approval(self) -> None:
        for stale_kind in ("presenter", "registry"):
            with self.subTest(stale_kind=stale_kind):
                self._assert_stale_web_presenter(stale_kind)

    def _assert_stale_web_presenter(self, stale_kind: str) -> None:
        with _WebLiveFixture() as fixture:
            slot = fixture.composite_slot()
            inspector = SequentialHttpLiveInspector(
                storage_provider=sqlite_storage_provider(fixture.app_home), expected_history=None
            )
            observed: list[object] = []

            def close_and_inspect() -> None:
                fixture.wait_for_packet()
                if stale_kind == "presenter":
                    fixture.presenter.close()
                else:
                    fixture.registry.close()
                observed.append(
                    slot.inspect_current_run(
                        inspector=inspector,
                        job_id=fixture.delegation.scope.job_id,
                        after_sequence=0,
                        page_limit=32,
                    )
                )
                fixture.presenter.close()

            thread = Thread(target=close_and_inspect)
            thread.start()
            with self.assertRaises(SequentialComputerOperationApprovalOutcomeUnknown):
                fixture.approve_operation(operation_id=approval_cases._id(111))
            _join(thread)
            self.assertEqual(len(observed), 1)
            assert observed[0] is not None
            _assert_canonical_unknown(self, observed[0])


class _WebLiveFixture:
    def __enter__(self):
        with ExitStack() as resources:
            self._resources = resources
            self._arrange()
            self._resources = resources.pop_all()
        return self

    def _arrange(self):
        temporary = self._resources.enter_context(tempfile.TemporaryDirectory())
        self.arranged = http_metadata_cases._http_running_lifecycle(
            Path(temporary).resolve(),
            resources=self._resources,
        )
        self.app_home = self.arranged.app_home
        selected = self._resources.enter_context(select_core_storage(self.app_home))
        provider = selected.conversation_storage()
        with closing(provider.preparation_reader()) as reader:
            history = reader.observe_current().history
        self.run_storage = self._resources.enter_context(closing(RunStorage(provider, history)))
        self.connection = self._resources.enter_context(
            closing(connect_existing_database(database_path(self.app_home)))
        )
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.delegations = SQLiteSequentialRunDelegationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.approvals = SQLiteSequentialComputerOperationApprovalStore(
            self.connection,
            transactions=self.transactions,
        )
        delegation = self.delegations.get(self.arranged.delegation_id)
        if delegation is None:
            raise AssertionError("HTTP Web fixture delegation is missing")
        self.delegation = delegation
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(self.arranged.job_id)
        if job is None:
            raise AssertionError("HTTP Web fixture Job is missing")
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        self.computer_binding = metadata["binding"]["computer_binding"]
        self.host_generation_id = metadata["binding"]["host_generation_id"]
        self.worker_generation_id = approval_cases._id(13)
        self.utc = approval_cases._MutableUtc("2026-08-01T12:00:30Z")
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.host_generation_id,
            shell_origin=approval_cases._ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self.arranged.authority_scope,
            handoff_code=approval_cases._HANDOFF,
            utc_now=self.utc,
            random_bytes=lambda count: bytes((77,)) * count,
            new_uuid=lambda: approval_cases._id(14),
        )
        self._resources.callback(self.registry.close)
        self.session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=approval_cases._HANDOFF),
            shell_origin=approval_cases._ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self.arranged.authority_scope,
            host_generation_id=self.host_generation_id,
        )
        binding = self.registry.resolve_session(
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=approval_cases._ORIGIN,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self.arranged.authority_scope,
            host_generation_id=self.host_generation_id,
        )
        if binding is None:
            raise AssertionError("HTTP Web fixture session is missing")
        self.context = _SequentialRunWebPresenterContext(
            registry=self.registry,
            session=binding,
            shell_origin=approval_cases._ORIGIN,
        )
        self.identity = SequentialComputerOperationApprovalOwnerIdentity(
            invocation_id=self.delegation.scope.invocation_id,
            job_id=self.delegation.scope.job_id,
            run_id=self.delegation.scope.run_id,
            delegation_id=self.delegation.delegation_id,
            worker_generation_id=self.worker_generation_id,
        )
        self.utc.set("2026-08-01T12:01:00Z")
        self.presenter = SequentialWebComputerOperationApprovalPresenter(
            computer_plan=approval_cases._operation_computer_plan(approval_cases._request()),
            storage_provider=self.run_storage.provider,
            expected_history=self.run_storage.history,
            challenge_id=self.delegation.scope.challenge_id,
            identity=self.identity,
            context=self.context,
            timestamp_now=approval_cases._TimestampSequence("2026-08-01T12:01:00Z"),
            utc_now=self.utc,
        )
        self._resources.callback(self.presenter.close)

    def __exit__(self, kind, value, traceback) -> None:
        self._resources.__exit__(kind, value, traceback)

    def approve_operation(self, *, operation_id: str):
        ceremony = SequentialComputerOperationApprovalCeremony(
            identity=self.identity,
            storage=self.run_storage,
            process_gates=_ProcessGate(),
            presenter=self.presenter,
            timestamp_now=approval_cases._TimestampSequence("2026-08-01T12:01:00Z"),
            new_uuid=lambda: approval_cases._id(200),
            nonce_entropy=lambda count: bytes((200,)) * count,
        )
        return ceremony.approve_operation(
            delegation=self.delegation,
            preparation=_HttpWebPreparation(
                operation_id=operation_id,
                context=self.context,
                computer_binding=self.computer_binding,
            ),
            request=approval_cases._request(),
            callback_ordinal=1,
            predicate_ordinal=1,
        )

    def wait_for_packet(self):
        wait = Event()
        for _ in range(1_000):
            result = self.presenter.get_computer_operation_approval(
                presenter_session_id=self.session.presenter_session_id
            )
            if result.state.value == "pending":
                assert result.packet is not None
                with closing(connect_existing_database(database_path(self.app_home))) as connection:
                    durable = SQLiteSequentialComputerOperationApprovalStore(connection).get_by_id(
                        result.packet.plan.payload["approval_id"]
                    )
                if (
                    durable is None
                    or durable.state is not SequentialComputerOperationApprovalState.PREPARED
                ):
                    raise AssertionError("pending Web approval is not durably prepared")
                return result.packet
            wait.wait(0.005)
        raise AssertionError("pending Web operation approval did not appear")

    def command(self, packet) -> SequentialHttpOperationApprovalDecisionCommand:
        proof = approval_cases._proof(
            packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            session_id=self.session.presenter_session_id,
            session_key=self.session.presenter_session_key,
            commitment=packet.approval_plan_commitment,
            changes={"authority_scope": self.arranged.authority_scope},
        )
        return SequentialHttpOperationApprovalDecisionCommand(
            approval_id=packet.plan.payload["approval_id"],
            approval_plan_commitment=packet.approval_plan_commitment,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            presenter_proof=proof,
        )

    def composite_slot(self, *, uncertainty=None):
        state = {"recorded": False} if uncertainty is None else uncertainty
        control = object.__new__(_SequentialAgentRunLiveCancellationControl)
        control._app_home = self.app_home
        control._delegation = self.delegation
        control._host_session = SimpleNamespace(
            host_generation_id=self.host_generation_id,
            worker_generation_id=self.worker_generation_id,
            prior_effect_or_commit_uncertainty_recorded=lambda: state["recorded"],
        )
        composite = _ProductionSequentialHttpLiveRunControl(
            app_home=self.app_home,
            verified_authority_scope=self.arranged.authority_scope,
            identity=SequentialHttpConsumedRunIdentity(
                challenge_id=self.delegation.scope.challenge_id,
                invocation_id=self.delegation.scope.invocation_id,
                job_id=self.delegation.scope.job_id,
                run_id=self.delegation.scope.run_id,
                delegation_id=self.delegation.delegation_id,
                memory_mode="disabled",
            ),
            control=control,
            presenter=self.presenter,
            metadata_classifier=_Classifier(),
            settlement=_TerminalSettlement(),
        )
        return _published_slot(composite)

    def mismatched_pending_inspection(
        self,
        inspector,
        *,
        approval_id,
        approval_state,
        presenter_session_id,
    ):
        control = _LiveControl(
            challenge_id=self.delegation.scope.challenge_id,
            invocation_id=self.delegation.scope.invocation_id,
            job_id=self.delegation.scope.job_id,
            run_id=self.delegation.scope.run_id,
            delegation_id=self.delegation.delegation_id,
            authority_scope=self.arranged.authority_scope,
            host_generation_id=self.host_generation_id,
            worker_generation_id=self.worker_generation_id,
            pending_computer_approval_id=approval_id,
            pending_computer_approval_state=approval_state,
            pending_computer_approval_worker_generation_id=self.worker_generation_id,
            pending_computer_approval_presenter_session_id=presenter_session_id,
        )
        return _published_slot(control).inspect_current_run(
            inspector=inspector,
            job_id=self.delegation.scope.job_id,
            after_sequence=0,
            page_limit=32,
        )


class _HttpWebPreparation:
    def __init__(self, *, operation_id, context, computer_binding) -> None:
        self._operation_id = operation_id
        self._context = context
        self._computer_binding = computer_binding
        self._base = approval_cases._WebPreparation(
            operation_id=operation_id,
            context=context,
        )

    @property
    def binding(self):
        return {"resource_reference": self._computer_binding["resource_reference"]}

    @property
    def provider_limits(self):
        return self._base.provider_limits

    @property
    def physical_resource_lock_id(self):
        return self._computer_binding["physical_resource_lock_id"]

    @property
    def operation_id(self):
        return self._operation_id

    @property
    def operation_presenter_session_id(self):
        return self._context.session.presenter_session_id

    def create_operation_approval(
        self,
        *,
        delegation,
        approval_id,
        worker_generation_id,
        callback_ordinal,
        predicate_ordinal,
        presenter_nonce,
        issued_at,
        request,
    ):
        commitment = sequential_run_computer_operation_request_commitment(
            challenge_token=approval_cases._TOKEN,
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
            resource_reference=self._computer_binding["resource_reference"],
            presenter_session_id=self._context.session.presenter_session_id,
            presenter_nonce=presenter_nonce,
            issued_at=issued_at,
            request=request,
            presenter_session_expires_at=self._context.session.expires_at,
        )
        packet = build_sequential_computer_operation_approval_packet(
            plan,
            challenge_token=approval_cases._TOKEN,
        )
        return packet, new_prepared_sequential_computer_operation_approval(
            packet,
            challenge_token=approval_cases._TOKEN,
            delegation=delegation,
            presenter_session_expires_at=self._context.session.expires_at,
        )

    def validate_operation_approval_for_t1(
        self,
        *,
        approval,
        packet,
        delegation,
        request: ComputerExecutionRequest,
        observed_at,
    ) -> None:
        validate_sequential_computer_operation_approval_for_t1(
            approval,
            packet=packet,
            delegation=delegation,
            challenge_token=approval_cases._TOKEN,
            observed_at=observed_at,
            presenter_session_expires_at=self._context.session.expires_at,
        )


class _ProcessGate:
    def is_physical_resource_quarantined(self, **_kwargs) -> bool:
        return False


def _join(thread: Thread) -> None:
    thread.join(timeout=2)
    if thread.is_alive():
        raise AssertionError("HTTP Web fixture thread did not finish")


class _Classifier:
    def classify_cancellation(self, **_kwargs):
        raise AssertionError("inspection must not invoke cancellation classification")


class _Lane:
    def _live_control_published(self, control) -> None:
        self.control = control


class _LiveControl:
    def __init__(
        self,
        *,
        challenge_id,
        invocation_id,
        job_id,
        run_id,
        delegation_id,
        authority_scope,
        host_generation_id,
        worker_generation_id,
        prior_uncertainty=False,
        probe_overrides=None,
        pending_computer_approval_id=None,
        pending_computer_approval_state=None,
        pending_computer_approval_worker_generation_id=None,
        pending_computer_approval_presenter_session_id=None,
        live_web_presenter_session_id=None,
    ) -> None:
        self.challenge_id = challenge_id
        self.invocation_id = invocation_id
        self.job_id = job_id
        self.run_id = run_id
        self.delegation_id = delegation_id
        self.authority_scope = authority_scope
        self.host_generation_id = host_generation_id
        self.worker_generation_id = worker_generation_id
        self.prior_uncertainty = prior_uncertainty
        self.probe_overrides = {} if probe_overrides is None else probe_overrides
        self.pending_computer_approval_id = pending_computer_approval_id
        self.pending_computer_approval_state = pending_computer_approval_state
        self.pending_computer_approval_worker_generation_id = (
            pending_computer_approval_worker_generation_id
        )
        self.pending_computer_approval_presenter_session_id = (
            pending_computer_approval_presenter_session_id
        )
        self.live_web_presenter_session_id = (
            pending_computer_approval_presenter_session_id
            if live_web_presenter_session_id is None
            else live_web_presenter_session_id
        )

    def inspection_probe(self) -> SequentialHttpLiveInspectionProbe:
        values = {
            "challenge_id": self.challenge_id,
            "invocation_id": self.invocation_id,
            "job_id": self.job_id,
            "run_id": self.run_id,
            "delegation_id": self.delegation_id,
            "authority_scope": self.authority_scope,
            "host_generation_id": self.host_generation_id,
            "worker_generation_id": self.worker_generation_id,
            "prior_effect_or_commit_uncertainty_recorded": self.prior_uncertainty,
            "live_web_presenter_session_id": self.live_web_presenter_session_id,
            "pending_computer_approval_id": self.pending_computer_approval_id,
            "pending_computer_approval_state": self.pending_computer_approval_state,
            "pending_computer_approval_worker_generation_id": (
                self.pending_computer_approval_worker_generation_id
            ),
            "pending_computer_approval_presenter_session_id": (
                self.pending_computer_approval_presenter_session_id
            ),
        }
        values.update(self.probe_overrides)
        return _mint_sequential_http_live_inspection_probe(**values)

    def get_computer_operation_approval(self, **_kwargs):
        return None

    def decide_computer_operation_approval(self, _command):
        return None

    def cancel(self, _command):
        return None

    def preflight_cancellation(self, _command, **_kwargs):
        return None

    def request_host_shutdown(self) -> None:
        return None


def _control_for_http_lifecycle(
    arranged,
    *,
    prior_uncertainty=False,
    probe_overrides=None,
) -> _LiveControl:
    return _LiveControl(
        challenge_id=arranged.challenge.challenge_id,
        invocation_id=arranged.invocation_id,
        job_id=arranged.job_id,
        run_id=arranged.run_id,
        delegation_id=arranged.delegation_id,
        authority_scope=arranged.authority_scope,
        host_generation_id=_host_generation_id(arranged),
        worker_generation_id=_WORKER_GENERATION_ID,
        prior_uncertainty=prior_uncertainty,
        probe_overrides=probe_overrides,
    )


def _host_generation_id(arranged) -> str:
    with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
        job = SQLiteRuntimeStore(connection).get_job(arranged.job_id)
    if job is None:
        raise AssertionError("HTTP lifecycle Job is missing")
    return validate_sequential_agent_run_job_metadata(job.payload)["binding"]["host_generation_id"]


def _published_slot(control) -> _SequentialHttpLiveControlSlot:
    slot = _SequentialHttpLiveControlSlot(_Lane())
    slot.publish_from_owner(control)
    return slot


def _inspect_slot(slot, arranged):
    return slot.inspect_current_run(
        inspector=SequentialHttpLiveInspector(
            storage_provider=sqlite_storage_provider(arranged.app_home), expected_history=None
        ),
        job_id=arranged.job_id,
        after_sequence=0,
        page_limit=32,
    )


def _assert_canonical_unknown(case: unittest.TestCase, result) -> None:
    case.assertEqual(result.classification, "outcome_unknown")
    case.assertEqual(result.reason_code, "worker_custody_unproven")
    assert result.record is not None
    case.assertEqual(result.record["worker_custody_state"], "unproven")
    case.assertIsNone(result.record["pending_computer_approval_id"])
    case.assertIsNone(result.record["pending_computer_approval_state"])


def _assert_noncopyable_nonserializable(
    case: unittest.TestCase,
    value: object,
) -> None:
    operations = (
        copy.copy,
        copy.deepcopy,
        pickle.dumps,
        dataclasses.replace,
        dataclasses.asdict,
        dataclasses.astuple,
    )
    for operation in operations:
        with case.subTest(operation=operation), case.assertRaises(TypeError):
            operation(value)


def _different_value(field_name: str) -> str:
    if field_name == "authority_scope":
        return "app_home:/different"
    ordinal = {
        "challenge_id": 21,
        "invocation_id": 22,
        "run_id": 23,
        "delegation_id": 24,
        "host_generation_id": 25,
    }[field_name]
    return f"60000000-0000-4000-8000-{ordinal:012d}"


if __name__ == "__main__":
    unittest.main()
