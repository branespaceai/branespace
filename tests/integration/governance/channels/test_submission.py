"""Real Profile/session acceptance with exact remote input; no Run or native I/O."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_remote_turn,
)
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.governance.remote_channels.commands import (
    _ChannelRouteTransport,
    _create_channel_receiver,
)
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.governance.remote_channels import (
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)
from branespace.kernel.services.permissions.remote_channels import RemoteChannelAuthority
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class RemoteSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolProfilePreparationTests()
        self.addCleanup(self.f.doCleanups)
        self.h = self.f.harness()
        self.profile = prepare_function_tool_profile(**self.f.arguments(self.h))
        self.sessions = AgentSessionService(
            app_home=self.h.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.h.home}",
            idempotency_key=str(uuid4()),
        )
        config = ChannelRouteConfiguration(
            str(uuid4()),
            "channel.fixture.receive",
            "channel.fixture",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            created.session.session_id,
            self.profile.record.preset_id,
            self.profile.record.revision,
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        with _channel_records(self.h.home) as (authority, tx), tx.transaction() as s:
            route = authority.create_route(config, actor_id="local.node.operator", scope=s)
            route = authority.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=s,
            )
        self.transport = object.__new__(_ChannelRouteTransport)
        self.transport.calls = SimpleNamespace(home=self.h.home)
        self.transport.route, self.transport._closed = route, False
        self.transport.binding = config.binding(
            revision=route.revision,
            host_generation=self.h.mounted.computer_resources.host_generation_id,
        )
        self.transport.receiver = _create_channel_receiver(
            route=self.transport.binding,
            direction="incoming",
            require_current=lambda _: True,
        )
        self.addCleanup(self.transport.close)
        patcher = patch.object(self.transport, "require_current", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.message = ChannelIncomingText(
            str(uuid4()),
            "account-a",
            "chat-a",
            "participant-a",
            "incoming",
            datetime.now(UTC).isoformat(),
            "Help with this task from my phone.",
        )
        self.admission = self.transport.turn_admission(self.message)
        self.generation = str(uuid4())

    def submit(self, admission=None):
        return submit_function_tool_remote_turn(
            service=self.sessions,
            profile=self.profile,
            admission=admission or self.admission,
            generation_id=self.generation,
        )

    def test_original_turn_and_input_receipt_commit_together_and_duplicate_never_claims(self):
        result, claim = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(claim.command_origin, "remote.channel")
        self.assertIsNone(claim.web_presenter_session_id)
        with _channel_records(self.h.home) as (authority, _):
            admission = authority.admission(
                self.admission.binding.route_id, self.message.external_id
            )
            self.assertEqual(admission["result_event_id"], claim.accepted_event_id)
            original = authority.records.event(claim.accepted_event_id)
            dispatch = authority.records.event(claim.latest_event_id)
            self.assertEqual(original.actor_id, self.admission.binding.actor_id)
            self.assertEqual(dispatch.actor_id, self.admission.binding.actor_id)
            self.assertNotIn(self.message.text, repr(admission))
        duplicate, no_claim = self.submit()
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(no_claim)
        self.assertEqual(duplicate.turn.turn_id, claim.turn_id)

    def test_admission_failure_rolls_back_original_turn_and_all_graph_events(self):
        before = tuple(e.id for e in self.h.events.list_events())
        with (
            patch.object(RemoteChannelAuthority, "record_admission", side_effect=RuntimeError),
            self.assertRaises((RuntimeError, AgentSessionUnavailable)),
        ):
            self.submit()
        self.assertEqual(tuple(e.id for e in self.h.events.list_events()), before)
        result, claim = self.submit()
        self.assertFalse(result.duplicate)
        self.assertIsNotNone(claim)

    def test_controls_and_foreign_sender_cannot_create_turn_intake(self):
        for fields in (
            {"text": "/approve ABCD2345"},
            {"text": "/status"},
            {"participant_id": "someone-else"},
        ):
            with self.subTest(fields=fields), self.assertRaises(RemoteChannelUnavailable):
                self.transport.turn_admission(replace(self.message, **fields))

    def test_route_revocation_before_acceptance_creates_no_turn(self):
        with _channel_records(self.h.home) as (authority, tx), tx.transaction() as s:
            authority.transition_route(
                self.admission.binding.route_id,
                expected_revision=self.admission.binding.revision,
                state="revoked",
                actor_id="local.node.operator",
                scope=s,
            )
        before = tuple(e.id for e in self.h.events.list_events())
        with self.assertRaises((RemoteChannelUnavailable, AgentSessionUnavailable)):
            self.submit()
        self.assertEqual(tuple(e.id for e in self.h.events.list_events()), before)
