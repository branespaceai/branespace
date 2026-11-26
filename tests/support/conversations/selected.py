"""Native CLI fixtures for private invocation provenance and causality."""

from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from json import loads
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import MODEL_INVOCATION_EVENT_SOURCE
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli
from tests.support.conversations.events import capability_trace_payload, model_terminal_payload
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import LocalCliTestCase


class SessionIntercept:
    """Change one logical participant while retaining its actual native session."""

    def __init__(self, provider, configure):
        self.provider = provider
        self.configure = configure
        self.sessions = []

    @contextmanager
    def session(self, *, readonly=False):
        self.sessions.append(readonly)
        with self.provider.session(readonly=readonly) as session:
            self.configure(session, len(self.sessions), readonly)
            yield session


class SelectedProvenanceFixture:
    foreign_conversation = cli.SelectedConversationCliContract.foreign_conversation

    def selected_provider(self):
        return self.provider

    def command(self, *arguments):
        code, output, error = self.run_cli(["conversations", *arguments, "--home", str(self.home)])
        self.assertEqual((code, error), (0, ""), output + error)
        return loads(output)

    def with_provider(self, provider, *arguments):
        with patch(
            "branespace.app.cli.main.select_core_storage",
            return_value=SimpleNamespace(conversation_storage=lambda: provider),
        ):
            return LocalCliTestCase.run_cli(
                self, ["conversations", *arguments, "--home", str(self.home)]
            )

    def seed(self):
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.conversation_storage()
        self.created = self.command(
            "create-text-message",
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--text",
            "private provenance seed",
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            self.model = self.model_event(session)
            self.trace = self.trace_event(session)
        return self.created

    def model_event(self, session, *, state="completed"):
        return session.events.append(
            event_type=f"kernel.model.invocation.{state}",
            actor_id="fixture",
            source=MODEL_INVOCATION_EVENT_SOURCE,
            payload=model_terminal_payload(terminal_state=state, invocation_id=str(uuid4())),
        )

    def trace_event(self, session):
        return session.events.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id="fixture",
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload={**capability_trace_payload(), "invocation_id": str(uuid4())},
        )

    def link(self, message_id, event_id, relation_type, *, count=1):
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            registry = registry_for(session)
            return tuple(
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=relation_type,
                    participants=(
                        RelationParticipant("message", RelationTargetType.BRANE, message_id, 1),
                        RelationParticipant(
                            "model_invocation_event", RelationTargetType.EVENT, event_id, 2
                        ),
                    ),
                    actor_id=None,
                )
                for _ in range(count)
            )

    def event_head(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.head_sequence()

    def record_arguments(self, *, model_id=None, trace_id=None):
        return (
            "record-model-capability-request",
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--model-invocation-event-id",
            model_id or self.model.id,
            "--capability-invocation-trace-event-id",
            trace_id or self.trace.id,
        )

    def chain(self):
        self.seed()
        self.recorded = self.command(*self.record_arguments())
        self.result = self.command(
            "append-capability-result-message",
            self.created["conversation_id"],
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--trace-event-id",
            self.trace.id,
            "--text",
            "private result representation",
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            self.follow_up = self.model_event(session)
        self.input_relation = self.link(
            self.result["message_id"],
            self.follow_up.id,
            "core.message.used_as_model_invocation_input",
        )[0]

    def chain_arguments(self):
        return (
            "turn-step",
            "inspect",
            "--model-invocation-event-id",
            self.model.id,
            "--capability-invocation-trace-event-id",
            self.trace.id,
            "--capability-result-message-id",
            self.result["message_id"],
            "--follow-up-model-invocation-event-id",
            self.follow_up.id,
        )


class SQLiteProvenanceFixture(SelectedProvenanceFixture, LocalCliTestCase):
    setUp = cli.SQLiteSelectedConversationCliTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLProvenanceFixture(
    SelectedProvenanceFixture, cli.PostgreSQLTLSFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    run_cli = cli.PostgreSQLSelectedConversationCliTests.run_cli
