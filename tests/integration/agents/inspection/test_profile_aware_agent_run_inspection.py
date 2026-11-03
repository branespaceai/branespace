from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import profile_inspection as profile_dispatch
from branespace.app.services.agents.runs.core.lifecycle import (
    initialize_memory_aware_agent_run_lifecycle,
)
from branespace.app.services.agents.runs.core.profile_inspection import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    inspect_agent_run_by_profile,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.launch_failure import (
    terminalize_sequential_agent_worker_launch_failure,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.prelaunch import (
    capture_sequential_agent_prelaunch_failure_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _currentness_harness,
)
from tests.integration.agents.runs.sequential.execution.test_launch_failure_terminalization import (
    _proven_launch_cleanup,
    _ready_runtime_currentness,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.runs.bindings import _profile as _memory_aware_profile
from tests.support.plugins.lifecycle import initialized_home
from tests.support.substrate.home import sqlite_storage_provider
from tests.system.agents.runs.runtime.test_inspection import (
    _invoke as _invoke_legacy,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class ProfileAwareAgentRunInspectionTests(unittest.TestCase):
    def test_historical_conversation_jobs_remain_metadata_inspectable(self) -> None:
        profiles = (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            for profile in profiles:
                with closing(connect_existing_database(database_path(home))) as connection:
                    job = SQLiteRuntimeStore(connection).create_job(
                        job_type=AGENT_RUN_JOB_TYPE,
                        payload=agent_run_job_metadata_payload_for_initiator(
                            agent_run_invocation_id=str(uuid4()),
                            initiator=AgentRunInitiator.for_local_operator(
                                command_origin="local.http"
                            ),
                            agent_provider_id="ai.example.agent.default",
                            agent_provider_plugin_id="ai.example.agent",
                            execution_profile=profile,
                            binding_digest="sha256:" + ("1" * 64),
                            agent_authority_scope_digest="sha256:" + ("2" * 64),
                        ),
                    )
                path = database_path(home)
                before = _sha256(path)

                dispatched = inspect_agent_run_by_profile(
                    home, job.id, storage_provider=sqlite_storage_provider(home)
                )

                self.assertEqual(_sha256(path), before)
                self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.LEGACY)
                self.assertEqual(dispatched.execution_profile, profile)
                self.assertIsNone(dispatched.reason_code)
                self.assertIsNotNone(dispatched.legacy_inspection)
                self.assertIsNone(dispatched.sequential_inspection)

    def test_legacy_profile_preserves_existing_inspection_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, invocation = _invoke_legacy(Path(tmpdir), behavior="success")
            dispatched = inspect_agent_run_by_profile(
                home,
                invocation.job_id,
                storage_provider=sqlite_storage_provider(home),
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
                storage_provider=sqlite_storage_provider(home),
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(Path(tmpdir))
            selected = resources.enter_context(select_core_storage(app_home))
            initialized = _initialize(
                app_home, binding=_binding(), storage_provider=selected.conversation_storage()
            )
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
                storage_provider=sqlite_storage_provider(harness.app_home),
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

    def test_corrupt_sequential_metadata_routes_to_exact_invalid_envelope(self) -> None:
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
            path = database_path(home)
            before = _sha256(path)

            with patch(
                "branespace.app.services.agents.runs.core.profile_inspection.inspect_agent_run"
            ) as legacy_inspector:
                dispatched = inspect_agent_run_by_profile(
                    home, job.id, storage_provider=sqlite_storage_provider(home)
                )
            after = _sha256(path)

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.SEQUENTIAL)
        self.assertEqual(
            dispatched.execution_profile,
            AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        )
        self.assertIsNone(dispatched.reason_code)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsInstance(dispatched.sequential_inspection, SequentialAgentRunInspection)
        assert dispatched.sequential_inspection is not None
        self.assertEqual(dispatched.sequential_inspection.classification, "invalid")
        self.assertEqual(dispatched.sequential_inspection.reason_code, "structural_invalid")
        self.assertIsNone(dispatched.sequential_inspection.record)
        self.assertNotIn(private_value, repr(dispatched))
        self.assertNotIn(private_value, repr(dispatched.sequential_inspection.to_payload()))
        self.assertEqual(before, after)
        legacy_inspector.assert_not_called()

    def test_discriminator_reads_job_once_before_selecting_sequential_inspector(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(Path(tmpdir))
            selected = resources.enter_context(select_core_storage(app_home))
            initialized = _initialize(
                app_home, binding=_binding(), storage_provider=selected.conversation_storage()
            )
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
                    "branespace.app.services.agents.runs.core.profile_inspection."
                    "SequentialAgentRunInspector.inspect",
                    return_value=unavailable,
                ) as inspector,
            ):
                dispatched = inspect_agent_run_by_profile(
                    app_home, job_id, storage_provider=sqlite_storage_provider(app_home)
                )

        self.assertEqual(reads, [job_id])
        inspector.assert_called_once_with(
            job_id=job_id,
            after_sequence=0,
            page_limit=256,
        )
        self.assertIs(dispatched.sequential_inspection, unavailable)

    def test_malformed_durable_sequential_job_id_is_closed_invalid(self) -> None:
        malformed_job_id = "durable-sequential-job-id-is-not-a-uuid"
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(Path(tmpdir))
            selected = resources.enter_context(select_core_storage(app_home))
            initialized = _initialize(
                app_home, binding=_binding(), storage_provider=selected.conversation_storage()
            )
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
                "branespace.app.services.agents.runs.core.profile_inspection."
                "SequentialAgentRunInspector.inspect"
            ) as sequential_inspector:
                dispatched = inspect_agent_run_by_profile(
                    app_home, malformed_job_id, storage_provider=sqlite_storage_provider(app_home)
                )

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.INVALID)
        self.assertIs(
            dispatched.reason_code,
            AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNone(dispatched.sequential_inspection)
        sequential_inspector.assert_not_called()

    def test_paging_bounds_reject_before_storage_session(self) -> None:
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
            provider = Mock()
            for bounds in invalid_bounds:
                with (
                    self.subTest(bounds=bounds),
                    self.assertRaises(ValueError),
                ):
                    inspect_agent_run_by_profile(
                        home, "job-id", storage_provider=provider, **bounds
                    )
                provider.session.assert_not_called()

    def test_missing_job_in_existing_database_preserves_legacy_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            missing_job_id = str(uuid4())
            path = database_path(home)
            self.assertTrue(path.is_file())
            before = _sha256(path)
            dispatched = inspect_agent_run_by_profile(
                home, missing_job_id, storage_provider=sqlite_storage_provider(home)
            )
            after = _sha256(path)

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.LEGACY)
        self.assertIsNone(dispatched.reason_code)
        self.assertEqual(dispatched.job_id, missing_job_id)
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNotNone(dispatched.legacy_inspection)
        assert dispatched.legacy_inspection is not None
        self.assertEqual(dispatched.legacy_inspection.inspection_state, "invalid")
        self.assertEqual(
            dispatched.legacy_inspection.inspection_reason,
            "agent_lifecycle_invalid",
        )
        self.assertIsNone(dispatched.legacy_inspection.agent_run_invocation_id)
        self.assertIsNone(dispatched.legacy_inspection.run_id)
        self.assertIsNone(dispatched.legacy_inspection.move_id)
        self.assertIsNone(dispatched.sequential_inspection)
        self.assertEqual(before, after)

    def test_job_appearance_during_legacy_missing_fallback_is_closed_invalid(self) -> None:
        private_value = "PRIVATE-RACED-SEQUENTIAL-JOB"
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            job_id = str(uuid4())
            production_legacy_inspector = profile_dispatch.inspect_agent_run

            def insert_sequential_job_then_inspect(
                requested_home: Path,
                requested_job_id: str,
                **kwargs,
            ):
                with closing(
                    connect_existing_database(database_path(requested_home))
                ) as connection:
                    connection.execute(
                        """
                        INSERT INTO jobs (id, job_type, state, payload_json)
                        VALUES (?, ?, 'queued', ?)
                        """,
                        (
                            requested_job_id,
                            AGENT_RUN_JOB_TYPE,
                            json.dumps(
                                {
                                    "execution_profile": (
                                        AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
                                    ),
                                    "private_value": private_value,
                                },
                                ensure_ascii=True,
                                allow_nan=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                        ),
                    )
                return production_legacy_inspector(requested_home, requested_job_id, **kwargs)

            with patch.object(
                profile_dispatch,
                "inspect_agent_run",
                side_effect=insert_sequential_job_then_inspect,
            ):
                dispatched = inspect_agent_run_by_profile(
                    home, job_id, storage_provider=sqlite_storage_provider(home)
                )

        self.assertIs(dispatched.profile_kind, AgentRunInspectionProfileKind.INVALID)
        self.assertIs(
            dispatched.reason_code,
            AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )
        self.assertIsNone(dispatched.execution_profile)
        self.assertIsNone(dispatched.legacy_inspection)
        self.assertIsNone(dispatched.sequential_inspection)
        self.assertNotIn(private_value, repr(dispatched))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_FRESH_PROCESS_SCRIPT = """
import json
import sys
from pathlib import Path

from branespace.app.services.agents.runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.substrate.home import sqlite_storage_provider

dispatched = inspect_agent_run_by_profile(
    Path(sys.argv[1]),
    sys.argv[2],
    storage_provider=sqlite_storage_provider(Path(sys.argv[1])),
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
