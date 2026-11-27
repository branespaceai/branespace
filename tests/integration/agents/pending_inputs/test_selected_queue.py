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
from datetime import UTC, datetime, timedelta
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
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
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

    def test_scheduled_dispatch_executes_once_and_is_inspected_over_http(self):
        from branespace.app.services.agents.scheduling.service import ScheduledTasks
        from tests.integration.agents.pending_inputs.test_scheduled_tasks import Calendar

        self.prepare()
        now = datetime(2026, 10, 4, 9, tzinfo=UTC)
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            schedules = ScheduledTasks(
                self.home, Calendar(), execution=harness.service._execution, clock=lambda: now
            )
            body = self.command("Scheduled question")["submission"]
            schedules.save(
                schedule_id=str(uuid4()),
                expected_revision=0,
                active=True,
                definition=dict(
                    title="Scheduled HTTP proof",
                    provider_id="calendar.fixture",
                    rule=dict(
                        frequency="hourly",
                        timezone="UTC",
                        hour=9,
                        minute=0,
                        weekday=0,
                        monthday=1,
                        once_at="",
                    ),
                    conversation_mode="new",
                    family="ordinary",
                    submission=body,
                ),
            )
            now += timedelta(hours=1)
            (occurrence,) = schedules.claim_due()
            occurrence = schedules.bind_session(occurrence, session_id)
            headers = harness.headers | {"Idempotency-Key": "scheduled-" + occurrence.occurrence_id}
            path = f"{http.PATH}/{session_id}/turns"
            response = harness.client.post(path, headers=headers, json=body)
            self.assertEqual(response.status_code, 422, response.text)
            command = dict(
                session_id=session_id,
                idempotency_key=headers["Idempotency-Key"],
                authority_scope=f"app_home:{self.home}",
                preset_id=body["preset_id"],
                preset_revision=body["preset_revision"],
                model_id=None,
                text_blocks=tuple(block["text"] for block in body["goal"]),
            )
            accepted = harness.sessions.submit_turn(**command)
            turn_id = accepted.turn.turn_id
            self.wait_for_turn(harness, session_id, turn_id)
            schedules.reconcile()
            with schedules.transaction() as store:
                recorded = store.occurrence(occurrence.occurrence_id)
                self.assertEqual((recorded.state, recorded.turn_id), ("completed", turn_id))
            before = self.durable_state()
            duplicate = harness.sessions.submit_turn(**command)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.turn.turn_id, turn_id)
            self.assertEqual(self.durable_state(), before)
            self.assertEqual(len(self.calls()), 1)

            deletion_args = dict(
                session_id=session_id,
                command_origin="local.http",
                authority_scope=f"app_home:{self.home}",
            )
            harness.service.archive_session(
                **deletion_args, idempotency_key="completed-schedule-archive"
            )
            harness.service.delete_archived_session(
                **deletion_args, idempotency_key="completed-schedule-delete"
            )
            after = schedules.snapshot()[0]
            self.assertEqual(after["state"], "active")
            self.assertEqual(after["occurrences"][0]["state"], "completed")
            self.assertTrue(after["occurrences"][0]["conversation_deleted"])
            with schedules.transaction() as store:
                store.rebuild()
            self.assertEqual(schedules.snapshot()[0], after)
            self.assertEqual(len(self.calls()), 1)

    def test_http_edits_order_actual_worker_and_reloaded_receipts(self):
        self.prepare()
        removed, edited, first = (
            self.command("Remove this prompt"),
            self.command("Original prompt"),
            self.command("First question"),
        )
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            for command in (removed, edited, first):
                self.request(harness, session_id, "POST", body=command, status=202)
            self.edit(harness, session_id, removed["input_id"], "remove")
            self.edit(harness, session_id, edited["input_id"], "edit", text="Second question")
            self.request(
                harness,
                session_id,
                "POST",
                "/" + edited["input_id"],
                body=dict(revision=1, action="edit", text="Stale replacement"),
                status=409,
            )
            snapshot = self.edit(harness, session_id, first["input_id"], "earlier")
            self.assertEqual(
                [item["input_id"] for item in snapshot["items"]],
                [first["input_id"], edited["input_id"]],
            )
            first_turn = self.dispatch(harness, session_id, first["input_id"])
            self.wait_for_turn(harness, session_id, first_turn)
            second_turn = self.dispatch(harness, session_id, edited["input_id"])
            self.wait_for_turn(harness, session_id, second_turn)
            self.assertEqual(self.request(harness, session_id)["items"], [])
            duplicate = self.request(harness, session_id, "POST", body=first, status=202)
            self.assertEqual(duplicate["items"], [])
            forbidden = harness.client.post(
                f"{http.PATH}/{session_id}/turns",
                headers=harness.headers | {"Idempotency-Key": "pending-input-" + first["input_id"]},
                json=first["submission"],
            )
            self.assertEqual(forbidden.status_code, 422, forbidden.text)
        with self.client(self.reopen()) as harness:
            self.assertEqual(self.receipt(harness, session_id, first["input_id"]), first_turn)
            self.assertEqual(self.receipt(harness, session_id, edited["input_id"]), second_turn)
            self.assertEqual(self.request(harness, session_id)["items"], [])
            self.assertEqual(
                harness.service.get_session(session_id=session_id).summary.turn_count, 2
            )
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        worker_fixture.plugins._assert_blocks_appear_once_in_order(
            self,
            input_blocks=calls[1]["input"],
            required_blocks=(
                {"type": "text", "text": "First question"},
                {"type": "text", "text": "captured history"},
                {"type": "text", "text": "Second question"},
            ),
        )
        self.assertNotIn("Original prompt", repr(calls))
        self.assertNotIn("Remove this prompt", repr(calls))
        self.assertNotIn("Stale replacement", repr(calls))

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

    def test_invalid_authority_and_unsupported_partial_families_deny_before_cas(self):
        self.prepare()
        ordinary = self.command("Never capture unsupported intent")
        tool_body = dict(
            preset_id=self.preset.preset_id,
            expected_revision=self.preset.revision,
            goal=ordinary["submission"]["goal"],
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
        router_body = dict(tool_body)
        router_body["router_profile_id"] = router_body.pop("preset_id")
        cases = (
            dict(family="function_tools", submission=tool_body),
            dict(family="routing", submission=router_body),
            dict(
                mode="steer",
                family="steer",
                submission=dict(text="Steer"),
                target_turn_id=str(uuid4()),
            ),
            dict(
                submission=ordinary["submission"]
                | dict(sequential_preset_id=str(uuid4()), sequential_preset_revision=str(uuid4()))
            ),
            dict(
                submission=ordinary["submission"]
                | dict(
                    attachments=[
                        dict(
                            position=1,
                            artifact_id=str(uuid4()),
                            artifact_version_id=str(uuid4()),
                            content_object_id="a" * 64,
                            display_name="unavailable.txt",
                            media_type="text/plain",
                            size_bytes=1,
                        )
                    ]
                )
            ),
        )
        with self.client(self.provider) as harness:
            session_id = self.create(harness)
            before = self.durable_state()
            path = f"{http.PATH}/{session_id}/inputs"
            with patch.object(
                LocalObjectStore, "put", side_effect=AssertionError("CAS write")
            ) as put:
                for changes in (
                    {"Authorization": "Bearer invalid"},
                    {"Origin": "http://127.0.0.1:18874"},
                    {"Branespace-Presenter-Session-Id": str(uuid4())},
                ):
                    with self.subTest(authority=tuple(changes)):
                        reply = harness.client.post(
                            path, headers=harness.headers | changes, json=ordinary
                        )
                        self.assertIn(reply.status_code, {401, 403, 503}, reply.text)
                for changes in cases:
                    with self.subTest(family=changes.get("family", "ordinary")):
                        reply = harness.client.post(
                            path,
                            headers=harness.headers,
                            json=ordinary | changes | {"input_id": str(uuid4())},
                        )
                        self.assertIn(reply.status_code, {409, 503}, reply.text)
                put.assert_not_called()
            self.assertEqual(self.durable_state(), before)
            self.assertEqual(self.request(harness, session_id)["items"], [])
        self.assertEqual(self.calls(), [])


class SQLiteQueueSnapshotObservationTests(unittest.TestCase):
    def test_creation_writes_conversation_and_content_relations_together(self):
        import sys

        from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
        from branespace.data_layer.common.agent_custody.graph_sets.command import write_graph
        from branespace.data_layer.common.agent_custody.graph_sets.write import (
            create_relation_projections,
        )
        from tests.integration.agents.pending_inputs.test_http_queue import QueuePromptDomainTests

        fixture = QueuePromptDomainTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        record = fixture.record()
        batches = []

        def trace(frame, event, arg):
            if event == "call" and frame.f_code is create_relation_projections.__code__:
                batches.append(
                    tuple(item.draft.relation_type for item in frame.f_locals["projections"])
                )
            elif (
                event == "return"
                and frame.f_code is write_graph.__code__
                and isinstance(arg, tuple)
            ):
                batches.append(
                    tuple(draft.relation_type for _, draft, _ in frame.f_locals["links"])
                )

        execution = PersonalExecutionStorage(
            fixture.storage, expected_history=fixture.storage.expected_history
        )
        with personal_turn_session(execution) as current:
            store = current.session.personal_inputs.bound(current.principal_scope, current.scope)
            prior = sys.getprofile()
            sys.setprofile(trace)
            try:
                self.assertEqual(store.put(record, content=fixture.input_content), record)
            finally:
                sys.setprofile(prior)
        expected = (
            "core.conversation.pending_input.conversation",
            "core.conversation.pending_input.content",
        )
        self.assertIn(expected, batches)
        with fixture.transaction() as (_, store, __):
            self.assertEqual(store.get(record.input_id), record)

    def test_reused_busy_turn_still_requires_personal_execution_scope(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )
        from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
        from tests.integration.substrate.persistence.test_personal_turn_storage import (
            SQLitePersonalTurnTests,
        )

        fixture = SQLitePersonalTurnTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        turn = fixture.create(
            FUNCTION_TOOLS_PROFILE,
            origin="remote.channel",
            actor="remote.channel:" + "a" * 64,
            claim_generation=str(uuid4()),
        )
        inputs = PendingInputs(fixture.home, execution=PersonalExecutionStorage(fixture.storage))
        with self.assertRaisesRegex(AgentSessionTurnValidationError, "outside the personal"):
            inputs.snapshot(turn.conversation_id)

    def test_snapshot_reads_each_turn_once_and_observes_the_next_transition(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from branespace.data_layer.sqlite.agents.conversation_turns.personal import (
            SQLitePersonalTurnStore,
        )
        from tests.integration.substrate.persistence.test_personal_turn_storage import (
            SQLitePersonalTurnTests,
        )

        fixture = SQLitePersonalTurnTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        turn = fixture.create()
        inputs = PendingInputs(fixture.home, execution=PersonalExecutionStorage(fixture.storage))
        reads = []
        original = SQLitePersonalTurnStore._read

        def observe(store, turn_id, *args, **kwargs):
            record = original(store, turn_id, *args, **kwargs)
            reads.append(record)
            return record

        with patch.object(SQLitePersonalTurnStore, "_read", observe):
            self.assertEqual(inputs.snapshot(turn.conversation_id)["items"], [])
            self.assertEqual(reads, [turn])
            self.assertEqual(inputs.snapshot(turn.conversation_id)["items"], [])
            self.assertEqual(reads, [turn, turn])
            terminal = fixture._cancel_for_history(turn)
            reads.clear()
            result = inputs.snapshot(turn.conversation_id)
            self.assertTrue(result["control"]["paused"])
            # Reconciliation observes the turn again in its fresh writer. The
            # fixed control writer changes no turn facts; its response uses the
            # confirmed control and turn set from that same transaction.
            self.assertEqual(reads, [terminal, terminal])
            reads.clear()
            self.assertEqual(inputs.snapshot(turn.conversation_id)["items"], [])
            self.assertEqual(reads, [terminal])


class SQLiteSelectedQueueTests(SelectedQueueContract, unittest.TestCase):
    def test_ordinary_writer_leaves_terminal_receipts_to_its_registered_readers(self):
        from branespace.data_layer.common.agent_custody.terminal.validation import (
            closing_command_rows,
        )

        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            history = reader.history.current()
        with (
            self.provider.phase_session(readonly=False, expected_history=history) as owner,
            owner.admitted_transaction() as (session, scope, _history),
        ):
            self.assertFalse(hasattr(session, "_fact_components"))
            self.assertIs(session.read_terminal_run_receipt(None, scope=scope), NotImplemented)
            writer = SimpleNamespace(
                transactions=session.transactions, connection=session._connection
            )
            self.assertIs(closing_command_rows(writer, None, None, (), 1), NotImplemented)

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
