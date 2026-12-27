from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    SequentialMoveLifecycleSnapshot,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
    SEQUENTIAL_RUNTIME_EVENT_SOURCE,
    _closure_payload,
    _success_trace_payload,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
    SequentialInspectionSnapshot,
    SequentialMoveInspectionEvidence,
    SequentialMovePrefixSummary,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationTerminalReason,
    close_sequential_run_delegation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_computer_binding_digest,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)
from tests.support.computer.persistence.sqlite import (
    ONE_MINUTE_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
)
from tests.support.computer.persistence.sqlite import (
    _uuid as _computer_uuid,
)
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT

_TERMINAL_AT = "2026-08-01T12:20:00Z"
_REVOKED_AT = "2026-08-01T12:19:00Z"
_EMPTY_LIFECYCLE = SequentialMoveLifecycleSnapshot(
    callback_attempt_count=0,
    callback_return_count=0,
    records=(),
    poisoned=False,
    outcome_unknown=False,
    cancellation_revoked=False,
)


class SequentialAgentRestartInspectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.app_home = initialized_home(self._temporary_directory.name)
        with select_core_storage(self.app_home) as selected:
            initialized = _initialize(
                self.app_home,
                binding=_binding(),
                storage_provider=selected.conversation_storage(),
            )
            self.assertEqual(initialized.state, "initialized")
            assert initialized.custody is not None
            claim = initialized.custody.claim_for_worker_launch()
            self.job = claim.job
            self.run = claim.run
            self.delegation = claim.delegation

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def test_valid_completed_failed_cancelled_running_and_unknown_metadata(self) -> None:
        active = _snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            worker_custody_state="active_current",
        )
        revoked_delegation = revoke_sequential_run_delegation(
            self.delegation,
            transitioned_at=_REVOKED_AT,
        )
        revoked = replace(active, delegation=revoked_delegation)
        unknown = replace(active, worker_custody_state="unproven")
        completed = _terminal_snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            terminal_kind="completed",
        )
        failed = _terminal_snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            terminal_kind="failed",
            reason_code="worker_failed",
        )
        cancelled = _terminal_snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            terminal_kind="cancelled",
            reason_code="operator_cancelled",
        )

        cases = (
            (active, "running", "run_in_progress", "active_current"),
            (revoked, "running", "cancellation_in_progress", "active_current"),
            (completed, "completed", None, "terminated_proven"),
            (failed, "failed", "worker_failed", "terminated_proven"),
            (cancelled, "cancelled", "operator_cancelled", "terminated_proven"),
            (unknown, "outcome_unknown", "worker_custody_unproven", "unproven"),
        )
        for snapshot, classification, reason, custody in cases:
            with self.subTest(classification=classification, reason=reason):
                reader = _FixedSnapshotReader(snapshot)
                result = SequentialAgentRunInspector(reader).inspect(job_id=self.job.id)

                self.assertEqual(result.classification, classification)
                self.assertEqual(result.reason_code, reason)
                self.assertIsNotNone(result.record)
                assert result.record is not None
                self.assertEqual(result.record["job_id"], self.job.id)
                self.assertEqual(result.record["run_id"], self.run.id)
                self.assertEqual(result.record["worker_custody_state"], custody)
                self.assertEqual(result.record["memory_mode"], "disabled")
                self.assertEqual(result.record["move_count"], 0)
                self.assertEqual(result.record["move_page"]["items"], ())
                self.assertEqual(reader.read_count, 1)
                self.assertEqual(reader.effect_call_count, 0)

    def test_live_owner_snapshot_exposes_exact_pending_computer_approval(self) -> None:
        pending_id = _uuid("pending-computer-approval")
        live = replace(
            _snapshot(
                job=self.job,
                run=self.run,
                delegation=self.delegation,
                worker_custody_state="active_current",
            ),
            pending_computer_approval_id=pending_id,
            pending_computer_approval_state="prepared",
        )
        result = SequentialAgentRunInspector(_FixedSnapshotReader(live)).inspect(
            job_id=self.job.id,
        )

        self.assertEqual(result.classification, "running")
        self.assertEqual(result.reason_code, "run_in_progress")
        self.assertIsNotNone(result.record)
        assert result.record is not None
        self.assertEqual(result.record["pending_computer_approval_id"], pending_id)
        self.assertEqual(result.record["pending_computer_approval_state"], "prepared")

        malformed = replace(live, pending_computer_approval_state=None)
        invalid = SequentialAgentRunInspector(_FixedSnapshotReader(malformed)).inspect(
            job_id=self.job.id,
        )
        self.assertEqual(invalid.classification, "invalid")
        self.assertEqual(invalid.reason_code, "structural_invalid")
        self.assertIsNone(invalid.record)

        non_live_pending_snapshots = (
            replace(live, worker_custody_state="unproven"),
            replace(live, worker_custody_state="not_started_current"),
            replace(live, computer_effect_outcome_unknown=True),
            replace(live, role_effect_outcome_unknown=True),
            replace(live, commit_or_readback_unknown=True),
        )
        for snapshot in non_live_pending_snapshots:
            with self.subTest(snapshot=snapshot):
                invalid = SequentialAgentRunInspector(_FixedSnapshotReader(snapshot)).inspect(
                    job_id=self.job.id
                )
                self.assertEqual(invalid.classification, "invalid")
                self.assertEqual(invalid.reason_code, "structural_invalid")
                self.assertIsNone(invalid.record)

    def test_delegation_scope_drift_against_job_root_is_structurally_invalid(self) -> None:
        base = _snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            worker_custody_state="active_current",
        )
        current_origin = self.delegation.scope.payload["command_origin"]
        digest = "sha256:" + ("f" * 64)
        drifts = (
            (
                "command_origin",
                "local.http" if current_origin == "local.cli" else "local.cli",
            ),
            ("computer_binding_digest", digest),
            ("principal_digest", digest),
            ("policy_digest", digest),
            ("limits_digest", digest),
        )

        for field_name, drifted_value in drifts:
            with self.subTest(field_name=field_name):
                scope_payload = dict(self.delegation.scope.payload)
                self.assertNotEqual(scope_payload[field_name], drifted_value)
                scope_payload[field_name] = drifted_value
                scope = SequentialRunDelegationScope(scope_payload)
                delegation = replace(
                    self.delegation,
                    scope=scope,
                    delegation_scope_digest=scope.digest,
                )
                job = replace(
                    self.job,
                    payload={
                        **self.job.payload,
                        "delegation_scope_digest": scope.digest,
                    },
                )
                result = SequentialAgentRunInspector(
                    _FixedSnapshotReader(replace(base, job=job, delegation=delegation))
                ).inspect(job_id=job.id)

                self.assertEqual(result.classification, "invalid")
                self.assertEqual(result.reason_code, "structural_invalid")
                self.assertIsNone(result.record)

    def test_aggregate_inspection_preserves_wrapped_read_error_provenance(self) -> None:
        inspector = SequentialAgentRunInspector(
            SQLiteSequentialInspectionSnapshotReader(app_home=self.app_home)
        )

        def unavailable_read(*_args: Any, **_kwargs: Any) -> None:
            try:
                raise sqlite3.OperationalError("simulated missing delegation table")
            except sqlite3.Error as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation could not be read"
                ) from exc

        with patch.object(
            SQLiteSequentialRunDelegationStore,
            "get",
            side_effect=unavailable_read,
        ):
            unavailable = inspector.inspect(job_id=self.job.id)
        self.assertEqual(
            (
                unavailable.classification,
                unavailable.reason_code,
                unavailable.record,
            ),
            ("unavailable", "inspection_unavailable", None),
        )

        def structurally_invalid_read(*_args: Any, **_kwargs: Any) -> None:
            try:
                raise ValueError("simulated readable delegation corruption")
            except ValueError as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation row is contradictory"
                ) from exc

        with patch.object(
            SQLiteSequentialRunDelegationStore,
            "get",
            side_effect=structurally_invalid_read,
        ):
            invalid = inspector.inspect(job_id=self.job.id)
        self.assertEqual(
            (invalid.classification, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def test_one_thousand_move_prefix_is_inspected_in_bounded_pages(self) -> None:
        completed = _terminal_snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            terminal_kind="completed",
        )
        reader = _ThousandMoveReader(completed)
        inspector = SequentialAgentRunInspector(reader)

        first = inspector.inspect(job_id=self.job.id)
        last = inspector.inspect(job_id=self.job.id, after_sequence=744, page_limit=256)
        empty = inspector.inspect(job_id=self.job.id, after_sequence=1_000, page_limit=17)

        self.assertEqual(first.classification, "completed")
        assert first.record is not None
        first_page = first.record["move_page"]
        self.assertEqual(first.record["move_count"], 1_000)
        self.assertEqual(len(first_page["items"]), 256)
        self.assertEqual(first_page["items"][0]["sequence"], 1)
        self.assertEqual(first_page["items"][-1]["sequence"], 256)
        self.assertEqual(first_page["next_after_sequence"], 256)

        assert last.record is not None
        last_page = last.record["move_page"]
        self.assertEqual(len(last_page["items"]), 256)
        self.assertEqual(last_page["items"][0]["sequence"], 745)
        self.assertEqual(last_page["items"][-1]["sequence"], 1_000)
        self.assertIsNone(last_page["next_after_sequence"])

        assert empty.record is not None
        self.assertEqual(empty.record["move_page"]["items"], ())
        self.assertLessEqual(reader.maximum_materialized, 256)
        self.assertEqual(reader.effect_call_count, 0)

    def test_intent_only_computer_move_uses_computer_unknown_precedence(self) -> None:
        metadata = validate_sequential_agent_run_job_metadata(self.job.payload)
        computer = metadata["binding"]["computer_binding"]
        move = Move(
            id=_uuid("active-computer-move"),
            run_id=self.run.id,
            sequence=1,
            move_type=SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
            state=MoveState.RUNNING,
            payload={
                "schema_id": "agent.run.sequential.move_metadata.v1",
                "schema_version": 1,
                "invocation_id": metadata["invocation_id"],
                "agent_provider_id": metadata["agent_provider_id"],
                "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
                "execution_profile": metadata["execution_profile"],
                "binding_digest": metadata["binding_digest"],
                "authority_scope_schema_id": metadata["authority_scope_schema_id"],
                "authority_scope_digest": metadata["authority_scope_digest"],
                "delegation_id": metadata["delegation_id"],
                "delegation_scope_digest": metadata["delegation_scope_digest"],
                "delegation_revision_at_admission": 2,
                "move_role": "computer_execution",
                "role_binding_digest": sequential_computer_binding_digest(computer),
                "computer_provider_id": computer["provider_id"],
                "computer_provider_plugin_id": computer["provider_plugin_id"],
                "resource_reference": computer["resource_reference"],
                "allowance_ordinal": 1,
                "payload_persisted": False,
                "response_data_persisted": False,
            },
            created_at=_TERMINAL_AT,
            updated_at=_TERMINAL_AT,
        )
        evidence = SequentialMoveInspectionEvidence(
            move=move,
            selection_event_id=None,
            intent_event_id=_uuid("active-computer-intent"),
            started_event_id=None,
            terminal_event_id=None,
            trace_event_id=None,
            relation_id=None,
        )
        summary = SequentialMovePrefixSummary(
            observed_total=1,
            completed_prefix_count=0,
            failed_tail=None,
            active_move=evidence,
            items=(evidence,),
            next_after_sequence=None,
        )
        snapshot = _snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            worker_custody_state="unproven",
            moves=summary,
        )
        snapshot = replace(
            snapshot,
            resource_quarantined=True,
            computer_effect_outcome_unknown=True,
            role_effect_outcome_unknown=True,
        )

        result = SequentialAgentRunInspector(_FixedSnapshotReader(snapshot)).inspect(
            job_id=self.job.id,
            page_limit=1,
        )

        self.assertEqual(result.classification, "outcome_unknown")
        self.assertEqual(result.reason_code, "computer_effect_outcome_unknown")
        assert result.record is not None
        self.assertEqual(result.record["active_move_id"], move.id)
        self.assertTrue(result.record["resource_quarantined"])

        unrelated_quarantine = replace(
            _snapshot(
                job=self.job,
                run=self.run,
                delegation=self.delegation,
                worker_custody_state="active_current",
            ),
            resource_quarantined=True,
        )
        healthy = SequentialAgentRunInspector(_FixedSnapshotReader(unrelated_quarantine)).inspect(
            job_id=self.job.id
        )
        self.assertEqual(healthy.classification, "running")

    def test_invalid_page_bounds_reject_before_the_reader(self) -> None:
        reader = _FixedSnapshotReader(
            _snapshot(
                job=self.job,
                run=self.run,
                delegation=self.delegation,
                worker_custody_state="not_started_current",
            )
        )
        inspector = SequentialAgentRunInspector(reader)

        invalid_arguments: tuple[dict[str, Any], ...] = (
            {"after_sequence": -1},
            {"after_sequence": True},
            {"after_sequence": 1 << 63},
            {"page_limit": 0},
            {"page_limit": True},
            {"page_limit": 257},
        )
        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                inspector.inspect(job_id=self.job.id, **arguments)

        self.assertEqual(reader.read_count, 0)

    def test_malformed_and_duplicate_terminal_facts_return_null_invalid_record(self) -> None:
        completed = _terminal_snapshot(
            job=self.job,
            run=self.run,
            delegation=self.delegation,
            terminal_kind="completed",
        )
        assert completed.success_trace is not None
        malformed_trace = replace(completed.success_trace, actor_id="foreign.actor")
        one_move = _completed_model_evidence(
            sequence=1,
            job=self.job,
            run=self.run,
            delegation=self.delegation,
        )
        duplicate_move_fact = replace(
            one_move,
            terminal_event_id=one_move.started_event_id,
        )
        malformed_move_summary = SequentialMovePrefixSummary(
            observed_total=1,
            completed_prefix_count=1,
            failed_tail=None,
            active_move=None,
            items=(duplicate_move_fact,),
            next_after_sequence=None,
        )

        corruptions = (
            replace(completed, success_trace_count=2),
            replace(completed, success_trace=malformed_trace),
            replace(completed, moves=malformed_move_summary),
        )
        for snapshot in corruptions:
            with self.subTest(snapshot=snapshot):
                result = SequentialAgentRunInspector(_FixedSnapshotReader(snapshot)).inspect(
                    job_id=self.job.id,
                    page_limit=1,
                )

                self.assertEqual(result.classification, "invalid")
                self.assertEqual(result.reason_code, "structural_invalid")
                self.assertIsNone(result.record)
                self.assertEqual(
                    result.to_payload(),
                    {
                        "schema_id": "agent.run.sequential.inspection.v1",
                        "schema_version": 1,
                        "classification": "invalid",
                        "reason_code": "structural_invalid",
                        "record": None,
                    },
                )

    def test_fresh_process_inspection_is_read_only_and_never_invokes_effects(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-c", _FRESH_PROCESS_SCRIPT, str(self.app_home), self.job.id],
            cwd=REPOSITORY_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )

        payload = json.loads(completed.stdout)
        self.assertEqual(payload["classification"], "outcome_unknown")
        self.assertEqual(payload["reason_code"], "worker_custody_unproven")
        self.assertEqual(payload["worker_custody_state"], "unproven")
        self.assertEqual(payload["reader_type"], "SQLiteSequentialInspectionSnapshotReader")
        self.assertFalse(payload["has_effect_ports"])
        self.assertTrue(payload["database_unchanged"])


