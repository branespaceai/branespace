"""Actual Run approval/journal/MCP with fixture outer consent and channel I/O.

This exercises the original effect owner, not Agent Session submission or Apple.
The existing MCP harness provides live grants and a real local gateway process.
"""

import re
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.governance.remote_channels.commands import (
    _ChannelRouteTransport,
    _create_channel_receiver,
)
from branespace.app.services.governance.remote_channels.presenter import (
    _ChannelRouteControls,
    _RemoteRunPresenter,
)
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.governance.remote_channels import ChannelRouteConfiguration
from tests.integration.agents.function_tools.execution import test_remote as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.substrate.home import sqlite_storage_provider


class RemoteToolDecisionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteFunctionToolExecutionTests()
        self.addCleanup(self.f.doCleanups)
        from branespace.kernel.domain.governance.agent_run_policy import (
            AgentRunPolicy,
            AgentRunPolicySnapshot,
        )

        base = fixture.remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(base.doCleanups)
        base.setUp(remote_only=True, model_policy=AgentRunPolicySnapshot(None, AgentRunPolicy()))
        self.f.setUp(remote_only=True, selected_storage=True, base=base)
        h = self.h = self.f.harness
        self.command = self.f.proposal(
            index=0,
            prepare_approval=False,
            arguments={"message": "private phone argument"},
        )
        # This older outer-consent fixture defaults settlement to admission.
        # Production Run composition selects the distinct settlement boundary.
        self.f.journal._require_settlement_current = h.admission.require_settlement_current
        args = self.f.base.arguments()
        config = ChannelRouteConfiguration(
            str(uuid4()),
            "channel.fixture.receive",
            "channel.fixture",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            str(uuid4()),
            args["preset_id"],
            args["expected_revision"],
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        with (
            _channel_records(sqlite_storage_provider(h.home), readonly=False) as (
                authority,
                transactions,
            ),
            transactions.transaction() as s,
        ):
            event = authority.events.append(
                event_type="fixture.session",
                source="fixture",
                actor_id="local.node.operator",
                payload={},
            )
            authority.branes.create_brane(
                brane_id=config.session_id,
                brane_type="core.conversation",
                source_event_id=event.id,
            )
            route = authority.create_route(config, actor_id="local.node.operator", scope=s)
            route = authority.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=s,
            )
        # Only native transport admission/dispatch is a fixture. The sealed
        # route, input receipts, original Run owner, grants and CAS remain real.
        transport = self.transport = object.__new__(_ChannelRouteTransport)
        transport.calls = SimpleNamespace(
            home=h.home, _storage_provider=sqlite_storage_provider(h.home)
        )
        transport.route, transport._closed = route, False
        transport.binding = config.binding(
            revision=route.revision,
            host_generation=h.binding.payload["host_generation_id"],
        )
        transport.receiver = _create_channel_receiver(
            route=transport.binding,
            direction="incoming",
            require_current=lambda _: True,
        )
        self.addCleanup(transport.close)
        self.addCleanup(patch.stopall)
        patch.object(transport, "require_current", return_value=True).start()
        patch.object(transport, "send", side_effect=self.send).start()
        self.controls = _ChannelRouteControls(transport)
        self.addCleanup(self.controls.close)
        self.cancelled = Event()
        self.remote = _RemoteRunPresenter(
            self.controls,
            turn_id=str(uuid4()),
            run_id=h.run.id,
            deadline=h.deadline,
            cancelled=self.cancelled,
        )
        self.owner = FunctionToolOperationApprovals(
            admission=h.admission,
            journal=self.f.journal,
            custody=h.custody,
            presenters=None,
            presenter_session_id=None,
            _remote_presenter=self.remote,
        )
        self.addCleanup(self.owner.close)
        self.texts = []
        self.delivery_state = "accepted"

    def send(self, *, source_event_id, purpose, text):
        self.texts.append(text)
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
            tx.transaction() as scope,
        ):
            intent = authority.begin_delivery(
                self.transport.binding.route_id,
                expected_revision=self.transport.binding.revision,
                source_event_id=source_event_id,
                purpose=purpose,
                chunk=0,
                content=text,
                scope=scope,
            )
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
            tx.transaction() as scope,
        ):
            return authority.finish_delivery(
                intent.delivery.delivery_id,
                state=self.delivery_state,
                scope=scope,
            )

    @contextmanager
    def phone(self, decision="approve", after=None):
        delivered = self.controls.approvals.delivered

        def received(action):
            delivered(action)
            code = re.search(r"/approve ([A-Z2-9]{8})", self.texts[-1]).group(1)
            message = ChannelIncomingText(
                str(uuid4()),
                "account-a",
                "chat-a",
                "participant-a",
                "incoming",
                datetime.now(UTC).isoformat(),
                f"/{decision} {code}",
            )
            self.assertTrue(self.controls.receive_decision(message))
            self.message = message
            if after is not None:
                after()

        with patch.object(self.controls.approvals, "delivered", side_effect=received):
            yield

    def approve(self):
        self.owner.prepare(**self.command)
        return self.owner.decide_from_remote_channel()

    def pause(self):
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
            tx.transaction() as scope,
        ):
            authority.transition_route(
                self.transport.binding.route_id,
                expected_revision=self.transport.binding.revision,
                state="paused",
                actor_id="local.node.operator",
                scope=scope,
            )

    def test_failed_wait_observation_retries_on_a_wake_without_redelivering_review(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        fail_next, observed = [False], []
        original, wait = self.remote.require_current, self.remote._wake.wait

        def require():
            if fail_next[0]:
                fail_next[0] = False
                observed.append("failed")
                raise CoreStorageUnavailable("fixture read unavailable")
            observed.append("read")
            return original()

        def wake(version, deadline):
            self.assertTrue(self.remote._wake._failed)
            self.remote._wake.signal("observation_retry")
            return wait(version, deadline)

        with (
            self.phone(after=lambda: fail_next.__setitem__(0, True)),
            patch.object(self.remote, "require_current", side_effect=require),
            patch.object(self.remote._wake, "wait", side_effect=wake) as parked,
        ):
            approved = self.approve()
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(len(self.texts), 1)
        self.assertEqual(parked.call_count, 1)
        self.assertIn("read", observed[observed.index("failed") + 1 :])

    def test_deny_and_uncertain_review_never_create_a_tool_move(self):
        with self.phone("deny"):
            result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 1)

    def test_lost_review_acknowledgement_invalidates_without_accepting_a_code(self):
        self.delivery_state = "outcome_unknown"
        result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "invalidated")
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 1)

    def test_route_revocation_after_approval_fences_dispatch(self):
        with self.phone():
            approved = self.approve()
        self.pause()
        with self.assertRaises(FunctionToolAdmissionError), self.f.journal._transaction() as phase:
            self.h.admission.require_current(phase.scope, approved, phase=phase)
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 1)

    def test_route_revocation_after_dispatch_preserves_the_effect_receipt(self):
        with self.phone():
            approved = self.approve()

        def behavior(body, _):
            self.pause()
            return reply(body, {"content": [{"type": "text", "text": "Already done"}]})

        with fault_server(self.f.base.http, behavior) as seen:
            result = self.f.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(self.f.journal._records), 1)
