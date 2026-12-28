"""Selected persistence joined to actual worker, Profile and initial Run custody."""

import json
import os
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.function_tools.execution.coordinator import _semantic
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _resolved_model_layout,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_model as model_fixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ModelEnvelope(RecordingHostCallbacks):
    """Fixture text sealing/framing only; real worker affinity, effect and delivery checks."""

    def __init__(self, test):
        super().__init__()
        self.test, self.frames = test, []

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        test = self.test
        layout = _resolved_model_layout(
            to_json_compatible(payload["layout"]),
            base_text=test.request.text_goals,
            memory_text=(),
            transient_text=(),
            memory_move=None,
        )
        result = test.moves.invoke(
            layout=layout,
            generation=dict(payload["generation"]),
            transcript=test.custody.transcript_handle(),
        )
        test.outer.require_frame_delivery_currentness(tuple(test.moves._prefix))
        frame = {
            "schema_id": "agent.run.sequential.model_callback_result.v2",
            "schema_version": 2,
            "transcript_ordinal": 1,
            "response_kind": "assistant",
            "assistant_text": result.response.result.text,
            "stop_reason": result.response.result.stop_reason,
        }
        self.frames.append(frame)
        return frame


class SelectedWorkerFixture(model_fixture.SelectedModelFixture):
    def setup_worker(self, setup):
        # This fixture's model has no conversation source; exercise the real
        # worker/currentness boundary with its declared base text only.
        source = worker_fixture.WORKER_SOURCE.replace(
            "layout=(*context.conversation_history_handles, *base)", "layout=base"
        )
        with patch.object(model_fixture.existing, "WORKER_SOURCE", source):
            setup(self)

    def worker_session(self):
        self.prepare_worker_session()
        with self.live_arguments["storage"].read("test.run.initialize") as phase:
            live = FunctionToolRunCurrentness(phase=phase, **self.live_arguments)
        self.addCleanup(live.close)
        return self.worker, live

    def prepare_worker_session(self):
        self.worker = launch_agent_run_sequential_worker(
            app_home=self.home, recipe=self.profile.agent.worker_recipe
        )
        self.addCleanup(self.worker.terminate)
        self.session_id = str(uuid4())
        computer = self.prepared.computer
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=self.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=self.claim.binding,
            authority_scope=self.claim.authority_scope,
        )
        self.live_arguments = dict(
            profile=self.profile,
            claim=self.claim,
            computer_proof=proof,
            worker=self.worker,
            session_id=self.session_id,
            storage=self.storage,
            expected_history=self.history,
            execution_facts=self.prepared.execution_facts,
        )

    def assert_grant_phase_reads(self, request, *, provider):
        from branespace.data_layer.common.transactions import admission_rows, fact_readers

        storage = RunStorage(provider, self.history)
        self.addCleanup(storage.close)
        for readonly, factory in ((True, storage.read), (False, storage.write)):
            # Snapshots and SQLite BEGIN IMMEDIATE permit reuse. These other
            # ordinary native writers lack a closed program/global exclusion.
            reusable = readonly or self.dialect == "sqlite"
            with factory("fixture_grant_phase") as phase:
                self.assertEqual(phase.scope is None, readonly)
                store = phase.session.scoped_permissions
                self.assertIsNotNone(getattr(store, "_retained_fact_binding", None))
                with (
                    patch.object(
                        admission_rows,
                        "_acquire_current_grant_set",
                        wraps=admission_rows._acquire_current_grant_set,
                    ) as batch,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_grant",
                        wraps=fact_readers._acquire_retained_grant,
                    ) as scalar,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_identity",
                        wraps=fact_readers._acquire_retained_identity,
                    ) as identities,
                ):
                    expected = store.get_current_set_with_event_revisions(grants=request.grants)
                    first = store.get_current_with_event_revision(**asdict(request.grants[0]))
                    identity = phase.session.local_identity.read()
                    native = phase.session.transactions._storage_phase
                    checkpoint = native.checkpoint(native.scope)
                    native.require_unchanged(native.scope, checkpoint)
                    self.assertEqual(
                        store.get_current_set_with_event_revisions(grants=request.grants), expected
                    )
                    self.assertEqual(
                        store.get_current_with_event_revision(**asdict(request.grants[0])), first
                    )
                    self.assertEqual(phase.session.local_identity.read(), identity)
                    self.assertEqual(identities.call_count, 1 if reusable else 2)
                    self.assertEqual(expected, (first,))
                    self.assertEqual(batch.call_count, 1 if reusable else 2)
                    self.assertEqual(scalar.call_count, 0 if reusable else 2)
                    absent = tuple(
                        replace(request.grants[0], capability_name=f"fixture.phase.absent.{i}")
                        for i in range(2)
                    )
                    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                    with meter.enabled(), meter.measure("overlapping_grants"):
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(
                                grants=(request.grants[0], absent[0])
                            ),
                            (first, (None, None)),
                        )
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(grants=absent),
                            ((None, None), (None, None)),
                        )
                        self.assertEqual(
                            store.get_current_set_with_event_revisions(
                                grants=(absent[1], request.grants[0], absent[0])
                            ),
                            ((None, None), first, (None, None)),
                        )
                    self.assertTrue(meter.report()["valid"])
                    if self.dialect == "sqlite":
                        self.assertEqual(
                            meter.report()["windows"]["overlapping_grants"]["product"]["execute"], 2
                        )
                    self.assertEqual(batch.call_count, 3 if reusable else 5)
                    expected_calls = (
                        (request.grants, (absent[0],), (absent[1],))
                        if reusable
                        else (
                            request.grants,
                            request.grants,
                            (request.grants[0], absent[0]),
                            absent,
                            (absent[1], request.grants[0], absent[0]),
                        )
                    )
                    self.assertEqual(
                        tuple(call.args[1] for call in batch.call_args_list), expected_calls
                    )

    def current_boundary(self, scope, selected, *, phase):
        return self.outer.read_current_boundary(scope, selected, phase=phase)

    def execute(self, *, session_id=None):
        self.request = AgentRunRequest.from_sequential_payload(
            self.prepared.prepare_result.plan.payload["request"]
        )
        self.envelope = ModelEnvelope(self)
        semantic = _semantic(
            self.prepared,
            self.claim,
            self.computer_plan,
            self.request,
            self.custody,
            self.session_id if session_id is None else session_id,
        )
        return self.worker.execute(semantic_input=semantic, host_callbacks=self.envelope)


