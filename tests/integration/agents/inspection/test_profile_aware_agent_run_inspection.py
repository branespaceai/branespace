from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.core.lifecycle import (
    initialize_memory_aware_agent_run_lifecycle,
)
from branespace.app.services.agent_runs.core.profile_inspection import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    inspect_agent_run_by_profile,
)
from branespace.app.services.agent_runs.sequential.currentness_prelaunch import (
    capture_sequential_agent_prelaunch_failure_currentness_custody,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspection,
)
from branespace.app.services.agent_runs.sequential.launch_failure_terminalization import (
    terminalize_sequential_agent_worker_launch_failure,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from tests.integration.agents.runs.test_sequential_agent_currentness import (
    _currentness_harness,
)
from tests.integration.agents.runs.test_sequential_agent_launch_failure_terminalization import (
    _proven_launch_cleanup,
    _ready_runtime_currentness,
)
from tests.integration.agents.runs.test_sequential_agent_session_initialization import (
    _binding,
    _initialize,
    _initialized_home,
)
from tests.support.agents.run_bindings import _profile as _memory_aware_profile
from tests.support.plugins.lifecycle import initialized_home
from tests.system.agents.runs.test_agent_run_inspection import (
    _invoke as _invoke_legacy,
)
from tools.repository_paths import REPOSITORY_ROOT


class ProfileAwareAgentRunInspectionTests(unittest.TestCase):
    def test_legacy_profile_preserves_existing_inspection_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, invocation = _invoke_legacy(Path(tmpdir), behavior="success")
            dispatched = inspect_agent_run_by_profile(
                home,
                invocation.job_id,
                after_sequence=7,
                page_limit=1,
            )

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.LEGACY)
        self.assertEqual(
            dispatched.execution_profile,
            "agent.run.single_move.model_only.v1",
        )
        self.assertIsNone(dispatched.reason_code)
        self.assertIsNone(dispatched.sequential_inspection)
        self.assertIsNotNone(dispatched.legacy_inspection)
        assert dispatched.legacy_inspection is not None
        self.assertEqual(dispatched.legacy_inspection.inspection_state, "completed")
        self.assertEqual(dispatched.legacy_inspection.job_id, invocation.job_id)
        self.assertEqual(dispatched.legacy_inspection.run_id, invocation.run_id)
        self.assertEqual(dispatched.legacy_inspection.move_id, invocation.move_id)

    def test_memory_aware_profile_routes_through_legacy_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            binding, authority = _memory_aware_profile()
            initialized = initialize_memory_aware_agent_run_lifecycle(
                app_home=home,
                agent_run_invocation_id=str(uuid4()),
                initiator=AgentRunInitiator.for_plugin("ai.example.caller"),
                binding=binding,
                authority_scope=authority,
            )
            self.assertEqual(initialized.state, "initialized")
            assert initialized.lifecycle is not None

            dispatched = inspect_agent_run_by_profile(
                home,
                initialized.lifecycle.job_id,
            )

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.LEGACY)
        self.assertEqual(
            dispatched.execution_profile,
            "agent.run.single_move.memory_aware.v1",
        )
        self.assertIsNone(dispatched.sequential_inspection)
        self.assertIsNotNone(dispatched.legacy_inspection)
        assert dispatched.legacy_inspection is not None
        self.assertEqual(dispatched.legacy_inspection.inspection_state, "interrupted")
        self.assertEqual(
            dispatched.legacy_inspection.job_id,
            initialized.lifecycle.job_id,
        )

    def test_fresh_process_running_sequential_job_is_metadata_only_and_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            initialized = _initialize(app_home, binding=_binding())
            self.assertEqual(initialized.state, "initialized")
            assert initialized.custody is not None
            job_id = initialized.custody.claim_for_worker_launch().job.id
            path = database_path(app_home)
            before = _sha256(path)

            completed = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    _FRESH_PROCESS_SCRIPT,
                    str(app_home),
                    job_id,
                ],
                cwd=REPOSITORY_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            after = _sha256(path)

        payload = json.loads(completed.stdout)
        self.assertEqual(payload["profile_kind"], "sequential")
        self.assertEqual(
            payload["execution_profile"],
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )
        self.assertEqual(payload["classification"], "outcome_unknown")
        self.assertEqual(payload["reason_code"], "worker_custody_unproven")
        self.assertEqual(payload["worker_custody_state"], "unproven")
        self.assertEqual(payload["page_limit"], 17)
        self.assertEqual(payload["items"], [])
        self.assertEqual(before, after)

    def test_terminal_sequential_job_routes_to_existing_snapshot_inspector(self) -> None:
        with _currentness_harness() as harness, _ready_runtime_currentness():
            custody = capture_sequential_agent_prelaunch_failure_currentness_custody(
                app_home=harness.app_home,
                plugin_source_roots=(harness.source_root,),
                mounted_runtime=harness.mounted_runtime,
                runtime_scope=harness.runtime_scope,
                mounted_host_generation_id=harness.custody.host_generation_id,
                session=harness.claim,
                worker_recipe=harness.worker_recipe,
                model_child=harness.model_child,
                memory_currentness=None,
                fixture_computer_currentness=harness.computer_proof,
            )
            result = terminalize_sequential_agent_worker_launch_failure(
                app_home=harness.app_home,
                claim=harness.claim,
                recipe=harness.worker_recipe,
                cleanup_evidence=_proven_launch_cleanup(harness),
                currentness=custody,
                recorded_at="2026-08-01T12:00:03Z",
            )
            self.assertEqual(result.state, "failed")
            path = database_path(harness.app_home)
            before = _sha256(path)

            dispatched = inspect_agent_run_by_profile(
                harness.app_home,
                harness.claim.job.id,
                page_limit=1,
            )
            after = _sha256(path)

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.SEQUENTIAL)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNotNone(dispatched.sequential_inspection)
        assert dispatched.sequential_inspection is not None
        self.assertEqual(dispatched.sequential_inspection.classification, "failed")
        self.assertEqual(dispatched.sequential_inspection.reason_code, "worker_launch_failed")
        self.assertEqual(before, after)

    def test_corrupt_or_unknown_profile_returns_no_partial_data(self) -> None:
        private_value = "PRIVATE-PROFILE-SENTINEL"
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            with closing(connect_existing_database(database_path(home))) as connection:
                job = SQLiteRuntimeStore(connection).create_job(
                    job_type=AGENT_RUN_JOB_TYPE,
                    payload={
                        "execution_profile": (AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE),
                        "private_value": private_value,
                    },
                )

            with (
                patch(
                    "branespace.app.services.agent_runs.core.profile_inspection.inspect_agent_run"
                ) as legacy_inspector,
                patch(
                    "branespace.app.services.agent_runs.core.profile_inspection."
                    "SequentialAgentRunInspector.inspect"
                ) as sequential_inspector,
            ):
                dispatched = inspect_agent_run_by_profile(home, job.id)

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.INVALID)
        self.assertIs(
            dispatched.reason_code,
            AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNone(dispatched.sequential_inspection)
        self.assertNotIn(private_value, repr(dispatched))
        legacy_inspector.assert_not_called()
        sequential_inspector.assert_not_called()

    def test_discriminator_reads_job_once_before_selecting_sequential_inspector(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            initialized = _initialize(app_home, binding=_binding())
            self.assertEqual(initialized.state, "initialized")
            assert initialized.custody is not None
            job_id = initialized.custody.claim_for_worker_launch().job.id
            original_get_job = SQLiteRuntimeStore.get_job
            reads: list[str] = []

            def counted_get_job(store: SQLiteRuntimeStore, requested_job_id: str):
                reads.append(requested_job_id)
                return original_get_job(store, requested_job_id)

            unavailable = SequentialAgentRunInspection(
                classification="unavailable",
                reason_code="inspection_unavailable",
                record=None,
            )
            with (
                patch.object(SQLiteRuntimeStore, "get_job", new=counted_get_job),
                patch(
                    "branespace.app.services.agent_runs.core.profile_inspection."
                    "SequentialAgentRunInspector.inspect",
                    return_value=unavailable,
                ) as inspector,
            ):
                dispatched = inspect_agent_run_by_profile(app_home, job_id)

        self.assertEqual(reads, [job_id])
        inspector.assert_called_once_with(
            job_id=job_id,
            after_sequence=0,
            page_limit=256,
        )
        self.assertIs(dispatched.sequential_inspection, unavailable)

    def test_malformed_durable_sequential_job_id_is_closed_invalid(self) -> None:
        malformed_job_id = "durable-sequential-job-id-is-not-a-uuid"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = _initialized_home(Path(tmpdir))
            initialized = _initialize(app_home, binding=_binding())
            self.assertEqual(initialized.state, "initialized")
            assert initialized.custody is not None
            canonical_job_id = initialized.custody.claim_for_worker_launch().job.id
            with closing(connect_existing_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO jobs (id, job_type, state, payload_json, created_at, updated_at)
                    SELECT ?, job_type, state, payload_json, created_at, updated_at
                    FROM jobs
                    WHERE id = ?
                    """,
                    (malformed_job_id, canonical_job_id),
                )

            with patch(
                "branespace.app.services.agent_runs.core.profile_inspection."
                "SequentialAgentRunInspector.inspect"
            ) as sequential_inspector:
                dispatched = inspect_agent_run_by_profile(app_home, malformed_job_id)

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.INVALID)
        self.assertIs(
            dispatched.reason_code,
            AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNone(dispatched.sequential_inspection)
        sequential_inspector.assert_not_called()

    def test_paging_bounds_reject_before_database_inspection(self) -> None:
        invalid_bounds = (
            {"after_sequence": True},
            {"after_sequence": -1},
            {"after_sequence": 1 << 63},
            {"page_limit": False},
            {"page_limit": 0},
            {"page_limit": 257},
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "missing"
            for bounds in invalid_bounds:
                with (
                    self.subTest(bounds=bounds),
                    patch(
                        "branespace.app.services.agent_runs.core.profile_inspection."
                        "inspect_database"
                    ) as inspect_db,
                    self.assertRaises(ValueError),
                ):
                    inspect_agent_run_by_profile(home, "job-id", **bounds)
                inspect_db.assert_not_called()

    def test_missing_job_is_sanitized_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            dispatched = inspect_agent_run_by_profile(home, "missing-job")

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.UNAVAILABLE)
        self.assertIs(dispatched.reason_code, AgentRunInspectionDispatchReason.JOB_NOT_FOUND)
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNone(dispatched.sequential_inspection)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_FRESH_PROCESS_SCRIPT = """
import json
import sys
from pathlib import Path

from branespace.app.services.agent_runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.kernel.domain.substrate.json_values import to_json_compatible

dispatched = inspect_agent_run_by_profile(
    Path(sys.argv[1]),
    sys.argv[2],
    page_limit=17,
)
inspection = dispatched.sequential_inspection
if inspection is None or inspection.record is None:
    raise AssertionError("sequential inspection record is unavailable")
payload = to_json_compatible(inspection.to_payload())
print(json.dumps({
    "profile_kind": dispatched.profile_kind.value,
    "execution_profile": dispatched.execution_profile,
    "classification": payload["classification"],
    "reason_code": payload["reason_code"],
    "worker_custody_state": payload["record"]["worker_custody_state"],
    "page_limit": payload["record"]["move_page"]["page_limit"],
    "items": payload["record"]["move_page"]["items"],
}, sort_keys=True))
"""


if __name__ == "__main__":
    unittest.main()
