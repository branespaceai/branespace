"""Selected receipt inspection through the public reader and actual HTTP surface."""

import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.server.features.agents.agent_runs.function_tool_inspection import (
    AppFunctionToolInspectionEndpoint,
)
from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    read_function_tool_receipts,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    fail_unpublished_function_tool_turn,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_approval.inspection import (
    test_inspection_surfaces as surface,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture
from tests.integration.agents.function_tools.storage.test_inspection import selected_cli
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_terminal import SelectedTerminalContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ModelMoveReceiptContract:
    """The same complete receipt and failure contract on every native adapter."""

    def launch_receipts(self, before=None, compare=False):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        original, captured = RunStorage.inspect_model_move_receipt, []
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])

        def observed(owner, request, *, phase):
            if before is not None:
                before(phase, request)
            with meter.enabled(), meter.measure("settled" if request.settled else "started"):
                facts = original(owner, request, phase=phase)
            captured.append((request, facts))
            if compare:
                self.compare_receipt(phase.session, request, facts)
            return facts

        with patch.object(RunStorage, "inspect_model_move_receipt", observed):
            result = SelectedLaunchContract.launch(self)
        self.assertTrue(meter.report()["valid"])
        return result, captured, meter.report()

    def compare_receipt(self, reader, request, facts):
        from branespace.data_layer.common.agent_custody.currentness.receipt_parts import (
            EVENT_GROUPS,
        )
        from branespace.kernel.domain.agents.runs.agent_run_primitives import (
            AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
        )

        self.assertEqual(facts.job, reader.runtime.get_job(request.job_id))
        self.assertEqual(facts.run, reader.runtime.get_run(request.run_id))
        self.assertEqual(facts.moves, tuple(reader.runtime.list_moves_for_run(request.run_id)))
        for role, kinds in EVENT_GROUPS.items():
            if (not request.settled and role in ("terminal", "trace")) or (
                request.settled and role == "selection"
            ):
                continue
            values = {
                "move_id" if role == "selection" else "invocation_id": request.move_id
                if role == "selection"
                else request.invocation_id
            }
            self.assertEqual(
                getattr(facts, role),
                reader.events.list_events_by_type(
                    event_types=kinds,
                    limit=3 if role == "selection" else 2,
                    **values,
                ),
            )
        self.assertEqual(
            tuple((kind, target) for kind, target, _ in facts.relations), request.targets
        )
        for kind, target, relations in facts.relations:
            self.assertEqual(
                relations,
                reader.relations.list_relations_for_target_by_types(
                    target_type=kind,
                    target_id=target,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=2,
                ),
            )
            for relation in relations:
                self.assertEqual(reader.relations.get_relation(relation.id), relation)

    def test_model_receipts_match_complete_repository_evidence(self):
        result, captured, report = self.launch_receipts(compare=True)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual([request.settled for request, _ in captured], [True])
        if self.dialect == "sqlite":
            for window in report["windows"].values():
                self.assertLessEqual(window["product"]["execute"], 4)
        request, facts = captured[-1]
        self.assertEqual(len(facts.relations), 5)
        self.assertTrue(
            all(relations == (request.relation,) for _, _, relations in facts.relations)
        )

    def test_later_duplicate_start_prevents_successful_settlement(self):
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        def duplicate(phase, request):
            writer = phase.session
            (event,) = writer.events.list_events_by_type(
                event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE,),
                invocation_id=request.invocation_id,
                limit=2,
            )
            writer.events.append(
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
            )

        result, captured, _ = self.launch_receipts(before=duplicate)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(captured), 1)
        self.assertEqual(len(captured[0][1].started), 2)

    def test_receipt_rejects_foreign_history_and_expired_scope(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        result, captured, _ = self.launch_receipts()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        provider, request = self.reopen(), captured[-1][0]
        foreign = replace(
            request,
            history=replace(
                request.history, identity=replace(request.history.identity, store_id=str(uuid4()))
            ),
        )
        with (
            provider.phase_session() as owner,
            owner.transaction() as (session, scope),
            self.assertRaises((ValueError, TransactionScopeError, CoreStorageUnavailable)),
        ):
            session.inspect_model_move_receipt(foreign, scope=scope)
        with self.assertRaises(TransactionScopeError):
            session.inspect_model_move_receipt(request, scope=scope)

    def test_unexpected_move_tail_prevents_successful_settlement(self):
        from branespace.kernel.services.extensions.runtime.service import RuntimeService

        def add_tail(phase, request):
            if not request.settled:
                return
            writer = phase.session
            service = RuntimeService(
                runtime=writer.runtime, events=writer.events, transactions=writer.transactions
            )
            current = request.expected_moves[-1]
            service.create_move_in_current_transaction(
                scope=phase.scope,
                run_id=request.run_id,
                move_type=current.move_type,
                payload=current.payload,
                actor_id="fixture.receipt",
            )

        result, captured, _ = self.launch_receipts(before=add_tail)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(captured[-1][1].moves), len(captured[-1][0].expected_moves) + 1)

    def test_reverse_relation_conflict_prevents_successful_settlement(self):
        from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
            SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        def conflict(phase, request):
            if not request.settled:
                return
            writer = phase.session
            relation = request.relation
            (selection,) = writer.events.list_events_by_type(
                event_types=(SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,),
                move_id=request.move_id,
                limit=2,
            )
            registry = BraneRegistryService(
                branes=writer.branes,
                relations=writer.relations,
                events=writer.events,
                transactions=writer.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=phase.scope,
                relation_type=relation.relation_type,
                participants=(
                    *relation.participants[:-1],
                    replace(relation.participants[-1], target_id=selection.id),
                ),
                actor_id="fixture.receipt",
            )

        result, captured, _ = self.launch_receipts(before=conflict)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(any(len(values) == 2 for _, _, values in captured[-1][1].relations))

    def test_missing_reverse_inventory_cannot_be_a_successful_receipt(self):
        from branespace.data_layer.common.agent_custody.currentness import model_receipt

        original = model_receipt.inspect_model_receipt

        def incomplete(provider, request, **values):
            facts = original(provider, request, **values)
            return replace(facts, relations=()) if request.settled else facts

        with patch.object(model_receipt, "inspect_model_receipt", incomplete):
            result, captured, _ = self.launch_receipts()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(captured, [])


