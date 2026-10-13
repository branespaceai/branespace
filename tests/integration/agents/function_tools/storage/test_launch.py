"""Public initial-custody launch uses the captured selected store end to end."""

import json
import os
import sqlite3
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.extensions.management.skills.provenance import (
    skill_provenance_recorder,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
)
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_profile,
)
from tests.integration.agents.function_tool_preparation.storage import (
    test_live_owner as initial,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture


class SelectedLaunchContract(SelectedWorkerFixture):
    def setup_launch(self, setup):
        if "skill" not in self._testMethodName:
            return self.setup_worker(setup)
        original = fixture.test_preparation.FunctionToolProfilePreparationTests.harness

        def staged(owner, *args, **kwargs):
            source = original(owner, *args, **kwargs)
            root = source.root / fixture.MODEL_PLUGIN
            manifest_path = root / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            path = "skills/selected-review/SKILL.md"
            target = root / path
            target.parent.mkdir(parents=True)
            target.write_text(
                "---\nname: selected-review\ndescription: Selected skill fixture\n---\nDISPOSABLE_PRIVATE_SKILL\n"
            )
            manifest["skills"] = [
                {"name": "selected-review", "description": "Selected skill fixture", "path": path}
            ]
            manifest["runtime_artifacts"].append(path)
            manifest_path.write_text(json.dumps(manifest))
            return source

        worker = worker_fixture.WORKER_SOURCE.replace(
            "    base = context.seal_base_blocks",
            "    catalog = context.skill_catalog()\n"
            "    if len(catalog['skills']) != 1: raise RuntimeError('skill missing')\n"
            "    resource = context.read_skill_resource(skill_id=catalog['skills'][0]['id'])\n"
            "    if 'DISPOSABLE_PRIVATE_SKILL' not in resource['text']: raise RuntimeError('wrong skill')\n"
            "    base = context.seal_base_blocks",
        )
        with (
            patch.object(
                fixture.test_preparation.FunctionToolProfilePreparationTests, "harness", staged
            ),
            patch.object(worker_fixture, "WORKER_SOURCE", worker),
        ):
            self.setup_worker(setup)

    def consume(self):
        owner = self.prepare_owner()
        with patch(initial._PRESENTER, return_value=True):
            started = owner.present_and_consume()
        self.assertEqual(started.state.value, "initialized")
        self.custody = started.custody
        self.addCleanup(self.custody.close)
        return self.custody

    def launch(self):
        return execute_function_tool_cli_launch(self.consume())

    def test_public_launch_returns_only_a_committed_selected_run(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(self.custody._closed)

    def test_skill_catalog_and_read_have_selected_content_free_provenance(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            events = reader.events.list_events_by_type(
                event_types=("agent_run.skill_catalog.v1", "agent_run.skill_read.v1")
            )
            self.assertEqual(
                [event.event_type for event in events],
                ["agent_run.skill_catalog.v1", "agent_run.skill_read.v1"],
            )
            for event in events:
                self.assertEqual(event.payload["run_id"], result.run_id)
                self.assertIsNotNone(reader.branes.get_brane(event.payload["brane_id"]))
                self.assertNotIn("DISPOSABLE_PRIVATE_SKILL", str(event.payload))
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
        self.assertEqual(len(self.source.requests()), 1)

    def test_lost_skill_commit_stops_before_model_and_preserves_unknown(self):
        from branespace.app.services.agents.runs.function_tools.execution import coordinator

        record_factory = coordinator.skill_provenance_recorder
        lost = False

        def compose(**values):
            storage = values["storage"]
            transaction = storage.transaction

            @contextmanager
            def lose_once():
                nonlocal lost
                with transaction() as scope:
                    yield scope
                    facts = storage.events.list_events_by_type(
                        event_types=("agent_run.skill_catalog.v1",), limit=2
                    )
                if facts and not lost:
                    lost = True
                    raise TransactionCommitOutcomeUnknownError("synthetic skill commit loss")

            self.enterContext(patch.object(storage, "transaction", lose_once))
            return record_factory(**values)

        with patch.object(coordinator, "skill_provenance_recorder", compose):
            result = self.launch()
        self.assertTrue(lost)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.RUNNING)
            facts = reader.events.list_events_by_type(
                event_types=("agent_run.skill_catalog.v1",), limit=2
            )
            self.assertEqual(len(facts), 1)

    def test_provenance_rejects_foreign_history_and_never_repeats_uncertain_write(self):
        custody = self.consume()
        payload = {"skills": [], "explicit": []}
        with self.reopen().session() as storage:
            with storage.read_snapshot():
                history = storage.history.current()
            values = dict(storage=storage, run_id=custody._turn.run_id, actor_id="fixture")
            foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
            invalid = skill_provenance_recorder(**values, expected_history=foreign)
            with self.assertRaises(CoreStorageUnavailable):
                invalid("catalog", payload)
            record = skill_provenance_recorder(**values, expected_history=history)
            transaction = storage.transaction

            @contextmanager
            def lose():
                with transaction() as scope:
                    yield scope
                raise TransactionCommitOutcomeUnknownError("synthetic skill commit loss")

            with (
                patch.object(storage, "transaction", lose),
                self.assertRaises(TransactionOutcomeUnknownError),
            ):
                record("catalog", payload)
            with self.assertRaises(TransactionOutcomeUnknownError):
                record("catalog", payload)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            facts = reader.events.list_events_by_type(
                event_types=("agent_run.skill_catalog.v1",), limit=2
            )
            self.assertEqual(len(facts), 1)
        self.assertEqual(self.source.requests(), [])


class SQLiteLaunchTests(SelectedLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLLaunchTests(SelectedLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_launch_never_opens_a_sqlite_connection(self):
        custody = self.consume()
        with patch.object(sqlite3, "connect", side_effect=AssertionError("unexpected SQLite")):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)

    def test_completed_worker_control_cannot_cancel_or_repeat_work(self):
        custody = self.consume()
        controls = []
        with patch.object(sqlite3, "connect", side_effect=AssertionError("unexpected SQLite")):
            result = execute_function_tool_cli_launch(custody, live_control_ready=controls.append)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0].cancel(reason_code="operator_cancelled").state, "unavailable")
        self.assertEqual(len(self.source.requests()), 1)