class SelectedWorkerContract(SelectedWorkerFixture):
    def publish_unrelated_plugin(self, *, activate):
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from tests.support.extensions.runtime_loading import write_manifest

        plugin_id = "fixture.unrelated.publication"
        write_manifest(self.root / plugin_id / "plugin.json", plugin_id=plugin_id, entrypoint=None)
        values = dict(
            home=self.home,
            plugin_id=plugin_id,
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        install_plugin(plugin_source_roots=(self.root,), **values)
        if activate:
            enable_plugin(**values)
            self.assertTrue(activate_plugin(plugin_source_roots=(self.root,), **values).activated)

    def assert_model_after_unrelated_plugin(self, *, activate):
        self.arrange()
        mounted = self.profile.mounted_runtime
        self.publish_unrelated_plugin(activate=activate)
        self.execute()
        self.assertIs(self.profile.mounted_runtime, mounted)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.COMPLETED])
        self.assertEqual(len(self.envelope.frames), 1)

    def test_unrelated_plugin_activation_preserves_mounted_worker_model_turn(self):
        self.assert_model_after_unrelated_plugin(activate=True)

    def test_resource_resolver_revocation_still_prevents_model_dispatch(self):
        self.arrange()
        catalog = self.outer._computer._catalog
        inspect_resource = catalog.inspect_bound_resource
        resolved = []

        def revoke(owner, **values):
            self.assertIsNone(self.storage._phase)
            prepared = inspect_resource(**values)
            self.revoke_model()
            resolved.append(True)
            return prepared

        with (
            patch.object(type(catalog), "inspect_bound_resource", revoke),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(resolved, [True])
        self.assertEqual(self.requests(), [])
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.FAILED])
        self.assertEqual(self.envelope.frames, [])

    def test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move(self):
        self.arrange()
        self.execute()
        self.assertEqual(len(self.requests()), 1)
        (move,) = self.durable_moves()
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.envelope.frames), 1)
        self.assertEqual(
            self.envelope.frames[0]["assistant_text"], model_fixture.existing.PRIVATE_OUTPUT
        )
        # This callback proof does not claim aggregate terminalization/publication.
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(self.claim.run.id).state.value, "running")

    def claim_turn(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.turns.get(self.turn.turn_id)


class SQLiteWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_selected_worker_proof_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move()

    def test_native_run_join_uses_job_and_run_correlation_indexes(self):
        self.arrange()
        statements = []

        def record(query, params=None):
            if query.startswith("SELECT DISTINCT (payload_json"):
                statements.append((query, params))
            return original(query, params)

        with self.storage.read("fixture_correlation_indexes") as phase:
            connection = phase.session._connection
            original = connection.execute
            with patch.object(connection, "execute", side_effect=record):
                phase.session.function_tool_turns.for_run(
                    job_id=self.claim.job.id, run_id=self.claim.run.id
                )
            # Index eligibility only; no production-scale plan claim.
            connection.execute("SET LOCAL enable_seqscan=off")
            self.assertEqual(len(statements), 2)
            for (query, params), indexes in zip(
                statements,
                (
                    ("computer_quarantine_job_event",),
                    ("events_run_type_sequence", "events_runtime_run_lineage"),
                ),
                strict=True,
            ):
                plan = json.dumps(
                    connection.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchall()
                )
                # Migration 0030 adds an explicit-C Run correlation index;
                # either applicable Run index is a valid access path here.
                self.assertTrue(any(f'"Index Name": "{index}"' in plan for index in indexes), plan)


class _NativeWorkerFixture:
    def setUp(self):
        from tests.integration.agents.function_tools.storage.test_currentness_facts import (
            _NativeFactsFixture,
        )

        self.setup_worker(_NativeFactsFixture.setup_selected_fixture)

    def reopen(self):
        return self.native_facts.provider()


class MySQLWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class OracleWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerWorkerCurrentnessTests(
    _NativeWorkerFixture, SelectedWorkerContract, SQLServerRestoreFixture
):
    fixture_type = SQLServerRestoreFixture