class ModelReceiptFixture(SelectedWorkerFixture):
    setup_worker = SelectedLaunchContract.setup_worker
    consume = SelectedLaunchContract.consume


class SQLiteModelReceiptTests(ModelMoveReceiptContract, ModelReceiptFixture, unittest.TestCase):
    dialect = "sqlite"
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLModelReceiptTests(ModelMoveReceiptContract, ModelReceiptFixture, unittest.TestCase):
    dialect = "postgresql"
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)


class MySQLModelReceiptTests(
    _NativeFactsFixture, ModelMoveReceiptContract, ModelReceiptFixture, MySQLRestoreFixture
):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleModelReceiptTests(
    _NativeFactsFixture, ModelMoveReceiptContract, ModelReceiptFixture, OracleRestoreFixture
):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerModelReceiptTests(
    _NativeFactsFixture,
    ModelMoveReceiptContract,
    ModelReceiptFixture,
    SQLServerRestoreFixture,
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture


class SelectedReceiptPageContract(SelectedHostFixture):
    run_terminal = SelectedTerminalContract.run_terminal

    def completed_tool_run(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        return result

    def job_page(self, job_id, **values):
        return read_function_tool_receipts(
            home=self.home, job_id=job_id, storage_provider=self.reopen(), **values
        )

    def turn_page(self, **values):
        return read_function_tool_turn_receipts(
            **{
                "home": self.home,
                "session_id": self.turn.conversation_id,
                "turn_id": self.turn.turn_id,
                "storage_provider": self.reopen(),
                **values,
            }
        )

    def test_actual_receipt_and_turn_pages_read_the_selected_run(self):
        from branespace.app.services.agents.runs.function_tools.inspection import (
            receipts as evidence,
        )

        result = self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        receipts = self.job_page(result.job_id)
        self.assertEqual(receipts.known_attempt_count, 1)
        self.assertEqual(receipts.known_unsuccessful_count, 0)
        with patch.object(
            evidence, "_require_context", wraps=evidence._require_context
        ) as validate:
            turn = self.turn_page()
        self.assertEqual(validate.call_count, 1)
        self.assertEqual(turn["known_attempt_count"], 1)
        self.assertEqual(tuple(turn["items"]), receipts.items)
        self.assertEqual(turn["run_classification"], "completed")
        cursor = receipts.items[-1]["sequence"]
        self.assertEqual(
            self.job_page(result.job_id, after_sequence=cursor, page_limit=1).items, ()
        )
        page = self.turn_page(after_sequence=cursor, page_limit=1)
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_attempt_count"], 1)
        self.assertIsNone(self.turn_page(session_id=str(uuid4())))
        self.assertIsNone(self.turn_page(turn_id=str(uuid4())))
        self.assertIsNone(self.job_page(str(uuid4())))
        endpoint = AppFunctionToolInspectionEndpoint(
            app_home=self.home, storage_provider=self.reopen()
        )
        with TestClient(
            create_asgi_app(services=surface.services(endpoint)), headers=surface.AUTHORIZATION
        ) as client:
            route = f"/api/v1/agent-sessions/{self.turn.conversation_id}/turns/{self.turn.turn_id}/tool-receipts"
            response = client.get(route + "?page_limit=1")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["known_attempt_count"], 1)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("approved-document", response.text)
            self.assertNotIn(FINAL["assistant_text"], response.text)
            response = client.get(
                f"/api/v1/agent-runs/{result.job_id}/function-tool-inspection?page_limit=1"
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["record"]["move_count"], 3)
            self.assertEqual(
                client.get(route.replace(self.turn.conversation_id, str(uuid4()))).status_code, 404
            )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 2)

    def test_pending_initial_consent_has_a_known_empty_page_without_a_run(self):
        self.prepare_owner()
        page = self.turn_page()
        self.assertIsNone(page["job_id"])
        self.assertIsNone(page["run_classification"])
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_attempt_count"], 0)
        self.assertEqual(self.source.requests(), [])

    def test_cli_receipts_read_selected_turn_and_preserve_cursor_and_privacy(self):
        self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        command = ("agent-sessions", "tool-receipts", self.turn.conversation_id, self.turn.turn_id)
        code, stdout, stderr = selected_cli(self, *command, "--page-limit", "1")
        self.assertEqual((code, stderr), (0, ""), stdout)
        page = json.loads(stdout)
        self.assertEqual(page["known_attempt_count"], 1)
        self.assertEqual(page["run_classification"], "completed")
        self.assertNotIn("approved-document", stdout)
        self.assertNotIn(FINAL["assistant_text"], stdout)
        cursor = page["items"][0]["sequence"]
        code, stdout, stderr = selected_cli(self, *command, "--after-sequence", str(cursor))
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["items"], [])
        self.assertEqual(json.loads(stdout)["known_attempt_count"], 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(len(self.source.requests()), 2)

    def test_foreign_history_withholds_both_pages(self):
        result = self.completed_tool_run()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        for read in (
            lambda: self.job_page(result.job_id, expected_history=foreign),
            lambda: self.turn_page(expected_history=foreign),
        ):
            with self.assertRaises(FunctionToolReceiptsUnavailable):
                read()
        endpoint = AppFunctionToolInspectionEndpoint(
            app_home=self.home, storage_provider=self.reopen(), expected_history=foreign
        )
        with TestClient(
            create_asgi_app(services=surface.services(endpoint)), headers=surface.AUTHORIZATION
        ) as client:
            for route in (
                f"/api/v1/agent-runs/{result.job_id}/function-tool-inspection",
                f"/api/v1/agent-sessions/{self.turn.conversation_id}/turns/{self.turn.turn_id}/tool-receipts",
            ):
                response = client.get(route)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn("approved-document", response.text)
                self.assertNotIn(FINAL["assistant_text"], response.text)
        self.assertEqual(len(self.source.requests()), 2)

    def test_corrupt_known_settlement_withholds_even_an_empty_requested_page(self):
        from importlib import import_module

        result = self.completed_tool_run()
        # Inject corrupt history beyond the resource projection's append-time rejection.
        with (
            self.reopen().session() as storage,
            storage.transaction(),
            patch.object(
                import_module(type(storage.events).__module__),
                "project_resource_event",
                return_value=None,
            ),
        ):
            (invocation,) = storage.tool_invocations.list_for_run(result.run_id)
            event = storage.events.get_event(invocation.settlement_event_id)
            storage.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        for read in (
            lambda: self.job_page(result.job_id, after_sequence=2**62, page_limit=1),
            lambda: self.turn_page(after_sequence=2**62, page_limit=1),
        ):
            with self.assertRaises(FunctionToolReceiptsUnavailable):
                read()
        self.assertEqual(len(self.source.requests()), 2)

    def test_unsettled_dispatch_has_no_receipt_and_inspection_never_resumes_it(self):
        self.arrange_host()
        get, lost = self.journal._read_record, []
        prepared = self.callbacks._local_executor._prepared
        ((binding, (resolved, reader)),) = prepared.items()
        handler = Mock(wraps=resolved.handler.handler)
        observed = replace(resolved, handler=replace(resolved.handler, handler=handler))
        self.enterContext(patch.dict(prepared, {binding: (observed, reader)}))

        def lose(invocation_id, *, phase=None):
            record = get(invocation_id, phase=phase)
            if record is not None and record.dispatch_event_id is not None:
                lost.append(invocation_id)
                raise RuntimeError("synthetic dispatch acknowledgement loss")
            return record

        with (
            patch.object(self.journal, "_read_record", lose),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute_responses([self.tool_proposal(), FINAL])
        # Both acknowledgement and failure classification can inspect the same
        # dispatch; neither observation may resume the protected effect.
        self.assertTrue(lost)
        self.assertEqual(len(set(lost)), 1)
        handler.assert_not_called()
        terminal = fail_unpublished_function_tool_turn(self.sessions, self.turn, unknown=True)
        self.assertEqual(terminal.state.value, "outcome_unknown")
        self.assertEqual(self.job_page(self.claim.job.id).known_attempt_count, 0)
        page = self.turn_page()
        self.assertEqual(page["run_classification"], "outcome_unknown")
        self.assertEqual(page["items"], ())
        self.assertEqual(page["known_unsuccessful_count"], 0)
        self.assertEqual(len(self.source.requests()), 1)
        handler.assert_not_called()


class SQLiteReceiptPageTests(SelectedReceiptPageContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLReceiptPageTests(SelectedReceiptPageContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
