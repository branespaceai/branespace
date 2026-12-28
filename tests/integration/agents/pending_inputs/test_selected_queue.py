"""Authenticated personal queue to registered history worker on selected storage.

The native database is an explicitly composed disposable proof, not startup
provider admission. Queue polling is advanced deterministically; accepted turns
execute through the ordinary registered Engine and model worker.
"""

import json
import os
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.composition import AppAgentRunCommand
from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.runs.core import revoke_agent_run_model_authority
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.session_workers import test_selected_storage as worker_fixture
from tests.integration.agents.sessions import http_session_fixtures as http

TOKEN = "synthetic-personal-queue-token"
ORIGIN = "http://127.0.0.1:18873"


class SelectedQueueContract:
    prepare = worker_fixture.PersonalWorkerContract.prepare
    activate = worker_fixture.PersonalWorkerContract.activate
    load_runtime = worker_fixture.PersonalWorkerContract.load_runtime

    @contextmanager
    def client(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        if provider.expected_history != history:
            provider = replace(provider, expected_history=history)
        authority = f"app_home:{self.home.resolve()}"
        generation = new_worker_generation_id()
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority,
        )
        presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority,
            host_generation_id=generation,
        )
        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=self.roots, storage_provider=provider
        )
        command = AppAgentRunCommand(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_loading_result=self.load_runtime(provider),
            storage_provider=provider,
        )
        worker = AgentSessionWorker(
            service=service,
            command=command,
            authority_scope=authority,
            generation_id=generation,
            poll_seconds=0.01,
        )
        sessions = AppAgentSessionEndpoint(service=service, worker=worker)
        tools = AppFunctionToolWebEndpoint(
            storage_provider=provider,
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=generation)
            ),
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=ORIGIN,
            computer_process_gates=None,
        )
        queue = AppPendingInputEndpoint(
            home=self.home,
            session=sessions,
            function_tools=tools,
            routing=None,
            execution=service._execution,
        )
        services = replace(
            http.route_services(
                sessions,
                verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=TOKEN, authority_scope=authority
                ),
            ),
            pending_input_endpoint=queue,
            lifespan_startup_service=worker,
        )
        try:
            with TestClient(create_asgi_app(services=services)) as client:
                yield SimpleNamespace(
                    client=client,
                    queue=queue,
                    sessions=sessions,
                    service=service,
                    headers={
                        "Authorization": f"Bearer {TOKEN}",
                        "Origin": ORIGIN,
                        "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
                    },
                )
        finally:
            queue.close()
            tools.close()
            registry.close()

    def create(self, harness):
        response = harness.client.post(
            http.PATH, headers=harness.headers | {"Idempotency-Key": "create"}, json={}
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["session"]["session_id"]

    def command(self, text):
        return dict(
            input_id=str(uuid4()),
            mode="queue",
            family="ordinary",
            submission=dict(
                preset_id=self.preset.preset_id,
                preset_revision=self.preset.revision,
                goal=[dict(type="text", text=text)],
            ),
        )

    def request(self, harness, session_id, method="GET", suffix="", *, body=None, status=200):
        response = harness.client.request(
            method,
            f"{http.PATH}/{session_id}/inputs{suffix}",
            headers=harness.headers,
            json=body,
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def edit(self, harness, session_id, input_id, action, **changes):
        snapshot = self.request(harness, session_id)
        item = next(item for item in snapshot["items"] if item["input_id"] == input_id)
        return self.request(
            harness,
            session_id,
            "POST",
            "/" + input_id,
            body=dict(revision=item["revision"], action=action, **changes),
        )

    def receipt(self, harness, session_id, input_id):
        response = harness.client.get(
            f"{http.PATH}/{session_id}/turn-submission",
            params={"agent_provider_id": worker_fixture.plugins.EXTERNAL_AGENT_PROVIDER_ID},
            headers=harness.headers | {"Idempotency-Key": "pending-input-" + input_id},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["turn_id"]

    def dispatch(self, harness, session_id, input_id):
        claimed = harness.queue.service.claim(session_id)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.input_id, input_id)
        harness.queue._dispatch(claimed)
        turn_id = self.receipt(harness, session_id, input_id)
        self.assertIsNotNone(turn_id)
        return turn_id

    def wait_for_turn(self, harness, session_id, turn_id, *, state="completed"):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            response = harness.client.get(f"{http.PATH}/{session_id}", headers=harness.headers)
            self.assertEqual(response.status_code, 200, response.text)
            turn = next(item for item in response.json()["turns"] if item["turn_id"] == turn_id)
            if turn["state"] == state:
                if state == "completed":
                    self.assertEqual(turn["output_text_blocks"], ["captured history"])
                return turn
            self.assertIn(turn["state"], {"queued", "running"}, turn)
            time.sleep(0.02)
        self.fail(f"ordinary worker did not reach {state}: {turn}")

    def calls(self):
        if not self.call_log.exists():
            return []
        return [json.loads(line) for line in self.call_log.read_text().splitlines()]

    def durable_state(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events()
        objects = tuple(
            sorted(
                (str(path.relative_to(self.home)), path.read_bytes())
                for path in (self.home / "objects").rglob("*")
                if path.is_file()
            )
        )
        return events, objects

    def test_restart_pauses_until_authenticated_resume_retaining_captured_profile(self):
        self.prepare()
        captured = self.preset
        command = self.command("Resume the captured prompt")
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            self.request(harness, session_id, "POST", body=command, status=202)
            old_headers = dict(harness.headers)
        self.preset = create_agent_run_composition_preset(
            home=self.home,
            storage_provider=self.provider,
            display_name="A different current selection",
            agent_provider_id=worker_fixture.plugins.EXTERNAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=worker_fixture.plugins.EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=worker_fixture.plugins.MODEL_PROVIDER_ID,
            model_provider_plugin_id=worker_fixture.plugins.MODEL_PLUGIN_ID,
            model_id=worker_fixture.plugins.MODEL_ID,
            command_origin="local.cli",
            actor_id="local.node.operator",
        ).preset
        self.assertNotEqual(self.preset.preset_id, captured.preset_id)
        with self.client(self.reopen()) as harness:
            harness.queue.service.recover()
            snapshot = self.request(harness, session_id)
            self.assertTrue(snapshot["control"]["paused"])
            self.assertIsNone(harness.queue.service.claim(session_id))
            self.assertEqual(self.calls(), [])
            body = dict(revision=snapshot["control"]["revision"], paused=False)
            stale = harness.client.post(
                f"{http.PATH}/{session_id}/inputs/control", headers=old_headers, json=body
            )
            self.assertEqual(stale.status_code, 503, stale.text)
            resumed = self.request(harness, session_id, "POST", "/control", body=body)
            self.assertFalse(resumed["control"]["paused"])
            self.assertEqual(resumed["items"][0]["command"]["preset_id"], captured.preset_id)
            self.assertEqual(resumed["items"][0]["command"]["preset_revision"], captured.revision)
            turn_id = self.dispatch(harness, session_id, command["input_id"])
            turn = self.wait_for_turn(harness, session_id, turn_id)
            self.assertEqual(turn["selection"]["preset_id"], captured.preset_id)
            self.assertEqual(turn["selection"]["preset_revision"], captured.revision)
        self.assertEqual(len(self.calls()), 1)

    def test_lost_handoff_acknowledgement_keeps_one_accepted_turn_without_replay(self):
        self.prepare()
        command = self.command("Accepted exactly once")
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            self.request(harness, session_id, "POST", body=command, status=202)
            accepted = harness.sessions.submit_turn

            def lose_acknowledgement(**arguments):
                accepted(**arguments)
                raise RuntimeError("synthetic lost handoff acknowledgement")

            with patch.object(
                harness.sessions, "submit_turn", side_effect=lose_acknowledgement
            ) as call:
                turn_id = self.dispatch(harness, session_id, command["input_id"])
                self.assertEqual(call.call_count, 1)
            self.wait_for_turn(harness, session_id, turn_id)
        with self.client(self.reopen()) as harness:
            harness.queue.service.recover()
            self.assertEqual(self.receipt(harness, session_id, command["input_id"]), turn_id)
            self.assertIsNone(harness.queue.service.claim(session_id))
            self.request(harness, session_id, "POST", body=command, status=202)
            self.assertIsNone(harness.queue.service.claim(session_id))
            self.assertEqual(
                harness.service.get_session(session_id=session_id).summary.turn_count, 1
            )
        self.assertEqual(len(self.calls()), 1)

    def test_revoked_model_grant_prevents_queued_prompt_egress(self):
        self.prepare()
        command = self.command("Do not transmit after revocation")
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            self.request(harness, session_id, "POST", body=command, status=202)
            revoked = revoke_agent_run_model_authority(
                home=self.home,
                storage_provider=self.provider,
                runtime_snapshot=self.load_runtime(self.provider),
                plugin_source_roots=self.roots,
                command_origin="local.http",
                actor_id="local.node.operator",
                agent_provider_id=worker_fixture.plugins.EXTERNAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=worker_fixture.plugins.EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=worker_fixture.plugins.MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=worker_fixture.plugins.MODEL_PLUGIN_ID,
                model_id=worker_fixture.plugins.MODEL_ID,
                execution_profile=worker_fixture.PROFILE,
            )
            self.assertFalse(revoked.conjunction_active)
            claimed = harness.queue.service.claim(session_id)
            self.assertIsNotNone(claimed)
            harness.queue._dispatch(claimed)
            turn_id = self.receipt(harness, session_id, command["input_id"])
            if turn_id is not None:
                self.wait_for_turn(harness, session_id, turn_id, state="failed")
            snapshot = self.request(harness, session_id)
            self.assertTrue(snapshot["control"]["paused"])
            self.assertEqual(snapshot["items"][0]["state"], "held")
            self.assertIsNone(harness.queue.service.claim(session_id))
        self.assertEqual(self.calls(), [])


class SQLiteQueueSnapshotObservationTests(unittest.TestCase):
    def _personal_turns(self):
        from tests.integration.substrate.persistence.test_personal_turn_storage import (
            SQLitePersonalTurnTests,
        )

        fixture = SQLitePersonalTurnTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        return fixture

    def test_reused_busy_turn_still_requires_personal_execution_scope(self):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )
        from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE

        fixture = self._personal_turns()
        turn = fixture.create(
            FUNCTION_TOOLS_PROFILE,
            origin="remote.channel",
            actor="remote.channel:" + "a" * 64,
            claim_generation=str(uuid4()),
        )
        inputs = PendingInputs(fixture.home, execution=PersonalExecutionStorage(fixture.storage))
        with self.assertRaisesRegex(AgentSessionTurnValidationError, "outside the personal"):
            inputs.snapshot(turn.conversation_id)


class SQLiteSelectedQueueTests(SelectedQueueContract, unittest.TestCase):
    def test_http_update_pause_refuses_unadmitted_prompt_then_resumes_without_replay(self):
        self.prepare()
        command = self.command("A new prompt refused before update admission")
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            gate = harness.client.app.state.http_update_admission
            hold = gate.pause_for_update()
            before = self.durable_state()
            refused = self.request(harness, session_id, "POST", body=command, status=503)
            self.assertEqual(refused["code"], "runtime_update_pending")
            self.assertEqual(self.durable_state(), before)
            self.assertEqual(self.request(harness, session_id)["items"], [])
            self.assertTrue(gate.seal_for_update(hold))
            gate.resume_after_update(hold)
            # This standalone provider has no shared commit publisher. Park
            # the queue before submission so its successful HTTP command must
            # wake it; racing the initial poll must not make this test pass.
            self.assertIsNone(harness.queue._unsubscribe)
            idle = Event()
            original_wait = harness.queue._wake.wait

            def wait(timeout=None):
                idle.set()
                return original_wait(timeout)

            with patch.object(harness.queue._wake, "wait", wait):
                harness.queue.start()
                self.assertTrue(idle.wait(5))
                self.request(harness, session_id, "POST", body=command, status=202)
            deadline = time.monotonic() + 5
            turn_id = None
            while time.monotonic() < deadline:
                turn_id = self.receipt(harness, session_id, command["input_id"])
                if turn_id is not None:
                    break
                time.sleep(0.02)
            self.assertIsNotNone(turn_id)
            self.wait_for_turn(harness, session_id, turn_id)
        with self.client(self.reopen()) as harness:
            self.assertEqual(self.receipt(harness, session_id, command["input_id"]), turn_id)
            self.assertEqual(
                harness.service.get_session(session_id=session_id).summary.turn_count, 1
            )
        self.assertEqual(len(self.calls()), 1)

    def test_update_pause_preserves_prompt_until_background_handoff_and_restart(self):
        self.prepare()
        command = self.command("A queued prompt held for the update")
        with self.client(self.provider) as harness:
            harness.queue.start()
            session_id = self.create(harness)
            hold = harness.queue.pause_for_update()
            before = self.request(harness, session_id, "POST", body=command, status=202)
            harness.queue._poll_once()
            self.assertTrue(harness.queue.update_pause_settled(hold))
            self.assertEqual(self.request(harness, session_id), before)
            self.assertEqual(self.calls(), [])
            harness.queue.resume_after_update(hold)
            deadline = time.monotonic() + 10
            turn_id = None
            while time.monotonic() < deadline:
                turn_id = self.receipt(harness, session_id, command["input_id"])
                if turn_id is not None:
                    break
                time.sleep(0.02)
            self.assertIsNotNone(turn_id)
            self.wait_for_turn(harness, session_id, turn_id)
            hold = harness.queue.pause_for_update()
            deadline = time.monotonic() + 5
            while not harness.queue.update_pause_settled(hold) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(harness.queue.update_pause_settled(hold))
            harness.queue.resume_after_update(hold)
        with self.client(self.reopen()) as harness:
            harness.queue.start()
            harness.queue._poll_once()
            self.assertEqual(self.receipt(harness, session_id, command["input_id"]), turn_id)
            self.assertEqual(self.request(harness, session_id)["items"], [])
            self.assertEqual(
                harness.service.get_session(session_id=session_id).summary.turn_count, 1
            )
        self.assertEqual(len(self.calls()), 1)

    setUp = worker_fixture.runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = worker_fixture.native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedQueueTests(SelectedQueueContract, unittest.TestCase):
    setUp = worker_fixture.native.PostgreSQLConversationStorageTests.setUp
    reopen = worker_fixture.native.PostgreSQLConversationStorageTests.reopen


def assert_checked_command_batch(case):
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.substrate.objects import ObjectId

    first = case.record()
    expected, records = [], []
    for index in range(5):
        command = json.loads(case.input_content)
        command["submission"]["goal"][0]["text"] += f" {index}"
        raw = canonical_json_bytes(command)
        item = replace(
            first,
            position=index + 1,
            input_id=str(uuid4()),
            command_object_id=ObjectId.from_bytes(raw).value,
        )
        with case.transaction() as (_, store, __):
            store.put(item, content=raw)
        expected.append(command)
        records.append(item)
    with (
        case.storage.session(readonly=True) as session,
        session.read_snapshot(),
        session.personal_inputs.reader(case.principal) as reader,
    ):
        ordered = tuple(reversed(records))
        case.assertEqual(reader.checked_commands(ordered), tuple(reversed(expected)))
        case.assertEqual(
            reader.checked_commands((records[1], records[0], records[1])),
            (expected[1], expected[0], expected[1]),
        )
        with case.assertRaises(PendingInputConflict):
            reader.checked_commands((records[0], replace(records[1], revision=2)))
        case.assertEqual(reader.checked_commands(()), ())


def assert_idle_pending_work_observation(case):
    inputs = PendingInputs(
        case.home, execution=PersonalExecutionStorage(case.storage, _legacy_allowed=True)
    )
    case.addCleanup(inputs.close)
    acquisitions = []
    original = inputs.transaction

    @contextmanager
    def observed_transaction(**kwargs):
        acquisitions.append(kwargs.get("readonly", False))
        with original(**kwargs) as store:
            yield store

    with patch.object(inputs, "transaction", observed_transaction):
        case.assertEqual(inputs.poll_sessions(), ())
        case.assertEqual(acquisitions, [])
        record = case.record()
        with case.transaction() as (_, writer, __):
            writer.put(record, content=case.input_content)
        acquisitions.clear()
        case.assertEqual(inputs.poll_sessions(), (record.session_id,))
        case.assertEqual(acquisitions, [False])
        with case.transaction() as (_, writer, __):
            held = writer.advance(record, state="held", reason="handoff_interrupted")
        with inputs.transaction(readonly=True) as reader:
            case.assertFalse(reader.has_work_candidates())
            case.assertEqual(reader.list(record.session_id), (held,))
        with case.assertRaises(TransactionScopeError):
            reader.has_work_candidates()
        acquisitions.clear()
        finished, results, errors = Event(), [], []

        def read():
            try:
                results.append(inputs.poll_sessions())
            except BaseException as error:
                errors.append(error)
            finally:
                finished.set()

        thread = Thread(target=read)
        try:
            with case.storage.session() as session, session.transaction():
                thread.start()
                read_during_writer = finished.wait(2)
        finally:
            thread.join(10)
        case.assertFalse(thread.is_alive())
        case.assertTrue(read_during_writer, "Idle input inventory waited for write admission.")
        case.assertEqual(errors, [])
        case.assertEqual(results, [()])
        case.assertEqual(acquisitions, [])
        with case.transaction() as (_, writer, __):
            writer.advance(held, state="removed")
        acquisitions.clear()
        case.assertEqual(inputs.poll_sessions(), ())
        case.assertEqual(acquisitions, [])
        new = case.record(record.session_id)
        with case.transaction() as (_, writer, __):
            writer.put(new, content=case.input_content)
        acquisitions.clear()
        case.assertEqual(inputs.poll_sessions(), (record.session_id,))
        case.assertEqual(acquisitions, [False])


def assert_pending_work_observation_rejects_corruption(case):
    inputs = PendingInputs(
        case.home, execution=PersonalExecutionStorage(case.storage, _legacy_allowed=True)
    )
    case.addCleanup(inputs.close)
    record = case.record()
    with case.transaction() as (session, writer, _):
        writer.put(record, content=case.input_content)
        case.fixture_execute(
            session,
            "UPDATE conversation_pending_inputs SET state = 'removed' WHERE input_id = "
            + case.placeholder,
            (record.input_id,),
        )
    with case.assertRaises(PendingInputConflict):
        inputs.poll_sessions()
    with case.transaction() as (session, _, __):
        case.fixture_execute(
            session,
            "UPDATE conversation_pending_inputs SET state = 'pending' WHERE input_id = "
            + case.placeholder,
            (record.input_id,),
        )
        session.events.append(
            event_type=INPUT_EVENT,
            source=INPUT_SOURCE,
            actor_id="local.node.operator",
            payload=dict(record.advance(state="removed").payload(), input_id=None),
        )
    # A malformed NULL identity is still a candidate, never the empty sentinel.
    with inputs.transaction(readonly=True) as reader:
        case.assertTrue(reader.has_work_candidates())
    with case.assertRaises(ValueError):
        inputs.poll_sessions()


def assert_pending_reader_requires_snapshot(case):
    with (
        case.assertRaises((TransactionScopeError, TransactionOutcomeUnknownError)) as failure,
        case.storage.session() as session,
        session.personal_inputs.reader(case.principal),
    ):
        case.fail("A reader without a caller snapshot was admitted.")
    # A refused native read can also retire the outer lease. It must retain
    # the scope refusal, not turn an arbitrary failure into a passing assertion.
    error, seen = failure.exception, set()
    while error is not None and id(error) not in seen:
        if isinstance(error, TransactionScopeError):
            return
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    case.fail("Missing snapshot did not produce a scope refusal.")
