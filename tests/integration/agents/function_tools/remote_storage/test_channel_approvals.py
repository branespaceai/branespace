"""Channel review/control through the selected native journal and real MCP gateway.

Outer Run admission and phone I/O are fixtures; grants, route facts, one-use
decision, original approval owner, reservation and gateway execution are real.
"""

import os
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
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
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.remote_channels import (
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)
from branespace.kernel.domain.tools.agent.authority.approvals import TOOL_APPROVAL_EVENT_TYPE
from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.integration.governance.channels import test_tool_decision as channel_fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class SelectedChannelApprovalContract(RemoteExecutionFixture):
    phone = channel_fixture.RemoteToolDecisionTests.phone

    def arrange_channel(self):
        self.arrange()
        self.prepare_execution(approve=False)
        self.command = dict(
            proposal=self.proposal.handle,
            tool=self.proposal.tool,
            arguments=self.proposal.arguments,
        )
        config = ChannelRouteConfiguration(
            str(uuid4()),
            "channel.fixture.receive",
            "channel.fixture",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            str(uuid4()),
            self.preset.preset_id,
            self.preset.revision,
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        with (
            _channel_records(self.provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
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
            route = authority.create_route(config, actor_id="local.node.operator", scope=scope)
            route = authority.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=scope,
            )
        transport = self.transport = object.__new__(_ChannelRouteTransport)
        transport.calls = SimpleNamespace(home=self.home, _storage_provider=self.provider)
        transport.route, transport._closed = route, False
        transport.binding = config.binding(
            revision=route.revision, host_generation=self.outer.payload["host_generation_id"]
        )
        transport.receiver = _create_channel_receiver(
            route=transport.binding, direction="incoming", require_current=lambda _: True
        )
        self.addCleanup(transport.close)
        self.enterContext(patch.object(transport, "require_current", return_value=True))
        self.enterContext(patch.object(transport, "send", side_effect=self.send))
        self.controls = _ChannelRouteControls(transport)
        self.addCleanup(self.controls.close)
        self.cancelled = Event()
        self.remote = _RemoteRunPresenter(
            self.controls,
            turn_id=str(uuid4()),
            run_id=self.parents["run_id"],
            deadline=self.deadline,
            cancelled=self.cancelled,
        )
        self.owner = FunctionToolOperationApprovals(
            admission=self.gate,
            journal=self.journal,
            custody=self.custody,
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
            _channel_records(self.provider, readonly=False) as (authority, tx),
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
            _channel_records(self.provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            return authority.finish_delivery(
                intent.delivery.delivery_id, state=self.delivery_state, scope=scope
            )

    def approve(self):
        review = self.owner.prepare(**self.command)
        self.assertTrue(review.approval.remote)
        return self.owner.decide_from_remote_channel()

    def pause(self):
        with (
            _channel_records(self.provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            authority.transition_route(
                self.transport.binding.route_id,
                expected_revision=self.transport.binding.revision,
                state="paused",
                actor_id="local.node.operator",
                scope=scope,
            )

    def assert_no_dispatch(self):
        self.assertEqual(self.records(), ())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(len(storage.runtime.list_moves_for_run(self.parents["run_id"])), 1)

    def test_exact_channel_reply_executes_once_and_reopens_canonical_receipt(self):
        self.arrange_channel()
        with self.phone(
            after=lambda: self.assertFalse(self.controls.receive_decision(self.message))
        ):
            approved = self.approve()
        with fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen:
            result = self.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        with self.assertRaises(RemoteChannelUnavailable):
            self.controls.receive_decision(self.message)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            current = storage.tool_approvals.get_by_id(approved.payload["approval_id"])
            self.assertEqual(current.payload["state"], "consumed")
            self.assertEqual(current.payload["remote_channel"], self.remote.context)
            events = storage.events.list_events_by_type(
                event_types=(TOOL_APPROVAL_EVENT_TYPE,), limit=10
            )
            self.assertEqual(len(events), 3)
            self.assertEqual({e.actor_id for e in events}, {self.transport.binding.actor_id})
            self.assertNotIn("private-request-marker", repr(events))
        self.assertEqual(len(self.records()), 1)

    def test_denial_never_reserves_or_dispatches(self):
        self.arrange_channel()
        with self.phone("deny"):
            result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "denied")
        self.assert_no_dispatch()

    def test_unknown_review_delivery_invalidates_without_reusing_the_code(self):
        self.arrange_channel()
        self.delivery_state = "outcome_unknown"
        result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(self.owner._last_acknowledged.payload["state"], "invalidated")
        self.assertEqual(len(self.texts), 1)
        self.assert_no_dispatch()

    def test_route_revoked_after_reply_cannot_be_approved(self):
        self.arrange_channel()
        with self.phone(after=self.pause):
            result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "binding_drifted")
        self.assert_no_dispatch()

    def test_tool_grant_revoked_after_reply_cannot_be_approved(self):
        self.arrange_channel()

        def revoke():
            leaf = self.leaves[0]
            with self.provider.session() as storage, storage.transaction() as scope:
                ScopedPermissionGrantService(
                    grants=storage.scoped_permissions,
                    events=storage.events,
                    transactions=storage.transactions,
                ).revoke_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name="mcp.tool.invoke",
                    risk_class=RiskClass.CRITICAL,
                    authority_scope_schema_id=leaf.schema_id,
                    authority_scope_digest=leaf.digest,
                    actor_id="fixture.operator",
                )

        with self.phone(after=revoke):
            result = self.approve()
        self.assertEqual(result.observation.payload["diagnostic_code"], "binding_drifted")
        self.assert_no_dispatch()

    def test_route_revoked_after_approval_prevents_gateway_dispatch(self):
        self.arrange_channel()
        with self.phone():
            approved = self.approve()
        self.pause()
        with (
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(FunctionToolAdmissionError),
        ):
            self.executor.invoke(**self.command, approval=approved)
        self.assertEqual(seen, [])
        self.assert_no_dispatch()

    def test_revocation_after_dispatch_preserves_the_effect_receipt(self):
        self.arrange_channel()
        with self.phone():
            approved = self.approve()

        def responded(body, _):
            self.pause()
            return reply(body, {"content": [{"type": "text", "text": "Already done"}]})

        with fault_server(self.http, responded) as seen:
            result = self.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(len(self.records()), 1)

    def test_reconstructed_presenter_cannot_reuse_durable_approval(self):
        self.arrange_channel()
        with self.phone():
            approved = self.approve()
        self.controls.close()
        self.remote.close()
        controls = _ChannelRouteControls(self.transport)
        self.addCleanup(controls.close)
        fresh = _RemoteRunPresenter(
            controls,
            turn_id=self.remote.turn_id,
            run_id=self.parents["run_id"],
            deadline=self.deadline,
            cancelled=Event(),
        )
        self.addCleanup(fresh.close)
        with self.reopen().session() as storage:
            with self.assertRaises(RemoteChannelUnavailable), storage.transaction() as scope:
                fresh.require_in_transaction(storage, scope, approval=approved)
            with storage.read_snapshot():
                self.assertEqual(
                    storage.tool_approvals.get_by_id(approved.payload["approval_id"]), approved
                )
        self.assert_no_dispatch()

    def test_approval_publication_failure_rolls_back_before_any_dispatch(self):
        self.arrange_channel()
        with self.run_storage.read("fixture_repository_type") as phase:
            approval_type = type(phase.session.tool_approvals)
        compare_and_set = approval_type.compare_and_set

        def failed(store, **arguments):
            compare_and_set(store, **arguments)
            raise ToolApprovalPersistenceError("fixture_approval_write_failed")

        with (
            self.phone(),
            patch.object(approval_type, "compare_and_set", failed),
            self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown),
        ):
            self.approve()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            records = storage.tool_approvals.list_for_run(self.parents["run_id"])
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].payload["state"], "prepared")
            events = storage.events.list_events_by_type(
                event_types=(TOOL_APPROVAL_EVENT_TYPE,), limit=10
            )
            self.assertEqual(len(events), 1)
        self.assert_no_dispatch()


