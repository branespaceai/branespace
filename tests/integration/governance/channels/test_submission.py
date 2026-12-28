"""Real Profile/session acceptance with exact remote input; no Run or native I/O."""

import os
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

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
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tool_preparation.storage import fixture as selected_profiles
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.support.conversations.selected import PostgreSQLProvenanceFixture
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


def _bind_incoming_channel(
    case, *, home, mounted, provider_factory, chat_id, text, conversation_id=None
):
    created = case.sessions.create_session(
        command_origin="local.cli",
        authority_scope=f"app_home:{home}",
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
        case.profile.record.preset_id,
        case.profile.record.revision,
        {},
        True,
        True,
        True,
        direction="incoming",
    )
    with (
        _channel_records(provider_factory(), readonly=False) as (authority, storage),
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
    case.transport = transport = object.__new__(_ChannelRouteTransport)
    transport.calls = SimpleNamespace(home=home, _storage_provider=provider_factory())
    transport.route, transport._closed = route, False
    transport.binding = config.binding(
        revision=route.revision,
        host_generation=mounted.computer_resources.host_generation_id,
    )
    transport.receiver = _create_channel_receiver(
        route=transport.binding, direction="incoming", require_current=lambda _: True
    )
    case.addCleanup(transport.close)
    case.enterContext(patch.object(transport, "require_current", return_value=True))
    case.message = ChannelIncomingText(
        str(uuid4()),
        "account-a",
        chat_id,
        "participant-a",
        "incoming",
        datetime.now(UTC).isoformat(),
        text,
    )


def _arrange_selected_channel(case, *, text, chat_id=None, conversation_id=None):
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )

    with case.provider.session() as storage, storage.transaction() as scope:
        initialize_local_identity_in_session(storage, scope=scope)
    case.profile = case.prepare()
    if chat_id is None:
        chat_id = str(uuid4())
    case.sessions = AgentSessionService(
        app_home=case.home,
        plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        storage_provider=case.provider,
    )
    case.addCleanup(case.sessions.close)
    _bind_incoming_channel(
        case,
        home=case.home,
        mounted=case.mounted,
        provider_factory=lambda: case.provider,
        chat_id=chat_id,
        text=text,
        conversation_id=conversation_id,
    )


def _revoke_route(provider, admission):
    with (
        _channel_records(provider, readonly=False) as (authority, tx),
        tx.transaction() as scope,
    ):
        authority.transition_route(
            admission.binding.route_id,
            expected_revision=admission.binding.revision,
            state="revoked",
            actor_id="local.node.operator",
            scope=scope,
        )


class RemoteSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolProfilePreparationTests()
        self.f.addCleanup = self.addCleanup
        self.h = self.f.harness()
        self.profile = prepare_function_tool_profile(**self.f.arguments(self.h))
        self.sessions = AgentSessionService(
            app_home=self.h.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(self.sessions.close)
        _bind_incoming_channel(
            self,
            home=self.h.home,
            mounted=self.h.mounted,
            provider_factory=lambda: sqlite_storage_provider(self.h.home),
            chat_id="chat-a",
            text="Help with this task from my phone.",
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

    def test_restart_retains_remote_unknown_custody_after_route_revocation(self):
        _, claim = self.submit()
        _revoke_route(sqlite_storage_provider(self.h.home), self.admission)
        restarted = AgentSessionService(
            app_home=self.h.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(restarted.close)
        recovered = restarted.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (claim.turn_id,))
        self.assertEqual(restarted.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertIsNone(restarted.claim_next_turn(generation_id=str(uuid4())))
        inspected = restarted.get_turn(session_id=claim.conversation_id, turn_id=claim.turn_id)
        self.assertEqual(inspected.state, "outcome_unknown")


class SelectedChannelControlsContract(selected_profiles.ProfileFixture):
    """Original command owners and native stores; phone transport admission is a fixture."""

    def arrange_channel(self, *, conversation_id=None):
        _arrange_selected_channel(
            self, text="A private phone task.", conversation_id=conversation_id
        )

    def claim(self):
        _, turn = submit_function_tool_remote_turn(
            service=self.sessions,
            profile=self.profile,
            admission=self.transport.turn_admission(self.message),
            generation_id=str(uuid4()),
        )
        return turn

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

    def _assert_committed_control(self, kind, message, turn):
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
                self._assert_committed_control(kind, message, turn)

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
                self._assert_committed_control(kind, message, turn)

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

        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        return selected.conversation_storage()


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
