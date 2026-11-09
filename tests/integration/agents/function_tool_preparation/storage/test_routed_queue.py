"""A personal queued router enters the existing Agent writer exactly once."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.routing.request import routing_digest, routing_request
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionError
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt, RoutingTarget
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_intake,
    test_profile,
)
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.agents.inputs.routing import persist_synthetic_router


class QueuedRoutingContract(fixture.ProfileFixture):
    authority = test_intake.IntakeContract.authority
    command = test_intake.IntakeContract.command
    arrange_intake = test_intake.IntakeContract.arrange_intake
    web_roles = test_intake.IntakeContract.web_roles
    submit_web = test_intake.IntakeContract.submit_web

    def arrange_queue(self, *, changed_controls=False, foreign_key=False):
        self.arrange_intake()
        roles, _ = self.web_roles()
        target = roles.profile.record
        candidate = RoutingProfileCandidate(
            "agent",
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            target.preset_id,
            target.revision,
            "Use tools and files",
        )
        profile = SimpleNamespace(
            profile_id="preset_" + uuid4().hex,
            revision="rev_" + uuid4().hex,
            document=SimpleNamespace(
                router_provider_id="fixture.router.default",
                candidates=(candidate,),
                fallback_alias=None,
            ),
        )
        persist_synthetic_router(self.sessions, profile)
        body = dict(
            router_profile_id=profile.profile_id,
            expected_revision=profile.revision,
            goal=[dict(type="text", text=t) for t in self.intake["text_blocks"]],
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
        # The full-schema queue captures routed intent; the destination still
        # uses the explicitly selected native function-tool intake path.
        self.queue = PendingInputs(
            self.home, execution=replace(self.sessions._execution, _legacy_allowed=True)
        )
        self.addCleanup(self.queue.close)
        item = self.queue.enqueue(
            session_id=self.intake["session_id"],
            input_id=str(uuid4()),
            mode="queue",
            command=dict(
                family="routing",
                submission=body,
                surface=dict(
                    authority_scope=f"app_home:{self.home}",
                    shell_origin=roles._surface.shell_origin,
                    presenter_session_id=roles._surface.presenter_session_id,
                ),
            ),
        )
        self.parent = self.queue.claim(item.session_id)
        self.assertEqual(self.parent.input_id, item.input_id)
        command = routing_request(
            session_id=item.session_id,
            text_blocks=self.intake["text_blocks"],
            **{k: v for k, v in body.items() if k != "goal"},
        )
        if changed_controls:
            command["computer_allowance"] = 2
        record = RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=item.session_id,
            router_profile_id=profile.profile_id,
            router_profile_revision=profile.revision,
            request_key_digest=routing_digest(
                "pending-input-" + (str(uuid4()) if foreign_key else item.input_id)
            ),
            request_digest=routing_digest(command),
            submitted_content_object_id=ObjectId.from_bytes(
                message_content_bytes_from_text_blocks(self.intake["text_blocks"])
            ).value,
        )
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            record, _ = store.reserve(record, scope=scope)
            record = store.advance(record, state="classifying", scope=scope)
            record = store.advance(
                record,
                state="selected",
                scope=scope,
                selected_target=RoutingTarget(
                    candidate.alias,
                    candidate.family,
                    candidate.preset_id,
                    candidate.preset_revision,
                ),
            )
            self.route = store.advance(record, state="dispatching", scope=scope)
        self.intake.update(
            idempotency_key=self.route.target_idempotency_key,
            _routing_attempt_id=self.route.attempt_id,
        )
        return roles

    def test_queued_route_accepts_once_and_queue_recovers_exact_receipt(self):
        roles = self.arrange_queue()
        first, claimed = self.submit_web(roles)
        self.assertEqual(claimed.state.value, "running")
        before = self.events()
        duplicate, second = self.submit_web(roles)
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(second)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertEqual(self.events(), before)
        self.queue.recover()
        with self.queue.transaction(readonly=True) as store:
            settled = store.get(self.parent.input_id)
            self.assertEqual((settled.state, settled.turn_id), ("running", claimed.turn_id))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            route = session.routing_attempts.get(self.route.attempt_id)
            self.assertEqual((route.state, route.turn_id), ("submitted", claimed.turn_id))
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def assert_refused(self, roles):
        before = self.events()
        with self.assertRaises(AgentSessionError):
            self.submit_web(roles)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.sessions.get_session(session_id=self.parent.session_id).turns, ())

    def test_same_parent_key_with_changed_controls_cannot_claim_the_input(self):
        self.assert_refused(self.arrange_queue(changed_controls=True))

    def test_unrelated_dispatching_input_remains_a_competing_owner(self):
        self.assert_refused(self.arrange_queue(foreign_key=True))

    def test_held_parent_cannot_be_replayed_by_a_dispatching_route(self):
        roles = self.arrange_queue()
        self.queue.hold(self.parent, "fixture_refusal")
        self.assert_refused(roles)


class SQLiteQueuedRoutingTests(QueuedRoutingContract, unittest.TestCase):
    engine = "sqlite"
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


class OracleQueuedRoutingTests(QueuedRoutingContract, OracleRestoreFixture):
    engine = "oracle"
    fixture_type = OracleRestoreFixture
    setUp = _NativeFactsFixture.setup_selected_fixture
    reopen = _NativeFactsFixture.reopen
