"""Actual channel turn through original consent consumption; transport alone is a fixture."""

import os
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_remote_initial_run,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_remote_roles,
)
from branespace.app.services.governance.remote_channels.presenter import _ChannelRouteControls
from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.storage import (
    fixture as profiles,
)
from tests.integration.agents.function_tool_preparation.storage import (
    test_profile,
)
from tests.integration.agents.function_tools.execution import test_model_moves
from tests.integration.governance.channels import test_submission as fixture
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as values

# Catalog and installed-channel fixtures also stage their workers through this module.
model_fixture = test_model_moves


class RemoteRunStartTests(unittest.TestCase):
    def fixture(self):
        f = fixture.RemoteSubmissionTests()
        self.addCleanup(f.doCleanups)
        setup_context_worker(f, type(f).setUp, expand_tool_result=False)
        _, turn = f.submit()
        controls = _ChannelRouteControls(f.transport)
        self.addCleanup(controls.close)
        remote = _RemoteTurnAuthority(f.admission, turn, controls, lifetime_seconds=900)
        self.addCleanup(remote.close)
        roles = self.enterContext(
            prepare_function_tool_remote_roles(
                **f.f.arguments(f.h),
                remote=remote,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        _, request, _ = values.payloads(turn.execution_profile)
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        prepared = prepare_function_tool_remote_turn(
            roles=roles,
            claimed=turn,
            computer_predicates=request["computer_predicates"],
        )
        owner = prepare_function_tool_remote_initial_run(prepared)
        self.addCleanup(owner.close)
        return f, remote, prepared, owner

    def test_original_initial_owner_starts_remote_run_without_local_presenter(self):
        f, remote, prepared, owner = self.fixture()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(result.custody._turn.command_origin, "remote.channel")
        self.assertEqual(prepared.authority.payload["initiator"], remote.initiator.payload)
        self.assertEqual(result.custody._token.challenge.payload["remote_channel"], remote.context)
        presenter = remote.bind_run(result.custody)
        self.assertEqual(presenter.run_id, result.custody._turn.run_id)
        self.assertEqual(presenter.session, remote.session)
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())

    def test_real_remote_worker_publishes_canonical_reply(self):
        f, remote, prepared, owner = self.fixture()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        f.h.set_response(worker_fixture.FINAL)
        with (
            patch.object(
                PendingInputs,
                "model_updates",
                side_effect=AssertionError("local steering authority"),
            ) as local_updates,
            patch.object(
                PendingInputs,
                "model_updates_in_current_transaction",
                side_effect=AssertionError("local steering authority"),
            ) as selected_updates,
        ):
            terminal = execute_function_tool_remote_turn(result.custody)
            local_updates.assert_not_called()
            selected_updates.assert_not_called()
        self.assertEqual(terminal.state.value, "completed")
        self.assertEqual(
            f.sessions._turn_view(terminal).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        self.assertEqual(len(f.h.requests()), 1)


class SelectedRemoteTurnContract(profiles.ProfileFixture):
    def arrange_channel(self):
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.app.services.governance.remote_channels.commands import (
            _ChannelRouteTransport,
            _create_channel_receiver,
        )
        from branespace.app.services.governance.remote_channels.queries import _channel_records
        from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
        from branespace.kernel.domain.governance.remote_channels import ChannelRouteConfiguration
        from tools.repository.repository_paths import REPOSITORY_ROOT

        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.profile = self.prepare()
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.provider,
        )
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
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
        with (
            _channel_records(self.provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            route = authority.create_route(config, actor_id="local.node.operator", scope=scope)
            route = authority.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=scope,
            )
        self.transport = object.__new__(_ChannelRouteTransport)
        self.transport.calls = SimpleNamespace(home=self.home, _storage_provider=self.provider)
        self.transport.route, self.transport._closed = route, False
        self.transport.binding = config.binding(
            revision=route.revision,
            host_generation=self.mounted.computer_resources.host_generation_id,
        )
        self.transport.receiver = _create_channel_receiver(
            route=self.transport.binding, direction="incoming", require_current=lambda _: True
        )
        self.addCleanup(self.transport.close)
        self.enterContext(patch.object(self.transport, "require_current", return_value=True))
        self.message = ChannelIncomingText(
            str(uuid4()),
            "account-a",
            "chat-a",
            "participant-a",
            "incoming",
            datetime.now(UTC).isoformat(),
            "Selected remote task.",
        )
        self.admission = self.transport.turn_admission(self.message)
        self.generation_id = str(uuid4())

    def submit(self):
        from branespace.app.services.agents.sessions.lifecycle.submission import (
            submit_function_tool_remote_turn,
        )

        return submit_function_tool_remote_turn(
            service=self.sessions,
            profile=self.profile,
            admission=self.admission,
            generation_id=self.generation_id,
        )

    def test_selected_remote_turn_and_receipt_commit_and_deduplicate(self):
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        self.arrange_channel()
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.command_origin, "remote.channel")
        with _channel_records(self.reopen()) as (authority, session):
            receipt = authority.admission(self.admission.binding.route_id, self.message.external_id)
            self.assertEqual(receipt["result_event_id"], claimed.accepted_event_id)
            self.assertEqual(
                session.events.get_event(claimed.accepted_event_id).actor_id,
                self.admission.binding.actor_id,
            )
            self.assertEqual(
                session.events.get_event(claimed.latest_event_id).actor_id,
                self.admission.binding.actor_id,
            )
        duplicate, repeated = self.submit()
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(repeated)
        self.assertEqual(duplicate.turn.turn_id, claimed.turn_id)

    def prepare_channel_run(self):
        self.arrange_channel()
        _, turn = self.submit()
        controls = _ChannelRouteControls(self.transport)
        self.addCleanup(controls.close)
        remote = _RemoteTurnAuthority(self.admission, turn, controls, lifetime_seconds=900)
        self.addCleanup(remote.close)
        roles = self.enterContext(
            prepare_function_tool_remote_roles(
                **self.arguments(),
                remote=remote,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        _, request, _ = values.payloads(turn.execution_profile)
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        prepared = prepare_function_tool_remote_turn(
            roles=roles,
            claimed=turn,
            computer_predicates=request["computer_predicates"],
        )
        owner = prepare_function_tool_remote_initial_run(prepared)
        self.addCleanup(owner.close)
        return remote, prepared, owner

    def test_selected_remote_initial_consent_and_turn_binding(self):
        remote, prepared, owner = self.prepare_channel_run()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        turn = result.custody._turn
        self.assertEqual(turn.command_origin, "remote.channel")
        self.assertEqual(prepared.authority.payload["initiator"], remote.initiator.payload)
        self.assertEqual(result.custody._token.challenge.payload["remote_channel"], remote.context)
        self.assertEqual(remote.bind_run(result.custody).run_id, turn.run_id)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(remote.require_in_session(storage), turn)

    def test_local_work_inspection_retains_own_remote_run_after_route_revocation(self):
        from branespace.app.server.features.substrate_inspection.notifications import (
            AppNotificationCenterEndpoint,
        )
        from branespace.app.services.governance.remote_channels.queries import _channel_records
        from tests.integration.substrate.operational import test_notifications_http as http

        _, _, owner = self.prepare_channel_run()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        turn = result.custody._turn
        for revoked in (False, True):
            with self.subTest(revoked=revoked):
                if revoked:
                    with (
                        _channel_records(self.provider, readonly=False) as (authority, tx),
                        tx.transaction() as scope,
                    ):
                        authority.transition_route(
                            self.admission.binding.route_id,
                            expected_revision=self.admission.binding.revision,
                            state="revoked",
                            actor_id="local.node.operator",
                            scope=scope,
                        )
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    before = storage.events.list_events()
                endpoint = AppNotificationCenterEndpoint(
                    app_home=self.home, storage_provider=self.reopen()
                )
                with http._client(endpoint) as client:
                    response = client.get(http.WORK + "?limit=1", headers=http.AUTH)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["total_count"], 1)
                    (item,) = response.json()["items"]
                    self.assertEqual(item["turn_id"], turn.turn_id)
                    self.assertEqual(item["job_id"], turn.job_id)
                    self.assertEqual(item["run_id"], turn.run_id)
                    self.assertEqual(item["owner_state"], "running")
                    self.assertIsNone(item["progress"])
                    self.assertNotIn(self.message.text, response.text)
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    self.assertEqual(storage.events.list_events(), before)
                    self.assertEqual(storage.turns.get(turn.turn_id), turn)
                self.assertEqual(self.source.requests(), [])
                self.assertFalse(self.source.computer_calls.exists())

    def test_selected_remote_worker_commits_canonical_reply(self):
        _, _, owner = self.prepare_channel_run()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.source.set_response(worker_fixture.FINAL)
        with (
            patch.object(
                PendingInputs,
                "model_updates",
                side_effect=AssertionError("local steering authority"),
            ) as local_updates,
            patch.object(
                PendingInputs,
                "model_updates_in_current_transaction",
                side_effect=AssertionError("local steering authority"),
            ) as selected_updates,
        ):
            terminal = execute_function_tool_remote_turn(result.custody)
            local_updates.assert_not_called()
            selected_updates.assert_not_called()
        self.assertEqual(terminal.state.value, "completed")
        self.assertEqual(
            self.sessions.get_turn(
                session_id=terminal.conversation_id, turn_id=terminal.turn_id
            ).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        self.assertEqual(len(self.source.requests()), 1)

    def test_selected_remote_turn_remains_outside_personal_worker_authority(self):
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
            require_private_turn_in_session,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
        )

        self.arrange_channel()
        _, claimed = self.submit()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(require_private_turn_in_session(storage, claimed), claimed)
            with self.assertRaises(AgentSessionTurnValidationError):
                storage.personal_turns.require_personal_turn(
                    claimed.turn_id,
                    principal_scope=require_personal_scope(storage),
                    allowed_profiles=(claimed.execution_profile,),
                )

    def test_selected_remote_acceptance_failure_rolls_back_receipt_and_turn(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
        from branespace.app.services.agents.sessions.lifecycle import submission
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        self.arrange_channel()
        before = self.events()
        with (
            patch.object(
                submission,
                "claim_turn_in_current_transaction",
                side_effect=AgentSessionUnavailable("injected claim failure"),
            ),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.submit()
        self.assertEqual(self.events(), before)
        with _channel_records(self.reopen()) as (authority, _):
            self.assertIsNone(
                authority.admission(self.admission.binding.route_id, self.message.external_id)
            )
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertIsNotNone(claimed)

    def test_selected_channel_host_replies_and_deduplicates(self):
        from tests.integration.governance.channels.test_conversation_host import (
            ChannelConversationHostTests,
        )

        setup = ChannelConversationHostTests()
        self.addCleanup(setup.doCleanups)
        _, host, texts = setup.fixture(selected=self)
        self.source.set_response(worker_fixture.FINAL)
        host.handle(self.message)
        host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertEqual(
            texts, [("answer", "[Branespace] " + worker_fixture.FINAL["assistant_text"])]
        )
        host.handle(self.message)
        host._worker.join(timeout=10)
        self.assertEqual(len(texts), 1)
        self.assertEqual(len(self.source.requests()), 1)

    def test_restart_retains_remote_unknown_custody_after_route_revocation(self):
        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.app.services.governance.remote_channels.queries import _channel_records
        from tools.repository.repository_paths import REPOSITORY_ROOT

        self.arrange_channel()
        _, claim = self.submit()
        with (
            _channel_records(self.provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            authority.transition_route(
                self.admission.binding.route_id,
                expected_revision=self.admission.binding.revision,
                state="revoked",
                actor_id="local.node.operator",
                scope=scope,
            )
        restarted = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.reopen(),
        )
        recovered = restarted.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (claim.turn_id,))
        self.assertEqual(restarted.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertIsNone(restarted.claim_next_turn(generation_id=str(uuid4())))
        inspected = restarted.get_turn(session_id=claim.conversation_id, turn_id=claim.turn_id)
        self.assertEqual(inspected.state, "outcome_unknown")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.turns.get(claim.turn_id)
            event = session.events.get_event(record.latest_event_id)
            self.assertEqual(record.claimed_generation_id, claim.claimed_generation_id)
            self.assertEqual(record.accepted_event_id, claim.accepted_event_id)
            self.assertEqual(event.payload["reason_code"], "process_generation_lost")
        self.assertEqual(self.source.requests(), [])

    def test_recovery_rolls_back_as_one_write_and_never_replays_cancelled_work(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.arrange_channel()
        _, claim = self.submit()
        cancelled = self.sessions.cancel_turn(
            session_id=claim.conversation_id,
            turn_id=claim.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.assertEqual(cancelled.turn.state, "cancellation_requested")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            turn_type = type(session.turns)
            before_turn = session.turns.get(claim.turn_id)
        before_events = self.events()
        mark_terminal = turn_type.mark_terminal

        def fail_after_terminal(store, **values):
            mark_terminal(store, **values)
            raise CoreStorageUnavailable("Injected recovery acknowledgement failure.")

        with (
            patch.object(turn_type, "mark_terminal", fail_after_terminal),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.sessions.reconcile_interrupted_turns()
        self.assertEqual(self.events(), before_events)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(claim.turn_id), before_turn)
        recovered = self.sessions.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (claim.turn_id,))
        duplicate, repeated_claim = self.submit()
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.state, "outcome_unknown")
        self.assertIsNone(repeated_claim)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        self.assertEqual(self.source.requests(), [])

    def test_restart_recovers_local_function_tool_claim_without_dispatching_it(self):
        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.app.services.agents.sessions.lifecycle.submission import (
            submit_function_tool_cli_turn,
        )
        from tools.repository.repository_paths import REPOSITORY_ROOT

        self.arrange_channel()
        arguments = dict(
            service=self.sessions,
            profile=self.profile,
            session_id=self.admission.binding.session_id,
            text_blocks=("Interrupted local function-tool task.",),
            generation_id=self.generation_id,
            idempotency_key=str(uuid4()),
        )
        _, claim = submit_function_tool_cli_turn(**arguments)
        self.assertEqual(claim.command_origin, "local.cli")
        restarted = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.reopen(),
        )
        recovered = restarted.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (claim.turn_id,))
        inspected = restarted.get_turn(session_id=claim.conversation_id, turn_id=claim.turn_id)
        self.assertEqual(inspected.state, "outcome_unknown")
        duplicate, repeated_claim = submit_function_tool_cli_turn(**arguments)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.state, "outcome_unknown")
        self.assertIsNone(repeated_claim)
        self.assertIsNone(restarted.claim_next_turn(generation_id=str(uuid4())))
        self.assertEqual(restarted.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertEqual(self.source.requests(), [])


class SQLiteSelectedRemoteTurnTests(SelectedRemoteTurnContract, unittest.TestCase):
    def setUp(self):
        setup_context_worker(self, test_profile.SQLiteProfileTests.setUp, expand_tool_result=False)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedRemoteTurnTests(SelectedRemoteTurnContract, unittest.TestCase):
    def setUp(self):
        setup_context_worker(
            self, test_profile.PostgreSQLProfileTests.setUp, expand_tool_result=False
        )

    reopen = test_profile.PostgreSQLProfileTests.reopen