class SequentialAgentCanonicalQuarantineInspectionTests(
    _ComputerExecutionSQLiteFixtureMixin,
    unittest.TestCase,
):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        challenge = _prepared_challenge(
            980,
            physical_resource_lock_id="restart-inspection-shared-resource",
        )
        self.lock_id = challenge.physical_resource_lock_id
        self.app_home = initialized_home(self._temporary_directory.name)
        with select_core_storage(self.app_home) as selected:
            initialized = _initialize(
                self.app_home,
                binding=_binding_with_physical_lock(self.lock_id),
                storage_provider=selected.conversation_storage(),
            )
            self.assertEqual(initialized.state, "initialized")
            assert initialized.custody is not None
            self.job = initialized.custody.claim_for_worker_launch().job

        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)
        approved = self._approve(
            self._prepare(challenge),
            now=ONE_MINUTE_LATER,
        )
        _, _, self.operation, _ = self._record_intent(
            approved,
            authority_id=_computer_uuid(980_001),
            operation_id=_computer_uuid(980_002),
            recorded_at=ONE_MINUTE_LATER,
        )

    def tearDown(self) -> None:
        self.connection.close()
        self._temporary_directory.cleanup()

    def test_aggregate_inspection_uses_canonical_intent_after_projection_loss(
        self,
    ) -> None:
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute(
            "DELETE FROM computer_execution_operations WHERE operation_id = ?",
            (self.operation.operation_id,),
        )
        self.connection.execute(
            """
            DELETE FROM computer_execution_physical_resource_reservations
            WHERE physical_resource_lock_id = ?
            """,
            (self.lock_id,),
        )
        self.connection.execute("PRAGMA foreign_keys = ON")

        snapshot = self._read_snapshot()

        self.assertTrue(snapshot.resource_quarantined)

    def test_aggregate_inspection_uses_canonical_intent_after_projection_corruption(
        self,
    ) -> None:
        moved_lock = "sha256:" + ("9" * 64)
        self.assertNotEqual(moved_lock, self.lock_id)
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET physical_resource_lock_id = ?
            WHERE operation_id = ?
            """,
            (moved_lock, self.operation.operation_id),
        )
        self.connection.execute(
            """
            UPDATE computer_execution_physical_resource_reservations
            SET physical_resource_lock_id = ?
            WHERE physical_resource_lock_id = ?
            """,
            (moved_lock, self.lock_id),
        )

        snapshot = self._read_snapshot()

        self.assertTrue(snapshot.resource_quarantined)

    def _read_snapshot(self) -> SequentialInspectionSnapshot:
        snapshot = SQLiteSequentialInspectionSnapshotReader(
            app_home=self.app_home,
        ).read_sequential_inspection_snapshot(
            job_id=self.job.id,
            after_sequence=0,
            page_limit=256,
        )
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        return snapshot


class _FixedSnapshotReader:
    def __init__(self, snapshot: SequentialInspectionSnapshot) -> None:
        self.snapshot = snapshot
        self.read_count = 0
        self.effect_call_count = 0

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot:
        self.read_count += 1
        if job_id != self.snapshot.job.id:
            raise AssertionError("reader received a foreign Job id")
        if after_sequence != 0:
            raise AssertionError("fixed reader received an unexpected page cursor")
        if len(self.snapshot.moves.items) > page_limit:
            raise AssertionError("fixed reader would exceed the requested bound")
        return self.snapshot

    def invoke_provider(self, **_values: Any) -> None:
        self.effect_call_count += 1
        raise AssertionError("inspection must never invoke a provider")

    launch_worker = invoke_provider
    observe_memory = invoke_provider


class _ThousandMoveReader(_FixedSnapshotReader):
    _TOTAL = 1_000

    def __init__(self, terminal_snapshot: SequentialInspectionSnapshot) -> None:
        super().__init__(terminal_snapshot)
        self.maximum_materialized = 0

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot:
        self.read_count += 1
        if job_id != self.snapshot.job.id:
            raise AssertionError("reader received a foreign Job id")
        stop = min(self._TOTAL, after_sequence + page_limit)
        items = tuple(
            _completed_model_evidence(
                sequence=sequence,
                job=self.snapshot.job,
                run=self.snapshot.run,
                delegation=self.snapshot.delegation,
            )
            for sequence in range(after_sequence + 1, stop + 1)
        )
        self.maximum_materialized = max(self.maximum_materialized, len(items))
        next_after = items[-1].move.sequence if items and stop < self._TOTAL else None
        return replace(
            self.snapshot,
            moves=SequentialMovePrefixSummary(
                observed_total=self._TOTAL,
                completed_prefix_count=self._TOTAL,
                failed_tail=None,
                active_move=None,
                items=items,
                next_after_sequence=next_after,
            ),
        )


def _binding_with_physical_lock(
    physical_resource_lock_id: str,
) -> SequentialAgentRunBinding:
    payload = dict(_binding().payload)
    computer_binding = dict(payload["computer_binding"])
    computer_binding["physical_resource_lock_id"] = physical_resource_lock_id
    payload["computer_binding"] = computer_binding
    return SequentialAgentRunBinding(payload)


def _snapshot(
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    worker_custody_state: str,
    moves: SequentialMovePrefixSummary | None = None,
    success_trace: Event | None = None,
    terminal_closure: Event | None = None,
) -> SequentialInspectionSnapshot:
    return SequentialInspectionSnapshot(
        job=job,
        run=run,
        delegation=delegation,
        moves=moves or _empty_moves(),
        success_trace=success_trace,
        terminal_closure=terminal_closure,
        success_trace_count=int(success_trace is not None),
        terminal_closure_count=int(terminal_closure is not None),
        worker_custody_state=worker_custody_state,
        observation_lane_state="disabled",
        observation_fact_count=0,
        resource_quarantined=False,
    )


def _terminal_snapshot(
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    terminal_kind: str,
    reason_code: str | None = None,
) -> SequentialInspectionSnapshot:
    metadata = validate_sequential_agent_run_job_metadata(job.payload)
    terminal_job_state = {
        "completed": JobState.COMPLETED,
        "failed": JobState.FAILED,
        "cancelled": JobState.CANCELLED,
    }[terminal_kind]
    terminal_run_state = {
        "completed": RunState.COMPLETED,
        "failed": RunState.FAILED,
        "cancelled": RunState.CANCELLED,
    }[terminal_kind]
    terminal_reason = {
        "completed": SequentialRunDelegationTerminalReason.RUN_COMPLETED,
        "failed": SequentialRunDelegationTerminalReason.RUN_FAILED,
        "cancelled": SequentialRunDelegationTerminalReason.RUN_CANCELLED,
    }[terminal_kind]
    pre_close = delegation
    if terminal_kind == "cancelled":
        pre_close = revoke_sequential_run_delegation(
            pre_close,
            transitioned_at=_REVOKED_AT,
        )
    closed = close_sequential_run_delegation(
        pre_close,
        terminal_reason=terminal_reason,
        transitioned_at=_TERMINAL_AT,
    )
    terminal_job = replace(job, state=terminal_job_state, updated_at=_TERMINAL_AT)
    terminal_run = replace(run, state=terminal_run_state, updated_at=_TERMINAL_AT)
    if terminal_kind == "completed":
        success = Event(
            sequence=1,
            id=_uuid("outer-success"),
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=metadata["initiator"]["actor_id"],
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=_success_trace_payload(metadata),
            created_at=_TERMINAL_AT,
        )
        closure = None
    else:
        success = None
        closure = Event(
            sequence=1,
            id=_uuid(f"{terminal_kind}-closure"),
            event_type=(
                SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE
                if terminal_kind == "failed"
                else SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE
            ),
            actor_id=metadata["agent_provider_plugin_id"],
            source=SEQUENTIAL_RUNTIME_EVENT_SOURCE,
            payload=_closure_payload(
                metadata=metadata,
                job_id=job.id,
                run_id=run.id,
                delegation=pre_close,
                snapshot=_EMPTY_LIFECYCLE,
                terminal_kind=terminal_kind,
                reason_code=reason_code or "worker_failed",
                recorded_at=_TERMINAL_AT,
            ),
            created_at=_TERMINAL_AT,
        )
    return _snapshot(
        job=terminal_job,
        run=terminal_run,
        delegation=closed,
        worker_custody_state="terminated_proven",
        success_trace=success,
        terminal_closure=closure,
    )


def _empty_moves() -> SequentialMovePrefixSummary:
    return SequentialMovePrefixSummary(
        observed_total=0,
        completed_prefix_count=0,
        failed_tail=None,
        active_move=None,
        items=(),
        next_after_sequence=None,
    )


def _completed_model_evidence(
    *,
    sequence: int,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
) -> SequentialMoveInspectionEvidence:
    metadata = validate_sequential_agent_run_job_metadata(job.payload)
    binding = metadata["binding"]
    move = Move(
        id=_uuid(f"move-{sequence}"),
        run_id=run.id,
        sequence=sequence,
        move_type=SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
        state=MoveState.COMPLETED,
        payload={
            "schema_id": "agent.run.sequential.move_metadata.v1",
            "schema_version": 1,
            "invocation_id": metadata["invocation_id"],
            "agent_provider_id": metadata["agent_provider_id"],
            "agent_provider_plugin_id": metadata["agent_provider_plugin_id"],
            "execution_profile": metadata["execution_profile"],
            "binding_digest": metadata["binding_digest"],
            "authority_scope_schema_id": metadata["authority_scope_schema_id"],
            "authority_scope_digest": metadata["authority_scope_digest"],
            "delegation_id": metadata["delegation_id"],
            "delegation_scope_digest": metadata["delegation_scope_digest"],
            "delegation_revision_at_admission": 1,
            "move_role": "model_inference",
            "role_binding_digest": metadata["binding_digest"],
            "model_provider_id": binding["model_provider_id"],
            "model_provider_plugin_id": binding["model_provider_plugin_id"],
            "model_id": binding["model_id"],
            "model_authority_scope_digest": binding["model_authority_scope_digest"],
            "payload_persisted": False,
            "response_data_persisted": False,
        },
        created_at=_TERMINAL_AT,
        updated_at=_TERMINAL_AT,
    )
    return SequentialMoveInspectionEvidence(
        move=move,
        selection_event_id=_uuid(f"move-{sequence}-selection"),
        intent_event_id=_uuid(f"move-{sequence}-intent"),
        started_event_id=_uuid(f"move-{sequence}-started"),
        terminal_event_id=_uuid(f"move-{sequence}-terminal"),
        trace_event_id=_uuid(f"move-{sequence}-trace"),
        relation_id=_uuid(f"move-{sequence}-relation"),
    )


def _uuid(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"branespace.restart-inspection:{label}"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fresh_process_probe(app_home: Path, job_id: str) -> dict[str, Any]:
    reader = SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
    path = database_path(app_home)
    before = _sha256(path)
    result = SequentialAgentRunInspector(reader).inspect(job_id=job_id)
    after = _sha256(path)
    assert result.record is not None
    return {
        "classification": result.classification,
        "reason_code": result.reason_code,
        "worker_custody_state": result.record["worker_custody_state"],
        "reader_type": type(reader).__name__,
        "has_effect_ports": any(
            hasattr(reader, name) for name in ("invoke_provider", "launch_worker", "observe_memory")
        ),
        "database_unchanged": before == after,
    }


_FRESH_PROCESS_SCRIPT = """
import json
import sys
from pathlib import Path

from tests.system.agents.runs.runtime.test_restart_inspection import (
    _fresh_process_probe,
)

print(json.dumps(_fresh_process_probe(Path(sys.argv[1]), sys.argv[2]), sort_keys=True))
"""


if __name__ == "__main__":
    unittest.main()
