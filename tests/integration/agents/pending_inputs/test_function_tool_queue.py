"""Queue admission and HTTP receipt recovery retain the real MCP approval ceremony."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionError
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionTurnSubmissionResponse,
)
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_intake,
    test_profile,
)
from tests.integration.agents.function_tool_preparation.submissions import test_submission as worker
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    _HttpControls,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import services
from tests.integration.agents.routing import test_web_handoff as routing_fixture
from tests.support.agents.inputs.routing import persist_synthetic_router
from tests.support.http.fakes import FakeAuthorityVerifier


class QueuedFunctionToolHttpTests(unittest.TestCase):
    def claimed_tool_request(self):
        f = worker.FunctionToolHostedWebEndpointTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        session = AppAgentSessionEndpoint(service=f.f.f.sessions, worker=None)
        queue = AppPendingInputEndpoint(
            home=f.h.home, session=session, function_tools=f.endpoint, routing=None
        )
        self.addCleanup(queue.close)
        sid = f.f.f.session_id
        record = f.f.roles.profile.record
        queue.enqueue(
            session_id=sid,
            input_id=str(uuid4()),
            mode="queue",
            family="function_tools",
            target_turn_id=None,
            surface=f.surface,
            submission=dict(
                preset_id=record.preset_id,
                expected_revision=record.revision,
                goal=[dict(type="text", text="Use the selected tool.")],
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ),
        )
        return f, queue, sid, queue.service.claim(sid)

    def test_database_capacity_refusal_holds_the_prompt_without_dispatching_it_again(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        f, queue, sid, claim = self.claimed_tool_request()
        with patch.object(
            function_tool_preparation,
            "prepare_function_tool_profile",
            side_effect=TransactionAdmissionBusy(),
        ) as prepare:
            queue._dispatch(claim)
            after = queue.snapshot(session_id=sid)
            self.assertEqual(after["items"][0]["reason"], "profile_preparation_storage_busy")
            self.assertEqual(after["items"][0]["state"], "held")
            self.assertTrue(after["control"]["paused"])
            self.assertIsNone(queue.service.claim(sid))
            self.assertEqual(prepare.call_count, 1)
        self.assertEqual(f.f.f.sessions.get_session(session_id=sid).turns, ())

    def test_slow_preparation_keeps_the_claim_until_one_turn_is_accepted(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_web as web

        f, queue, sid, claim = self.claimed_tool_request()
        entered, release = Event(), Event()
        prepare = web.prepare_function_tool_web_roles

        @contextmanager
        def delayed(**options):
            entered.set()
            self.assertTrue(release.wait(10))
            with prepare(**options) as roles:
                yield roles

        with (
            patch.object(web, "prepare_function_tool_web_roles", delayed),
            patch.object(web, "_MAX_WAIT_MS", 0),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            dispatch = pool.submit(queue._dispatch, claim)
            try:
                self.assertTrue(entered.wait(10))
                before = queue.snapshot(session_id=sid)
                self.assertEqual(before["items"][0]["state"], "dispatching")
                self.assertFalse(before["control"]["paused"])
            finally:
                release.set()
            dispatch.result(timeout=10)
        after = queue.snapshot(session_id=sid)
        self.assertEqual(after["items"][0]["state"], "running")
        self.assertFalse(after["control"]["paused"])
        self.assertEqual(len(f.f.f.sessions.get_session(session_id=sid).turns), 1)
        self.assertEqual(len(f.endpoint._owners), 1)

    def test_routed_queue_receipt_is_readable_but_its_key_cannot_submit_or_cancel(self):
        f = routing_fixture.RoutingHttpTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        persist_synthetic_router(f.f.service, f.f.profile)
        queue = AppPendingInputEndpoint(
            home=f.f.service.app_home,
            session=f.f.sessions,
            function_tools=f.f.tools,
            routing=f.f.owner,
        )
        self.addCleanup(queue.close)
        input_id = str(uuid4())
        queue.enqueue(
            session_id=f.f.session,
            input_id=input_id,
            mode="queue",
            family="routing",
            submission=f.body,
            target_turn_id=None,
            surface=f.f.surface,
        )
        queue._dispatch(queue.service.claim(f.f.session))
        self.assertTrue(f.f.started.wait(5))
        f.f.release.set()
        with f.f.owner._lock:
            threads = [thread for _, thread, _ in f.f.owner._owners.values()]
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())
        final = f.f.owner.read_submission(
            session_id=f.f.session,
            idempotency_key="pending-input-" + input_id,
            **f.f.surface,
        )
        headers = f.headers | {"Idempotency-Key": "pending-input-" + input_id}
        read = f.client.get(f.path + "/submission", headers=headers)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.headers["cache-control"], "no-store")
        self.assertEqual(
            read.json()["submission"]["turn"]["turn_id"], final["submission"].turn.turn_id
        )
        self.assertEqual(f.client.post(f.path, headers=headers, json=f.body).status_code, 422)
        cancel = f.client.post(f.path + "/" + final["attempt_id"] + "/cancel", headers=headers)
        self.assertEqual(cancel.status_code, 422)
        self.assertEqual(len(f.f.calls), 1)

    def test_queue_to_receipt_to_signed_mcp_approval_and_completed_turn(self):
        f = worker.FunctionToolHostedWebEndpointTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        original_tools = f.endpoint
        session = AppAgentSessionEndpoint(service=f.f.f.sessions, worker=None)
        queue = AppPendingInputEndpoint(
            home=f.h.home, session=session, function_tools=original_tools, routing=None
        )
        self.addCleanup(queue.close)
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=f.surface["authority_scope"]
                        ),
                    ),
                    function_tool_web_endpoint=original_tools,
                    agent_session_endpoint=session,
                    pending_input_endpoint=queue,
                )
            )
        )
        self.addCleanup(client.close)
        controls = _HttpControls(f, client)
        f.endpoint = controls
        input_id = str(uuid4())
        path = f"/api/v1/agent-sessions/{f.f.f.session_id}"
        headers = controls.headers(dict(f.surface), mutation=True)
        receipt_headers = headers | {"Idempotency-Key": "pending-input-" + input_id}

        def submit(**changes):
            command = (
                dict(
                    preset_id=f.f.roles.profile.record.preset_id,
                    expected_revision=f.f.roles.profile.record.revision,
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                    goal=[
                        dict(type="text", text=text)
                        for text in changes.pop(
                            "text_blocks", ("Use the selected tool, then answer.",)
                        )
                    ],
                )
                | changes
            )
            blocked = client.post(
                path + "/function-tool-turns", headers=receipt_headers, json=command
            )
            self.assertEqual(blocked.status_code, 422)
            controls.request(
                "POST",
                path + "/inputs",
                headers=headers,
                json=dict(
                    input_id=input_id,
                    mode="queue",
                    family="function_tools",
                    submission=command,
                ),
            )
            if item := queue.service.claim(f.f.f.session_id):
                queue._dispatch(item)
            snapshot = controls.request("GET", path + "/inputs", headers=headers)
            self.assertEqual(snapshot["items"][0]["state"], "running")
            receipt = controls.request(
                "GET", path + "/function-tool-turns/submission", headers=receipt_headers
            )
            self.assertEqual(receipt["state"], "accepted")
            self.assertEqual(
                snapshot["items"][0]["turn_id"], receipt["submission"]["turn"]["turn_id"]
            )
            # A matching queue identity alone cannot borrow another presenter's owner.
            rejected = client.get(
                path + "/function-tool-turns/submission",
                headers=receipt_headers
                | {
                    "Branespace-Presenter-Session-Id": str(uuid4()),
                },
            )
            self.assertEqual(rejected.status_code, 503)
            return AgentSessionTurnSubmissionResponse.model_validate(receipt["submission"])

        f.submit = submit
        # This drives the actual model/tool/model worker and local MCP server.
        # Its assertions prove zero MCP calls before explicit signed consent,
        # one afterwards, exact proof binding, and a completed canonical turn.
        from branespace.app.services.agents.sessions.personal.function_tools import submit_turn
        from branespace.data_layer.sqlite.runtime.history import (
            SQLiteHistoryStore,
            _read_current_admission,
        )
        from tests.support.agents.performance.timer import StageTimer

        timer = StageTimer()
        timer.watch(submit_turn, kind="stage", label="tool_submission")
        timer.watch(SQLiteHistoryStore._heads, kind="count", label="history_reconstruction")
        timer.watch(_read_current_admission, kind="count", label="current_admission")
        with timer:
            f.exercise_hosted_tool_worker(retire=False)
        calls = {
            row["boundary"]: row["calls"]
            for row in timer.snapshot()["calls"]
            if row["stage"] == "tool_submission" and row["kind"] == "count"
        }
        self.assertGreater(calls.get("current_admission", 0), 0)
        self.assertEqual(calls.get("history_reconstruction", 0), 0)
        self.assertEqual(queue.snapshot(session_id=f.f.f.session_id)["items"], [])
        self.assertEqual(
            f.f.f.sessions.get_session(session_id=f.f.f.session_id).summary.turn_count, 1
        )


class QueuedAgentIntakeTests(fixture.ProfileFixture, unittest.TestCase):
    engine = "sqlite"
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen
    authority = test_intake.IntakeContract.authority
    command = test_intake.IntakeContract.command
    arrange_intake = test_intake.IntakeContract.arrange_intake
    web_roles = test_intake.IntakeContract.web_roles
    submit_web = test_intake.IntakeContract.submit_web

    def arrange(self):
        self.arrange_intake()
        roles, _ = self.web_roles()
        # Full-schema queue admission; its hosted worker uses selected intake.
        self.queue = PendingInputs(
            self.home, execution=replace(self.sessions._execution, _legacy_allowed=True)
        )
        self.addCleanup(self.queue.close)
        command = dict(
            family="function_tools",
            submission=dict(
                preset_id=roles.profile.record.preset_id,
                expected_revision=roles.profile.record.revision,
                goal=[dict(type="text", text=t) for t in self.intake["text_blocks"]],
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ),
            surface=dict(
                authority_scope=roles._surface.authority_scope,
                shell_origin=roles._surface.shell_origin,
                presenter_session_id=roles._surface.presenter_session_id,
            ),
        )
        item = self.queue.enqueue(
            session_id=self.intake["session_id"],
            input_id=str(uuid4()),
            mode="queue",
            command=command,
        )
        self.parent = self.queue.claim(item.session_id)
        self.request = FunctionToolCommand.from_payload(command)
        self.intake.update(
            idempotency_key="pending-input-" + item.input_id,
            _pending_input_request=self.request,
        )
        return roles

    def test_acceptance_links_queue_without_separate_acknowledgement(self):
        roles = self.arrange()
        result, claimed = self.submit_web(roles)
        self.assertEqual(claimed.state.value, "running")
        with self.queue.transaction(readonly=True) as store:
            linked = store.get(self.parent.input_id)
        self.assertEqual((linked.state, linked.turn_id), ("running", result.turn.turn_id))
        before = self.events()
        with self.assertRaises(AgentSessionError):
            self.submit_web(roles)
        self.assertEqual(self.events(), before)
        self.queue.recover()
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(store.get(self.parent.input_id), linked)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_changed_intent_or_missing_claim_cannot_borrow_the_queue_key(self):
        roles = self.arrange()
        before = self.events()
        for changed in (
            replace(self.request, computer_allowance=2),
            replace(self.request, delegation_lifetime_seconds=601),
            replace(self.request, expected_revision="rev_" + uuid4().hex),
            replace(self.request, text_blocks=("Different instructions.",)),
            replace(
                self.request,
                read_requests=(
                    CapturedReadRequest(
                        str(uuid4()),
                        1,
                        (b'{"query":"changed"}',),
                    ),
                ),
                read_requests_present=True,
            ),
            replace(self.request, authority_scope="app_home:/another/home"),
            None,
        ):
            with self.subTest(request=type(changed).__name__):
                self.intake["_pending_input_request"] = changed
                with self.assertRaises(AgentSessionError):
                    self.submit_web(roles)
                self.assertEqual(self.events(), before)
        self.intake["_pending_input_request"] = self.request
        self.queue.hold(self.parent, "fixture_refusal")
        before = self.events()
        with self.assertRaises(AgentSessionError):
            self.submit_web(roles)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.sessions.get_session(session_id=self.parent.session_id).turns, ())

    def test_interrupted_queue_link_rolls_back_turn_and_receipt(self):
        roles = self.arrange()
        with self.queue.transaction() as store:
            store_type = type(store)
        advance, reached = store_type.advance, []

        def interrupted(store, record, **changes):
            result = advance(store, record, **changes)
            if changes.get("state") == "running":
                reached.append(result)
                raise OSError("injected before queue commit")
            return result

        before = self.events()
        with patch.object(store_type, "advance", interrupted), self.assertRaises(AgentSessionError):
            self.submit_web(roles)
        self.assertEqual(len(reached), 1)
        self.assertEqual(self.events(), before)
        with self.queue.transaction(readonly=True) as store:
            self.assertEqual(store.get(self.parent.input_id), self.parent)
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(result.turn.turn_id, claimed.turn_id)


class RoutingSettlementCompositionTests(unittest.TestCase):
    def fixture(self, *, offered=False):
        from tests.integration.agents.pending_inputs.test_routing_queue import RoutingQueueTests

        fixture = RoutingQueueTests()
        fixture.addCleanup = self.addCleanup
        return fixture, (fixture.offered_fixture() if offered else fixture.fixture())

    def test_claim_uses_one_queue_snapshot_without_a_preliminary_inventory(self):
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        _, (f, endpoint, identity) = self.fixture(offered=True)
        store_type = SQLitePersonalPendingInputStore
        with (
            patch.object(
                store_type, "snapshot_facts", autospec=True, side_effect=store_type.snapshot_facts
            ) as snapshots,
            patch.object(
                store_type, "list", autospec=True, side_effect=store_type.list
            ) as inventories,
            patch.object(
                store_type, "active_route", autospec=True, side_effect=store_type.active_route
            ) as active,
        ):
            sessions, first, (claimed, command) = endpoint._claim_inventory()
        self.assertEqual((sessions, first), ((f.session,), f.session))
        self.assertEqual((claimed.input_id, claimed.state), (identity, "dispatching"))
        self.assertEqual(command["family"], "routing")
        self.assertEqual(
            (snapshots.call_count, inventories.call_count, active.call_count), (1, 1, 1)
        )
        self.assertEqual(tuple(f.calls), ())

    def _unknown_receipt(self):
        from branespace.app.services.agents.routing.invocation import RoutingInvocationResult

        fixture, (f, endpoint, item) = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        claimed = endpoint.service.claim(f.session)
        endpoint._dispatch(claimed)
        self.assertTrue(f.started.wait(5))
        fixture.settle(f)
        return f, endpoint, item, claimed

    def test_unknown_receipt_returns_complete_readback_without_relisting_or_replay(self):
        from branespace.data_layer.sqlite.agents.pending_inputs.personal import (
            SQLitePersonalPendingInputStore,
        )

        f, endpoint, item, _ = self._unknown_receipt()
        store_type = SQLitePersonalPendingInputStore
        with (
            patch.object(
                store_type, "list", autospec=True, side_effect=store_type.list
            ) as inventories,
            patch.object(
                store_type,
                "route_by_request",
                autospec=True,
                side_effect=store_type.route_by_request,
            ) as routes,
        ):
            readback = endpoint._settle_routing(f.session, _return_readback=True)
        self.assertEqual(tuple(readback), (False, True, False))
        self.assertEqual((inventories.call_count, routes.call_count), (1, 1))
        with endpoint.service.transaction(readonly=True) as store:
            current = store.get(item.input_id)
            self.assertEqual((current.state, current.reason), ("held", "routing_outcome_unknown"))
            self.assertTrue(store.control(f.session)["paused"])
        self.assertIsNone(endpoint._settle_routing(f.session, claim=True))
        self.assertEqual(len(f.calls), 1)

    def test_settlement_rejects_changed_queue_relation_before_using_the_route_receipt(self):
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict

        for foreign in (False, True):
            with self.subTest(foreign=foreign):
                fixture, (f, endpoint, _) = self.fixture()
                claimed = endpoint.service.claim(f.session)
                fixture.damage_input(f, claimed, fact="relation", foreign=foreign)
                with self.assertRaises(PendingInputConflict):
                    endpoint._settle_routing(f.session, claim=True)
                self.assertEqual(tuple(f.calls), ())

    def test_settlement_cleanup_failure_keeps_custody_without_replaying_unknown_route(self):
        from contextlib import contextmanager

        f, endpoint, item, _ = self._unknown_receipt()
        endpoint._owned_sessions.add(f.session)
        transaction = endpoint.service.content_transaction

        @contextmanager
        def lose_cleanup(**options):
            with transaction(**options) as current:
                yield current
            if not options.get("readonly"):
                raise OSError("injected settlement cleanup acknowledgement loss")

        with patch.object(endpoint.service, "content_transaction", lose_cleanup):
            endpoint._settle_owned_handoffs()
        self.assertIn(f.session, endpoint._owned_sessions)
        with endpoint.service.transaction(readonly=True) as store:
            self.assertEqual(store.get(item.input_id).state, "held")
        endpoint._settle_owned_handoffs()
        self.assertNotIn(f.session, endpoint._owned_sessions)
        self.assertEqual(len(f.calls), 1)
