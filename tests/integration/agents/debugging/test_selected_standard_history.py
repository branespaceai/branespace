"""Standard Agent lineage and actual passive captures on selected native stores."""

import os
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.debugger import AppAgentDebuggerEndpoint
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model import facts as model_facts
from branespace.app.services.agents.runs.sequential.callbacks.model.facts import (
    SequentialModelMoveFacts,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.models.context.journal import ContextJournal
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_USED,
    GENERATION_MODEL_INPUT,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.agents.sequential.selected_runtime import (
    SHELL_ORIGIN,
    SelectedStandardAgentFixture,
)
from tests.support.http.fakes import StaticStatusService


class SelectedStandardDebuggerContract(SelectedStandardAgentFixture):
    def test_context_lineage_and_model_terminal_share_the_settlement_writer(self):
        terminal = SequentialModelMoveFacts.append_model_inference_terminal_in_current_transaction
        lineage = ContextJournal.record_model_use_in_session
        phases, links = [], []

        def settle(owner, **kwargs):
            phase = kwargs["storage_phase"]
            phases.append(phase)
            return terminal(owner, **kwargs)

        def linked(owner, *args, **kwargs):
            phase = phases[-1]
            phase.require()
            self.assertEqual(phase.operation, "move.terminal")
            self.assertIs(kwargs["session"], phase.session)
            self.assertIs(kwargs["scope"], phase.scope)
            links.append(True)
            return lineage(owner, *args, **kwargs)

        with (
            patch.object(
                SequentialModelMoveFacts,
                "append_model_inference_terminal_in_current_transaction",
                settle,
            ),
            patch.object(ContextJournal, "record_model_use_in_session", linked),
        ):
            result, model, _ = self.execute_model()
        self.assertEqual(result.state, "succeeded", result)
        self.assertEqual(model.server.retention_calls, 1)
        self.assertEqual(links, [True])
        self.assert_model_settlement(result, committed=True)

    def test_lineage_failure_rolls_back_settlement_without_replaying_the_model(self):
        lineage = ContextJournal.record_model_use_in_session
        attempts = []

        def failed(owner, *args, **kwargs):
            lineage(owner, *args, **kwargs)
            attempts.append(True)
            raise ValueError("lineage failed after append")

        with patch.object(ContextJournal, "record_model_use_in_session", failed):
            result, model, _ = self.execute_model()
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertEqual(model.server.retention_calls, 0)
        self.assertEqual(attempts, [True])
        self.assert_model_settlement(result, committed=False)

    def test_lost_settlement_ack_keeps_committed_lineage_without_replaying_the_model(self):
        write = RunStorage.write
        terminal = SequentialModelMoveFacts.append_model_inference_terminal_in_current_transaction
        attempts, settlements = [], []

        def settle(owner, **kwargs):
            settlements.append(kwargs["storage_phase"])
            return terminal(owner, **kwargs)

        @contextmanager
        def lost_ack(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if any(phase is settlement for settlement in settlements):
                attempts.append(operation)
                raise TransactionCommitOutcomeUnknownError("lost model settlement acknowledgement")

        with (
            patch.object(RunStorage, "write", lost_ack),
            patch.object(
                SequentialModelMoveFacts,
                "append_model_inference_terminal_in_current_transaction",
                settle,
            ),
        ):
            result, model, _ = self.execute_model()
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertEqual(model.server.retention_calls, 0)
        self.assertEqual(attempts, ["move.terminal"])
        self.assert_model_settlement(result, committed=True)

    def execute_model(self):
        with patch.object(
            model_facts,
            "_invoke_typed_model_inference_provider",
            wraps=model_facts._invoke_typed_model_inference_provider,
        ) as invoke:
            result = self.execute_standard()
        self.assertEqual(invoke.call_count, 1)
        return result

    def assert_model_settlement(self, result, *, committed):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():

            def child_events(kind):
                return tuple(
                    event
                    for event in reader.events.list_events_by_type(event_types=(kind,))
                    if event.payload["caller_plugin_id"]
                    == self.standard.document.agent_provider_plugin_id
                )

            starts = child_events(MODEL_INVOCATION_STARTED_EVENT_TYPE)
            terminal = child_events(MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
            uses = reader.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual(len(starts), 1)
            self.assertEqual(len(terminal), int(committed))
            self.assertEqual(len(uses), int(committed))
            (move,) = (
                move
                for move in reader.runtime.list_moves_for_run(result.run_id)
                if move.move_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
            )
            self.assertIs(move.state, MoveState.COMPLETED if committed else MoveState.RUNNING)
            if committed:
                self.assertEqual(uses[0].payload["terminal_event_id"], terminal[0].id)
                links = reader.relations.read_adjacency_window(
                    anchor_target_type="event",
                    anchor_target_id=terminal[0].id,
                    relation_type=GENERATION_MODEL_INPUT,
                    limit=2,
                )
                self.assertEqual(len(links), 1)

    def test_http_history_before_and_after_turn_settlement_joins_actual_capture(self):
        result, model, capture = self.execute_standard()
        self.assertEqual(result.state, "succeeded", result)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
            turn = storage.turns.get(self.claimed.turn_id)
            self.assertIsNone(turn.job_id)
            self.assertIsNone(turn.run_id)
        # Prepared request capture is optional for execution, but must actually
        # be recorded when enabled and canonically attributable to this Profile.
        self.assertEqual(len(capture.snapshots(self.standard.preset_id)), 1)
        endpoint = AppAgentDebuggerEndpoint(
            app_home=self.home,
            capture_store=capture,
            presenter_registry=self.registry,
            shell_origin=SHELL_ORIGIN,
            mounted_runtime=self.mounted,
            storage_provider=self.reopen(),
            expected_history=history,
        )
        services = HttpServices(
            status_service=StaticStatusService(None),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="disposable-standard-debugger", authority_scope=self.authority
            ),
            agent_debugger_endpoint=endpoint,
        )
        route = "/api/v1/agent-debugger/profiles/" + self.standard.preset_id
        params = {"expected_revision": self.standard.revision}
        headers = {
            "Authorization": "Bearer disposable-standard-debugger",
            "Origin": SHELL_ORIGIN,
            "Branespace-Presenter-Session-Id": self.presenter.presenter_session_id,
        }
        with TestClient(create_asgi_app(services=services), headers=headers) as client:
            before = client.get(route, params=params)
            self.assertEqual(before.status_code, 200, before.text)
            (run,) = before.json()["runs"]
            self.assertEqual((run["job_id"], run["run_id"]), (result.job_id, result.run_id))
            (model_round,) = run["rounds"]
            self.assertEqual(model_round["capture_state"], "captured")
            detail_route = route + "/requests/" + model_round["move_id"]
            detail = client.get(detail_route, params=params)
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()["capture_state"], "captured")
            self.assertNotIn("Hello from the selected store.", detail.text)
            self.service.complete_sequential_turn(
                claimed=self.claimed,
                generation_id=self.generation,
                response_payload=result.response_payload,
                agent_run_invocation_id=result.agent_run_invocation_id,
            )
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                events = storage.events.list_events()
            after = client.get(route, params=params)
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(after.json()["runs"], before.json()["runs"])
            self.assertEqual(after.headers["cache-control"], "no-store")
            self.assertEqual(client.get(detail_route, params=params).json(), detail.json())
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                self.assertEqual(storage.events.list_events(), events)
        self.assertEqual(model.server.retention_calls, 1)


class SQLiteStandardDebuggerTests(SelectedStandardDebuggerContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLStandardDebuggerTests(SelectedStandardDebuggerContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen


class _NativeStandardFixture:
    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.native = self.fixture_type()
        self.native.addCleanup = self.enterContext(ExitStack()).callback
        self.native.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = self.reopen()

    def reopen(self):
        return self.native.provider()


class MySQLStandardDebuggerTests(
    _NativeStandardFixture, SelectedStandardDebuggerContract, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class OracleStandardDebuggerTests(
    _NativeStandardFixture, SelectedStandardDebuggerContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture
