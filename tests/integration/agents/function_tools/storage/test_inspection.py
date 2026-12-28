"""Fresh inspection proves actual selected-worker closure without runtime custody."""

import os
import unittest
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_terminal import SelectedTerminalContract


class SelectedInspectionContract(SelectedHostFixture):
    consume = SelectedLaunchContract.consume
    launch = SelectedLaunchContract.launch
    run_terminal = SelectedTerminalContract.run_terminal

    def read(self, job_id, **values):
        return inspect_function_tool_run(
            home=self.home, job_id=job_id, storage_provider=self.reopen(), **values
        )

    def test_absent_job_returns_no_projection(self):
        self.assertIsNone(self.read(str(uuid4())))
        self.assertEqual(self.source.requests(), [])


class SQLiteInspectionTests(SelectedInspectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInspectionTests(SelectedInspectionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_unclaimed_recall_fact_invalidates_fresh_terminal_proof(self):
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        )
        from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME

        result = self.launch()
        with self.reopen().session() as storage, storage.transaction():
            job = storage.runtime.get_job(result.job_id)
            storage.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source="fixture.unclaimed",
                actor_id=None,
                payload={
                    "parent_operation_id": job.payload["invocation_id"],
                    "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
                },
            )
        inspected = self.read(result.job_id)
        self.assertEqual(inspected["classification"], "structural_invalid")
        self.assertIsNone(inspected["record"])
