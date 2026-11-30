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
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.extensions.management.skills.provenance import (
    skill_provenance_recorder,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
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
from tests.integration.agents.function_tools.authority_contracts.model_start import (
    ModelStartChecks,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_terminal import (
    SelectedTerminalOwnerContract,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedLaunchContract(
    ModelStartChecks, SelectedTerminalOwnerContract, SelectedWorkerFixture
):
    def setup_worker(self, setup):
        from tests.integration.models.context.agent_fixture import setup_context_worker

        return setup_context_worker(self, setup)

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

    def test_uncached_profile_launch_uses_the_same_owned_model_observations(self):
        from branespace.app.services.agents.tools.preparation import snapshot

        consume, retained = self.consume, []

        def cold():
            custody = consume()
            retained.append(custody._prepared.profile._configuration.cacheable)
            return custody

        with patch.object(snapshot, "_MAX_BYTES", 1), patch.object(self, "consume", cold):
            self.test_public_launch_uses_closed_model_observations()
        self.assertEqual(retained, [False])

    def test_public_launch_uses_closed_model_observations(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.extensions.runtime.mounted import mounted_currentness

        custody = self.consume()
        self.addCleanup(self.sessions.close)
        acquire = RunStorage.currentness_facts
        callback = SelectedFunctionToolCurrentness._require_participant_callbacks
        requests, callbacks = [], []

        def observed(storage, request):
            result = acquire(storage, request)
            self.assertIsNone(storage._phase)
            self.assertFalse(storage._observing)
            requests.append(request)
            return result

        def participant(owner, *args, **kwargs):
            self.assertIsNone(owner.storage._phase)
            self.assertFalse(owner.storage._observing)
            callbacks.append(kwargs.get("resolve_computer", True))
            return callback(owner, *args, **kwargs)

        with (
            patch.object(RunStorage, "currentness_facts", observed),
            patch.object(
                SelectedFunctionToolCurrentness, "_require_participant_callbacks", participant
            ),
            patch.object(
                mounted_currentness,
                "_borrow_observed_runtime_sources",
                wraps=mounted_currentness._borrow_observed_runtime_sources,
            ) as borrowed,
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(custody._closed)
        self.assertGreater(len(callbacks), 0)
        context_reads = sum(request.context is not None for request in requests)
        self.assertGreater(borrowed.call_count, 0)
        self.assertTrue(
            all(call.kwargs["include_source_inputs"] is False for call in borrowed.call_args_list)
        )
        self.assertGreater(context_reads, 0)
        self.assertFalse(any(request.read_steering_inputs for request in requests))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)

    def test_initialization_shares_one_phase_and_closes_before_presenter(self):
        from branespace.app.services.agents.runs.function_tools.execution import coordinator

        custody = self.consume()
        original, present, phases = RunStorage.read, coordinator._operation_presenter, []

        @contextmanager
        def read(owner, operation):
            with original(owner, operation) as phase:
                phases.append(phase)
                yield phase

        def presenter(**kwargs):
            self.assertEqual([item.operation for item in phases], ["run.initialize"])
            self.assertIsNone(phases[-1]._owner._phase)
            with self.assertRaises(TransactionScopeError):
                phases[-1].require()
            return present(**kwargs)

        with (
            patch.object(RunStorage, "read", read),
            patch.object(coordinator, "_operation_presenter", presenter),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(self.source.requests()), 1)

    def test_public_launch_denies_grant_revoked_between_model_observations(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        custody = self.consume()
        self.addCleanup(self.sessions.close)
        callback = SelectedFunctionToolCurrentness._require_participant_callbacks
        revoked = []

        def revoke(owner, live, *args, **kwargs):
            result = callback(owner, live, *args, **kwargs)
            self.assertIsNone(owner.storage._phase)
            self.assertFalse(owner.storage._observing)
            facts = live._execution_facts
            with self.reopen().session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session,
                ).revoke(
                    caller_plugin_id=facts.caller_plugin_id,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=facts.model_scope.schema_id,
                    authority_scope_digest=facts.model_scope.digest,
                    actor_id="fixture.operator",
                )
            revoked.append(True)
            return result

        with patch.object(
            SelectedFunctionToolCurrentness, "_require_participant_callbacks", revoke
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(revoked, [True])
        self.assertEqual(self.source.requests(), [])
        self.assertTrue(custody._closed)

    def test_public_launch_uses_closed_context_without_empty_retention_writer(self):
        from branespace.app.services.models.context.tool_retention import RetainedToolContext

        custody = self.consume()
        self.addCleanup(self.sessions.close)
        acquire = type(self.provider).function_tool_currentness_facts
        requests = []

        def observed(provider, request):
            if request.context is not None:
                requests.append(request.context)
            return acquire(provider, request)

        with (
            patch.object(type(self.provider), "function_tool_currentness_facts", observed),
            patch.object(
                RetainedToolContext,
                "_retain_units",
                side_effect=AssertionError("empty source retention writer"),
            ),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertGreater(len(requests), 1)
        self.assertTrue(custody._closed)

    def test_public_launch_denies_compaction_revoked_between_context_observations(self):
        from dataclasses import asdict

        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        custody = self.consume()
        self.addCleanup(self.sessions.close)
        acquire = type(self.provider).function_tool_currentness_facts
        requests, revoked = [], []

        def revoke_before_acquisition(provider, request):
            if request.context is not None:
                requests.append(request.context)
            if request.context is not None and len(requests) == 2:
                selector = next(
                    value
                    for value in request.context.authority.scoped_grants
                    if value.capability_name == "context.compact"
                )
                with provider.session() as writer:
                    ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer.transactions,
                    ).revoke(**asdict(selector), actor_id="fixture.operator")
                revoked.append(True)
            return acquire(provider, request)

        with patch.object(
            type(self.provider), "function_tool_currentness_facts", revoke_before_acquisition
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(revoked, [True])
        self.assertEqual(self.source.requests(), [])
        self.assertTrue(custody._closed)

    def test_admitted_profile_reads_preserve_public_preparation_and_launch(self):
        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(self.custody._closed)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)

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
            write = RunStorage.write

            @contextmanager
            def lose_once(owner, operation):
                nonlocal lost
                with write(owner, operation) as phase:
                    yield phase
                    facts = phase.session.events.list_events_by_type(
                        event_types=("agent_run.skill_catalog.v1",), limit=2
                    )
                if owner is storage and facts and not lost:
                    lost = True
                    raise TransactionCommitOutcomeUnknownError("synthetic skill commit loss")

            self.enterContext(patch.object(RunStorage, "write", lose_once))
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
        provider = self.reopen()
        with provider.session(readonly=True) as reader, reader.read_snapshot():
            history = reader.history.current()
        storage = RunStorage(provider, history)
        self.addCleanup(storage.close)
        values = dict(storage=storage, run_id=custody._turn.run_id, actor_id="fixture")
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        invalid = skill_provenance_recorder(**values, expected_history=foreign)
        with self.assertRaises(ValueError):
            invalid("catalog", payload)
        record = skill_provenance_recorder(**values, expected_history=history)
        write = RunStorage.write

        @contextmanager
        def lose(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic skill commit loss")

        with (
            patch.object(RunStorage, "write", lose),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            record("catalog", payload)
        self.assertIsNone(storage._phase)
        with self.assertRaises(TransactionOutcomeUnknownError):
            record("catalog", payload)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            facts = reader.events.list_events_by_type(
                event_types=("agent_run.skill_catalog.v1",), limit=2
            )
            self.assertEqual(len(facts), 1)
        self.assertEqual(self.source.requests(), [])


class SQLiteReviewedModelLaunchTests(SelectedWorkerFixture, unittest.TestCase):
    connection_model = True
    consume = SelectedLaunchContract.consume
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        original = fixture.declare_model_connection

        def staged(root):
            original(root)
            source = root / fixture.MODEL_PLUGIN / "runtime.py"
            lines = source.read_text().splitlines(keepends=True)
            for index, line in enumerate(lines):
                if "context.declare_model_tool_contract_compatibility(" in line:
                    lines[index - 1] = "    for reference in ():\n"
            text = (
                "".join(lines)
                .replace(
                    "def prepare(request, context):",
                    "def prepare(request, context):\n"
                    f"    context.require_default_connection({fixture.CONNECTION_TYPE!r})",
                )
                .replace(
                    "def handle(request, context):",
                    "def handle(request, context):\n"
                    "    if request.command_name == 'native_tool.compatibility.check':\n"
                    "        context.consume_prepared_model_request(request.payload)\n"
                    "        return {'schema_version':1, 'response_kind':'tool_proposal',"
                    "'proposal':{'tool_alias':'tool_0001', 'arguments_json':'{\"value\":\"confirmed\"}'}}",
                )
            )
            source.write_text(text)

        from tests.integration.models.context.agent_fixture import setup_context_worker

        with patch.object(fixture, "declare_model_connection", staged):
            setup_context_worker(self, test_profile.SQLiteProfileTests.setUp)

    def catalog(self):
        from uuid import uuid4

        from branespace.app.services.agents.tools.native.compatibility_checks import (
            check_native_tool_compatibility,
        )
        from branespace.app.services.agents.tools.native.model_checks import review_function_model

        if not hasattr(self, "reviewed_digest"):
            query = dict(
                app_home=self.home,
                source_roots=(self.root,),
                mounted_runtime=self.mounted,
                provider_id=fixture.QUERY["model_provider_id"],
                provider_plugin_id=fixture.MODEL_PLUGIN,
                model_id=fixture.QUERY["model_id"],
                contract_id=fixture.QUERY["model_contract_id"],
            )
            self.reviewed_digest = review_function_model(**query)["scope_digest"]
            state = check_native_tool_compatibility(
                **query,
                storage_provider=self.provider,
                capability_name="model.infer",
                operation_id=str(uuid4()),
                expected_scope_digest=self.reviewed_digest,
                allow_billable_check=True,
            )
            self.assertEqual(state, "supported")
        return super().catalog()

    def test_reviewed_model_first_send_uses_the_receipt_in_closed_run_currentness(self):
        custody = self.consume()
        self.addCleanup(self.sessions.close)
        observed = []
        acquire = RunStorage.currentness_facts

        def read(storage, request):
            result = acquire(storage, request)
            if getattr(request, "reviewed_model_scope", None) is not None:
                observed.append(result.reviewed_model_digest)
            return result

        with patch.object(RunStorage, "currentness_facts", read):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(set(observed), {self.reviewed_digest})
        self.assertEqual(len(self.source.requests()), 1)

    def test_missing_reviewed_receipt_refuses_first_send_without_model_dispatch(self):
        from branespace.data_layer.sqlite.agents.native_tools.checks import (
            SQLiteNativeToolCheckStore,
        )

        custody = self.consume()
        self.addCleanup(self.sessions.close)
        acquire = RunStorage.currentness_facts
        missing = []

        def read(storage, request):
            if getattr(request, "reviewed_model_scope", None) is None:
                return acquire(storage, request)
            with patch.object(
                SQLiteNativeToolCheckStore, "supported_models", return_value=frozenset()
            ):
                result = acquire(storage, request)
            missing.append(result.reviewed_model_digest)
            return result

        with patch.object(RunStorage, "currentness_facts", read):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "failed")
        self.assertEqual(set(missing), {None})
        self.assertEqual(self.source.requests(), [])


class SQLiteLaunchTests(SelectedLaunchContract, unittest.TestCase):
    def setUp(self):
        self.setup_launch(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def test_callback_delegation_reads_one_complete_graph(self):
        from pathlib import Path

        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        custody = self.consume()
        original = FunctionToolRunCurrentness.require_callback_delegation_revision
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        observed = []

        def measured(owner, **values):
            with meter.enabled(), meter.measure("callback_delegation"):
                revision = original(owner, **values)
            observed.append(revision)
            return revision

        with patch.object(
            FunctionToolRunCurrentness, "require_callback_delegation_revision", measured
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(observed), 1)
        self.assertEqual(len(self.source.requests()), 1)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["callback_delegation"]["product"]["execute"], 1)
        self.assertTrue(custody._closed)

    def test_model_claim_owns_empty_steering_without_another_acquisition(self):
        from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel

        custody = self.consume()
        pending = _BoundFunctionToolModel.model_steering_pending
        write = RunStorage.write
        steering = []

        def inside_claim(bound, phase):
            self.assertEqual(phase.operation, "model_move_start_command")
            self.assertIs(phase.owner, bound._storage)
            result = pending(bound, phase)
            steering.append(result)
            return result

        @contextmanager
        def no_empty_writer(owner, operation):
            self.assertNotEqual(operation, "model_steering_inputs")
            with write(owner, operation) as phase:
                yield phase

        with (
            patch.object(_BoundFunctionToolModel, "model_steering_pending", inside_claim),
            patch.object(RunStorage, "write", no_empty_writer),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(steering, [False])
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(custody._closed)

    def test_model_claim_observes_new_steering_and_preserves_atomic_model_receipt(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.app.services.agents.tools.execution.model_moves import (
            FunctionToolModelMoves,
        )

        custody = self.consume()
        start = FunctionToolModelMoves._start
        write = RunStorage.write
        inserted, writers = [], []
        text = "private steering arriving before model claim"

        def observed(owner, *args):
            if not inserted:
                turn = owner._bound.session._turn
                inserted.append(
                    PendingInputs(
                        self.home,
                        execution=PersonalExecutionStorage(self.provider),
                    ).enqueue(
                        session_id=turn.conversation_id,
                        input_id=str(uuid4()),
                        mode="steer",
                        target_turn_id=turn.turn_id,
                        command={"family": "steer", "submission": {"text": text}},
                    )
                )
            return start(owner, *args)

        @contextmanager
        def observed_writer(owner, operation):
            if operation == "model_steering_inputs":
                writers.append(operation)
            with write(owner, operation) as phase:
                yield phase

        with (
            patch.object(FunctionToolModelMoves, "_start", observed),
            patch.object(RunStorage, "write", observed_writer),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(inserted), 1)
        self.assertEqual(writers, ["model_steering_inputs"])
        self.assertIn(text, repr(self.source.requests()[0]["input"]))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            events = reader.events.list_events_by_type(
                event_types=("kernel.conversation_inputs.model_context.selected",),
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(tuple(events[0].payload["input_ids"]), (inserted[0].input_id,))
            self.assertEqual(events[0].payload["run_id"], result.run_id)
            self.assertNotIn(text, repr(events[0].payload))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLLaunchTests(SelectedLaunchContract, unittest.TestCase):
    def setUp(self):
        self._selected_launch_provider = None
        self.setup_launch(test_profile.PostgreSQLProfileTests.setUp)

    def reopen(self):
        # The bare conversation fixture has no selected revision. Public launch
        # uses one immutable selection made before mounting the real runtime.
        if self._selected_launch_provider is None:
            from branespace.data_layer.postgresql.database.connection import (
                PostgreSQLConnectionOwner,
            )
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            provider = test_profile.PostgreSQLProfileTests.reopen(self)
            with provider.session(readonly=True) as reader, reader.read_snapshot():
                history = reader.history.current()
            revision = CoreStorageRevision(
                history.identity,
                1,
                "a" * 64,
                history.identity.bootstrap_digest,
            )
            owner = PostgreSQLConnectionOwner(
                provider.destination,
                expected_revision=revision,
                expected_history=history,
            )
            self.addCleanup(owner.close)
            self._selected_launch_provider = replace(
                provider,
                expected_revision=revision,
                expected_history=history,
                connection_owner=owner,
            )
        return self._selected_launch_provider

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


class MySQLLaunchTests(_NativeFactsFixture, SelectedLaunchContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture

    def reopen(self):
        # Public launch retains the same selected runtime owner as production.
        # The low-level restore fixture intentionally also supports bare stores.
        selected = getattr(self, "_selected_launch_provider", None)
        if selected is None:
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            provider = self.native_facts.provider()
            with provider.session(readonly=True) as reader, reader.read_snapshot():
                history = reader.history.current()
            resources = MySQLRuntimeConnections(
                provider.destination,
                expected_revision=provider.expected_revision,
                expected_history=history,
            )
            self.addCleanup(resources.close)
            selected = replace(provider, expected_history=history, resources=resources)
            self._selected_launch_provider = selected
        return selected


class OracleLaunchTests(_NativeFactsFixture, SelectedLaunchContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerLaunchTests(_NativeFactsFixture, SelectedLaunchContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
