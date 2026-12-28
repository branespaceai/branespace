from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core.profile_inspection import (
    AgentRunInspectionDispatchReason,
    AgentRunInspectionProfileKind,
    inspect_agent_run_by_profile,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding,
    _initialize,
)
from tests.support.agents.runs.invocation_fixtures import invoked_caller
from tests.support.plugins.lifecycle import initialized_home
from tests.support.substrate.home import sqlite_storage_provider


class ProfileAwareAgentRunInspectionTests(unittest.TestCase):
    def test_legacy_profile_preserves_existing_inspection_result(self) -> None:
        with invoked_caller() as (home, invocation):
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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