class SQLiteChannelApprovalTests(SelectedChannelApprovalContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen

    def test_channel_entry_discards_facts_repopulated_by_refresh_on_shared_owners(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        self.arrange_channel()
        storage = self.run_storage
        owners = tuple(
            self.enterContext(
                PreparationObservations(
                    provider=storage.provider,
                    history=storage.history,
                    require_local=lambda: None,
                )
            )
            for _ in range(2)
        )
        self.enterContext(storage.observe_prompt(owners[0]))
        self.enterContext(patch.object(self.gate, "_prompt_observations", owners[0]))
        self.enterContext(patch.object(self.gate, "_history_observations", owners[1]))
        self.owner.prepare(**self.command)
        refresh, entered = self.owner._refresh, []

        def warmed_refresh():
            result = refresh()
            with (
                storage.provider.phase_session(
                    readonly=True, expected_history=storage.history
                ) as native,
                native.admitted_read() as (session, _),
            ):
                for owner, domain in zip(owners, ("catalog", "history"), strict=True):
                    owner.read_in_session(
                        session, domain, session.connections.list_records, dependency=domain
                    )
                    self.assertTrue(owner._prompt_answers)
            return result

        def present(**_values):
            self.assertIs(storage._prompt_observations, owners[0])
            for owner in owners:
                owner.require_open()
                self.assertEqual(owner._prompt_answers, {})
            entered.append(True)
            raise RemoteChannelUnavailable("fixture_no_human_reply")

        with (
            patch.object(self.owner, "_refresh", warmed_refresh),
            patch.object(self.remote, "present", present),
        ):
            result = self.owner.decide_from_remote_channel()
        self.assertEqual(entered, [True])
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        for owner in owners:
            owner.require_open()
        self.assert_no_dispatch()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLChannelApprovalTests(SelectedChannelApprovalContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
