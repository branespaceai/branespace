"""Real Profile/session acceptance with exact remote input; no Run or native I/O."""

import os
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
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
from tests.integration.agents.function_tool_preparation.storage import fixture as selected_profiles
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.conversations.selected import PostgreSQLProvenanceFixture
from tests.support.substrate.home import sqlite_storage_provider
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
        self.addCleanup(self.sessions.close)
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
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
            tx.transaction() as s,
        ):
            route = authority.create_route(config, actor_id="local.node.operator", scope=s)
            route = authority.transition_route(
                config.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=s,
            )
        self.transport = object.__new__(_ChannelRouteTransport)
        self.transport.calls = SimpleNamespace(
            home=self.h.home, _storage_provider=sqlite_storage_provider(self.h.home)
        )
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
        with _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
            authority,
            _,
        ):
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
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
            tx.transaction() as s,
        ):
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

    def test_local_http_inspects_and_cancels_remote_work_without_personal_claim(self):
        _, claim = self.submit()
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        with TestClient(
            route_app(AppAgentSessionEndpoint(service=self.sessions, worker=None))
        ) as client:
            path = f"{PATH}/{claim.conversation_id}/turns/{claim.turn_id}"
            inspected = client.get(path, headers=AUTHORIZATION)
            self.assertEqual(inspected.status_code, 200, inspected.text)
            self.assertEqual(inspected.json()["state"], "running")
            cancelled = client.post(
                path + "/cancel",
                headers={**AUTHORIZATION, "Idempotency-Key": "local-cancel"},
                json={},
            )
            self.assertEqual(cancelled.status_code, 202, cancelled.text)
            self.assertEqual(cancelled.json()["turn"]["state"], "cancellation_requested")
            duplicate = client.post(
                path + "/cancel",
                headers={**AUTHORIZATION, "Idempotency-Key": "local-cancel"},
                json={},
            )
            self.assertEqual(duplicate.status_code, 202, duplicate.text)
            self.assertTrue(duplicate.json()["duplicate"])
            from branespace.data_layer.sqlite.agents.conversation_turns.store import (
                SQLiteAgentSessionTurnStore,
            )

            # The page already has the locator. Remote disclosure must still
            # acquire its canonical private inventory, without a general reread.
            with patch.object(
                SQLiteAgentSessionTurnStore,
                "get",
                autospec=True,
                side_effect=SQLiteAgentSessionTurnStore.get,
            ) as read:
                reloaded = client.get(f"{PATH}/{claim.conversation_id}", headers=AUTHORIZATION)
            self.assertEqual(reloaded.status_code, 200, reloaded.text)
            self.assertEqual(reloaded.json()["turns"][0]["turn_id"], claim.turn_id)
            self.assertEqual(read.call_count, 2)

    def test_restart_retains_remote_unknown_custody_after_route_revocation(self):
        _, claim = self.submit()
        with (
            _channel_records(sqlite_storage_provider(self.h.home), readonly=False) as (
                authority,
                tx,
            ),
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
            app_home=self.h.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        recovered = restarted.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (claim.turn_id,))
        self.assertEqual(restarted.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertIsNone(restarted.claim_next_turn(generation_id=str(uuid4())))
        inspected = restarted.get_turn(session_id=claim.conversation_id, turn_id=claim.turn_id)
        self.assertEqual(inspected.state, "outcome_unknown")

    def test_cancel_response_failure_preserves_committed_remote_cancellation(self):
        _, claim = self.submit()
        arguments = dict(
            session_id=claim.conversation_id,
            turn_id=claim.turn_id,
            command_origin="local.http",
            authority_scope="test:local-cancel",
            idempotency_key="lost-cancel-response",
        )
        with (
            patch.object(self.sessions, "get_turn", side_effect=ValueError("synthetic detail")),
            self.assertRaises(AgentSessionOutcomeUnknown) as caught,
        ):
            self.sessions.cancel_turn(**arguments)
        self.assertNotIn("synthetic detail", str(caught.exception))
        current = self.sessions.get_turn(session_id=claim.conversation_id, turn_id=claim.turn_id)
        self.assertEqual(current.state, "cancellation_requested")
        duplicate = self.sessions.cancel_turn(**arguments)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.latest_event_sequence, current.latest_event_sequence)


