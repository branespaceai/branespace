"""Canonical Job metadata is the sole immutable per-Run model budget."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.agent_run_policy import SQLiteAgentRunPolicyStore
from branespace.data_layer.sqlite.governance.agent_run_policy.run_captures import (
    AgentRunPolicyCaptureError,
    read_captured_agent_run_policy,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_implicit_initial_owner as initial_fixture,
)
from tests.unit.agents.runs.test_sequential_job_metadata_single_binding_validation import (
    _metadata,
)


class AgentRunPolicyCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = TemporaryDirectory()
        cls.template_home = Path(cls.template.name)
        initialize_database(cls.template_home)

    @classmethod
    def tearDownClass(cls):
        cls.template.cleanup()

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        database_path(self.home).parent.mkdir()
        shutil.copyfile(database_path(self.template_home), database_path(self.home))
        self.connection = connect_existing_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.events = SQLiteEventStore(self.connection)
        self.store = SQLiteRuntimeStore(self.connection)
        self.runtime = RuntimeService(
            runtime=self.store,
            events=self.events,
            transactions=SQLiteUnitOfWork(self.connection),
        )

    def create(self, *, capture=None, source=None):
        payload = _metadata(function_session_binding())
        if capture is not None:
            payload["agent_run_policy"] = capture
        original = self.events.append

        def append(**kwargs):
            if source is not None:
                kwargs["source"] = source
            return original(**kwargs)

        with patch.object(self.events, "append", side_effect=append):
            job = self.runtime.create_job(
                job_type=SEQUENTIAL_AGENT_RUN_JOB_TYPE, payload=payload, actor_id="fixture"
            )
            run = self.runtime.create_run(job_id=job.id, actor_id="fixture")
        return job, run

    def test_canonical_snapshot_survives_later_policy_changes_without_rewriting_history(self):
        policies = SQLiteAgentRunPolicyStore(self.connection)
        snapshot = policies.replace_policy(expected_revision=None, policy=AgentRunPolicy(50))
        job, run = self.create(capture=snapshot.value())
        policies.replace_policy(expected_revision=snapshot.revision, policy=AgentRunPolicy(4))
        before = self.events.list_events()
        self.assertEqual(
            read_captured_agent_run_policy(self.connection, run_id=run.id, require_capture=True),
            snapshot,
        )
        self.assertEqual(self.store.get_job(job.id).payload["agent_run_policy"], snapshot.value())
        self.assertEqual(self.events.list_events(), before)

    def test_historical_absence_is_33_but_cannot_start_a_new_live_execution(self):
        _, run = self.create()
        SQLiteAgentRunPolicyStore(self.connection).replace_policy(
            expected_revision=None, policy=AgentRunPolicy(100)
        )
        before = self.events.list_events()
        with patch.object(AgentRunPolicy.__init__, "__defaults__", (99,)):
            self.assertEqual(AgentRunPolicy().maximum_model_rounds, 99)
            self.assertEqual(
                read_captured_agent_run_policy(self.connection, run_id=run.id),
                AgentRunPolicySnapshot(None, AgentRunPolicy(33)),
            )
        with self.assertRaisesRegex(AgentRunPolicyCaptureError, "capture_missing"):
            read_captured_agent_run_policy(self.connection, run_id=run.id, require_capture=True)
        self.assertEqual(self.events.list_events(), before)

    def test_present_invalid_snapshot_never_becomes_a_historical_fallback(self):
        for capture in (
            {},
            {"revision": None, "policy": {"maximum_model_rounds": True}},
            {"revision": None, "policy": {"maximum_model_rounds": 0}},
            {"revision": False, "policy": {"maximum_model_rounds": 50}},
            {"revision": None, "policy": {"maximum_model_rounds": 50}, "extra": 1},
        ):
            with self.subTest(capture=capture):
                job, run = self.create(capture=capture)
                for validate in (
                    validate_sequential_agent_run_job_metadata,
                    validate_recorded_sequential_agent_run_job_metadata,
                ):
                    with self.assertRaises(ValueError):
                        validate(job.payload)
                with self.assertRaises(ValueError):
                    read_captured_agent_run_policy(self.connection, run_id=run.id)

    def test_duplicate_canonical_root_or_projection_drift_fails_closed(self):
        snapshot = AgentRunPolicySnapshot(None, AgentRunPolicy(50))
        job, run = self.create(capture=snapshot.value())
        event = next(
            item for item in self.events.list_events() if item.event_type == JOB_CREATED_EVENT_TYPE
        )
        with self.connection:
            self.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )
        with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_not_unique"):
            read_captured_agent_run_policy(self.connection, run_id=run.id)

        job, run = self.create(capture=snapshot.value())
        with self.connection:
            self.connection.execute(
                "UPDATE jobs SET payload_json=json_set(payload_json, "
                "'$.agent_run_policy.policy.maximum_model_rounds', 99) WHERE id=?",
                (job.id,),
            )
        with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_inconsistent"):
            read_captured_agent_run_policy(self.connection, run_id=run.id)

    def test_missing_parent_or_wrong_canonical_source_cannot_supply_a_budget(self):
        with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_missing"):
            read_captured_agent_run_policy(self.connection, run_id="missing")
        _, run = self.create(
            capture=AgentRunPolicySnapshot(None, AgentRunPolicy(50)).value(),
            source="fixture.invalid",
        )
        with self.assertRaisesRegex(AgentRunPolicyCaptureError, "parent_source_invalid"):
            read_captured_agent_run_policy(self.connection, run_id=run.id)


class AgentRunPolicyInitializationTests(unittest.TestCase):
    def fixture(self):
        owner = initial_fixture.FunctionToolImplicitWebInitialOwnerTests()
        self.addCleanup(owner.doCleanups)
        return owner.fixture()

    def test_real_initialization_captures_exact_reviewed_policy_before_any_effect(self):
        fixture = self.fixture()
        result = fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        prepared, _, claim, _ = result.custody._claim_for_worker_launch()
        captured = read_captured_agent_run_policy(
            fixture.h.connection, run_id=claim.run.id, require_capture=True
        )
        self.assertEqual(captured.value(), prepared.prepare_result.plan.payload["agent_run_policy"])
        self.assertEqual(claim.job.payload["agent_run_policy"], captured.value())
        self.assertEqual(fixture.h.store.list_moves_for_run(claim.run.id), ())
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())

    def test_initialization_failure_rolls_back_job_and_its_captured_budget(self):
        fixture = self.fixture()
        before_jobs, before_events = fixture.h.store.list_jobs(), fixture.h.events.list_events()
        with patch.object(
            RuntimeService,
            "create_run_in_current_transaction",
            side_effect=ValueError("fixture refuses Run after Job creation"),
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
        self.assertIsNone(result.custody)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        self.assertEqual(fixture.h.events.list_events(), before_events)
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())


if __name__ == "__main__":
    unittest.main()