class SelectedChannelControlsContract(selected_profiles.ProfileFixture):
    """Original command owners and native stores; phone transport admission is a fixture."""

    def arrange_channel(self, *, conversation_id=None):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        with self.provider.session() as storage, storage.transaction() as scope:
            initialize_local_identity_in_session(storage, scope=scope)
        self.profile = self.prepare()
        chat_id = str(uuid4())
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
            chat_id,
            "participant-a",
            created.session.session_id if conversation_id is None else conversation_id,
            self.profile.record.preset_id,
            self.profile.record.revision,
            {},
            True,
            True,
            True,
            direction="incoming",
        )
        with (
            _channel_records(self.provider, readonly=False) as (authority, storage),
            storage.transaction() as scope,
        ):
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
            revision=route.revision,
            host_generation=self.mounted.computer_resources.host_generation_id,
        )
        transport.receiver = _create_channel_receiver(
            route=transport.binding, direction="incoming", require_current=lambda _: True
        )
        self.addCleanup(transport.close)
        self.enterContext(patch.object(transport, "require_current", return_value=True))
        self.message = ChannelIncomingText(
            str(uuid4()),
            "account-a",
            chat_id,
            "participant-a",
            "incoming",
            datetime.now(UTC).isoformat(),
            "A private phone task.",
        )

    def claim(self):
        _, turn = submit_function_tool_remote_turn(
            service=self.sessions,
            profile=self.profile,
            admission=self.transport.turn_admission(self.message),
            generation_id=str(uuid4()),
        )
        return turn

    def test_new_conversation_commits_owned_session_route_and_receipt(self):
        from branespace.app.services.governance.remote_channels.control import new_channel_session

        self.arrange_channel()
        message = replace(self.message, external_id=str(uuid4()), text="/new")
        result = new_channel_session(self.transport, message)
        self.assertFalse(result.duplicate)
        self.assertNotEqual(result.session.session_id, self.transport.binding.session_id)
        with _channel_records(self.reopen()) as (authority, storage):
            route = authority.route(self.transport.binding.route_id)
            self.assertEqual(route.configuration.session_id, result.session.session_id)
            self.assertEqual(route.revision, self.transport.binding.revision + 1)
            self.assertIsNotNone(
                authority.admission(route.configuration.route_id, message.external_id)
            )
            identity = storage.local_identity.read()
            from branespace.kernel.domain.governance.identity import PrincipalScope

            self.assertIsNotNone(
                storage.ownership.get_owned(
                    result.session.session_id,
                    PrincipalScope(identity.principal_id, identity.private_space_id),
                )
            )
        with self.assertRaises((RemoteChannelUnavailable, AgentSessionUnavailable)):
            new_channel_session(self.transport, message)

    def test_cancel_commits_exact_remote_turn_and_duplicate_does_not_repeat(self):
        from branespace.app.services.governance.remote_channels.control import cancel_channel_turn

        self.arrange_channel()
        turn = self.claim()
        message = replace(self.message, external_id=str(uuid4()), text="/cancel")
        result = cancel_channel_turn(self.transport, message, turn_id=turn.turn_id)
        self.assertEqual(result.turn.state, "cancellation_requested")
        self.assertFalse(result.duplicate)
        with _channel_records(self.reopen()) as (authority, storage):
            receipt = authority.admission(self.transport.binding.route_id, message.external_id)
            self.assertIsNotNone(receipt)
            head = storage.events.head_sequence()
        duplicate = cancel_channel_turn(self.transport, message, turn_id=turn.turn_id)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.latest_event_sequence, result.turn.latest_event_sequence)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.head_sequence(), head)
            self.assertEqual(storage.turns.get(turn.turn_id).state.value, "cancellation_requested")

    def control_command(self, kind):
        from functools import partial

        from branespace.app.services.governance.remote_channels.control import (
            cancel_channel_turn,
            new_channel_session,
        )

        self.arrange_channel()
        message = replace(self.message, external_id=str(uuid4()), text="/" + kind)
        if kind == "new":
            return message, partial(new_channel_session, self.transport, message), None
        turn = self.claim()
        return (
            message,
            partial(cancel_channel_turn, self.transport, message, turn_id=turn.turn_id),
            turn,
        )

    def head(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.events.head_sequence()

    def test_busy_new_and_wrong_conversation_cancel_have_no_receipt(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionError
        from branespace.app.services.governance.remote_channels.control import (
            cancel_channel_turn,
            new_channel_session,
        )

        self.arrange_channel()
        turn = self.claim()
        message = replace(self.message, external_id=str(uuid4()), text="/new")
        before = self.head()
        with self.assertRaises(AgentSessionError):
            new_channel_session(self.transport, message)
        self.assertEqual(self.head(), before)
        self.arrange_channel()
        message = replace(self.message, external_id=str(uuid4()), text="/cancel")
        before = self.head()
        with self.assertRaises(AgentSessionError):
            cancel_channel_turn(self.transport, message, turn_id=turn.turn_id)
        self.assertEqual(self.head(), before)

    def test_paused_route_denies_both_control_commands_without_writes(self):
        for kind in ("new", "cancel"):
            with self.subTest(kind=kind):
                _, command, _ = self.control_command(kind)
                with (
                    _channel_records(self.provider, readonly=False) as (authority, storage),
                    storage.transaction() as scope,
                ):
                    authority.transition_route(
                        self.transport.binding.route_id,
                        expected_revision=self.transport.binding.revision,
                        state="paused",
                        actor_id="local.node.operator",
                        scope=scope,
                    )
                before = self.head()
                with self.assertRaises((RemoteChannelUnavailable, AgentSessionUnavailable)):
                    command()
                self.assertEqual(self.head(), before)

    def test_failure_after_control_recording_rolls_back_the_complete_command(self):
        for kind, target in (
            (
                "new",
                "branespace.kernel.services.permissions.remote_channels.RemoteChannelAuthority.replace_session",
            ),
            (
                "cancel",
                "branespace.app.services.agents.sessions.personal.operations.cancel_turn_in_current_transaction",
            ),
        ):
            with self.subTest(kind=kind):
                message, command, _ = self.control_command(kind)
                before = self.head()
                failure = ValueError if kind == "new" else AgentSessionUnavailable
                with (
                    patch(target, side_effect=ValueError("injected precommit failure")),
                    self.assertRaises(failure),
                ):
                    command()
                self.assertEqual(self.head(), before)
                with _channel_records(self.reopen()) as (authority, _):
                    self.assertEqual(
                        authority.route(self.transport.binding.route_id), self.transport.route
                    )
                    self.assertIsNone(
                        authority.admission(self.transport.binding.route_id, message.external_id)
                    )

    def test_foreign_transaction_participant_is_rejected_before_control_writes(self):
        from tests.support.conversations.selected import SessionIntercept

        for kind in ("new", "cancel"):
            with self.subTest(kind=kind):
                _, command, _ = self.control_command(kind)
                before = self.head()
                with self.provider.session(readonly=True) as other:

                    def substitute(storage, _, readonly):
                        if not readonly:
                            storage.channel_records = other.channel_records

                    self.transport.calls._storage_provider = SessionIntercept(
                        self.provider, substitute
                    )
                    with self.assertRaises(AgentSessionUnavailable):
                        command()
                self.assertEqual(self.head(), before)

    def test_lost_commit_acknowledgement_keeps_one_committed_result_without_retry(self):
        from contextlib import contextmanager

        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )
        from tests.support.conversations.selected import SessionIntercept

        for kind in ("new", "cancel"):
            with self.subTest(kind=kind):
                message, command, turn = self.control_command(kind)
                commits = []

                def lose_acknowledgement(storage, _, readonly, *, observed_commits=commits):
                    if readonly:
                        return
                    transaction = storage.transaction

                    @contextmanager
                    def uncertain():
                        with transaction() as scope:
                            yield scope
                        observed_commits.append(1)
                        raise TransactionCommitOutcomeUnknownError("injected lost acknowledgement")

                    storage.transaction = uncertain

                self.transport.calls._storage_provider = SessionIntercept(
                    self.provider, lose_acknowledgement
                )
                with self.assertRaises(AgentSessionOutcomeUnknown):
                    command()
                self.assertEqual(commits, [1])
                with _channel_records(self.reopen()) as (authority, storage):
                    self.assertIsNotNone(
                        authority.admission(self.transport.binding.route_id, message.external_id)
                    )
                    if kind == "new":
                        self.assertEqual(
                            authority.route(self.transport.binding.route_id).revision,
                            self.transport.binding.revision + 1,
                        )
                    else:
                        self.assertEqual(
                            storage.turns.get(turn.turn_id).state.value, "cancellation_requested"
                        )

    def test_cancellation_response_failure_preserves_committed_state_and_uncertainty(self):
        _, command, turn = self.control_command("cancel")
        with (
            patch.object(
                AgentSessionService, "get_turn", side_effect=ValueError("private fault detail")
            ),
            self.assertRaises(AgentSessionOutcomeUnknown) as caught,
        ):
            command()
        self.assertNotIn("private fault detail", str(caught.exception))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.turns.get(turn.turn_id).state.value, "cancellation_requested")

    def test_session_close_failure_after_commit_preserves_uncertain_control_result(self):
        from contextlib import contextmanager

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        for kind in ("new", "cancel"):
            with self.subTest(kind=kind):
                message, command, turn = self.control_command(kind)
                closed = []

                @contextmanager
                def fail_close(*, readonly=False, provider=self.provider, exits=closed):
                    with provider.session(readonly=readonly) as storage:
                        yield storage
                    if not readonly:
                        exits.append(1)
                        raise ConversationStorageError("injected session close failure")

                self.transport.calls._storage_provider = SimpleNamespace(session=fail_close)
                with self.assertRaises(AgentSessionOutcomeUnknown):
                    command()
                self.assertEqual(closed, [1])
                with _channel_records(self.reopen()) as (authority, storage):
                    self.assertIsNotNone(
                        authority.admission(self.transport.binding.route_id, message.external_id)
                    )
                    if kind == "new":
                        self.assertEqual(
                            authority.route(self.transport.binding.route_id).revision,
                            self.transport.binding.revision + 1,
                        )
                    else:
                        self.assertEqual(
                            storage.turns.get(turn.turn_id).state.value, "cancellation_requested"
                        )

    def test_foreign_principal_route_cannot_replace_a_private_conversation(self):
        from branespace.app.services.governance.remote_channels.control import new_channel_session
        from tests.support.conversations.selected import SelectedProvenanceFixture

        _, foreign_id, _ = SelectedProvenanceFixture.foreign_conversation(self)
        self.arrange_channel(conversation_id=foreign_id)
        message = replace(self.message, external_id=str(uuid4()), text="/new")
        before = self.head()
        with self.assertRaises(AgentSessionUnavailable):
            new_channel_session(self.transport, message)
        self.assertEqual(self.head(), before)

    def selected_provider(self):
        return self.provider

    def reopen(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        return select_core_storage(self.home).conversation_storage()


class SQLiteSelectedChannelControlTests(SelectedChannelControlsContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "disposable TLS PostgreSQL required"
)
class PostgreSQLSelectedChannelControlTests(
    SelectedChannelControlsContract, PostgreSQLProvenanceFixture
):
    def setUp(self):
        super().setUp()
        self.provider = self.reopen()
        selected_profiles.arrange(self)
