from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from json import loads
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations import (
    append_capability_result_message,
    create_text_message,
    inspect_capability_invocation_message_links,
    inspect_message_capability_result_provenance,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli_fixture
from tests.support.conversations.events import append_capability_trace_event
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import LocalCliTestCase
from tests.support.substrate.home import initialized_home


class ConversationCapabilityResultProvenanceTests(unittest.TestCase):
    def test_inspect_message_capability_result_provenance_reports_trace_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            trace = append_capability_trace_event(app_home)
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace.id,
                text_blocks=("private search result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message_capability_result_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=result_message.message_id,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertEqual(result.message_id, result_message.message_id)
        self.assertEqual(result.brane_type, "core.message")
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(
            relation.relation_type,
            CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
        )
        self.assertEqual(
            relation.relation_id,
            result_message.capability_result_provenance_relation_id,
        )
        self.assertEqual(relation.message_id, result_message.message_id)
        self.assertEqual(relation.trace_event_id, trace.id)
        self.assertIsNone(relation.relation_error)
        self.assertTrue(relation.trace_event.found)
        self.assertEqual(
            relation.trace_event.event_type,
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        )
        self.assertEqual(relation.trace_event.invocation_id, "capability-invocation-1")
        self.assertEqual(relation.trace_event.invocation_state, "succeeded")
        self.assertEqual(relation.trace_event.capability_name, "fixture.search")
        self.assertEqual(
            relation.trace_event.selected_provider_plugin_id,
            "ai.branespace.fixture.search",
        )
        self.assertNotIn("private search result", repr(result))

    def test_inspect_message_without_capability_result_provenance_reports_empty(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            message = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="ordinary private text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            result = inspect_message_capability_result_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=message.message_id,
            )

        self.assertTrue(result.found)
        self.assertEqual(result.relation_count, 0)
        self.assertEqual(result.relations, ())
        self.assertNotIn("ordinary private text", repr(result))

    def test_inspect_capability_invocation_message_links_reports_linked_messages(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            trace = append_capability_trace_event(app_home)
            result_message = append_capability_result_message(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace.id,
                text_blocks=("private linked result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_capability_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                trace_event_id=trace.id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.trace_event_id, trace.id)
        self.assertTrue(result.trace_event.found)
        self.assertEqual(result.trace_event.invocation_state, "succeeded")
        self.assertEqual(result.relation_count, 1)
        self.assertEqual(result.relations[0].message_id, result_message.message_id)
        self.assertEqual(result.relations[0].trace_event_id, trace.id)
        self.assertNotIn("private linked result", repr(result))


class SelectedCapabilityMessageContract:
    foreign_conversation = cli_fixture.SelectedConversationCliContract.foreign_conversation

    def selected_provider(self):
        return self.provider

    def with_provider(self, provider, *arguments):
        with patch(
            "branespace.app.cli.main.select_core_storage",
            return_value=SimpleNamespace(conversation_storage=lambda: provider),
        ):
            return LocalCliTestCase.run_cli(
                self, ["conversations", *arguments, "--home", str(self.home)]
            )

    def events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def command(self, *arguments):
        code, output, error = self.run_cli(["conversations", *arguments, "--home", str(self.home)])
        self.assertEqual(code, 0, output + error)
        self.assertEqual(error, "")
        return loads(output)

    def seed(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from tests.support.conversations.events import capability_trace_payload

        self.provider = select_core_storage(self.home).conversation_storage()
        created = self.command(
            "create-text-message",
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--text",
            "private seed",
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            trace = session.events.append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id="test",
                source="kernel.capabilities.invocation",
                payload=capability_trace_payload(),
            )
        self.trace = trace
        return created

    def append_arguments(self, conversation_id, *, trace_id=None):
        return [
            "append-capability-result-message",
            conversation_id,
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--trace-event-id",
            trace_id or self.trace.id,
            "--text",
            "private capability representation",
        ]

    def test_cli_records_and_inspects_private_capability_result_in_both_directions(self):
        created = self.seed()
        result = self.command(*self.append_arguments(created["conversation_id"]))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            head = session.events.head_sequence()
        for direction, anchor in (
            ("capability-result-message", result["message_id"]),
            ("capability-invocation", self.trace.id),
        ):
            inspected = self.command("provenance", direction, anchor)
            self.assertIsNone(inspected["database_error"])
            self.assertEqual(inspected["relation_count"], 1)
            self.assertEqual(inspected["relations"][0]["message_id"], result["message_id"])
            self.assertEqual(inspected["relations"][0]["trace_event_id"], self.trace.id)
            self.assertNotIn("private capability representation", repr(inspected))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.head_sequence(), head)
        window = self.command("window", created["conversation_id"], "--include-content")
        self.assertEqual(window["returned_count"], 2)
        self.assertIn("private capability representation", repr(window))

    def link(self, message_id, *, count=1):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            registry = registry_for(session)
            return tuple(
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                    participants=(
                        RelationParticipant("message", RelationTargetType.BRANE, message_id, 1),
                        RelationParticipant(
                            "capability_invocation_event",
                            RelationTargetType.EVENT,
                            self.trace.id,
                            2,
                        ),
                    ),
                    actor_id=None,
                )
                for _ in range(count)
            )

    def test_private_owner_filter_precedes_limit_and_hides_foreign_message_links(self):
        from branespace.app.services.agents.conversations.messages.storage import personal_scope

        created = self.seed()
        _, _, foreign = self.foreign_conversation()
        self.link(foreign.message_id, count=100)
        result = self.command(*self.append_arguments(created["conversation_id"]))
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            relation_ids = session.conversations.private_message_relation_ids(
                personal_scope(session),
                event_id=self.trace.id,
                relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
                limit=1,
            )
        self.assertEqual(relation_ids, (result["capability_result_provenance_relation_id"],))
        inspected = self.command("provenance", "capability-invocation", self.trace.id)
        self.assertEqual(inspected["relation_count"], 1)
        self.assertEqual(inspected["relations"][0]["message_id"], result["message_id"])
        self.assertNotIn(foreign.message_id, repr(inspected))
        hidden = self.command("provenance", "capability-result-message", foreign.message_id)
        self.assertFalse(hidden["found"])
        self.assertIsNone(hidden["database_error"])
        self.assertEqual(hidden["relations"], [])

    def test_actor_attribution_cannot_authorize_append_to_a_foreign_conversation(self):
        self.seed()
        principal, conversation, _ = self.foreign_conversation()
        before = self.events()
        objects = set((self.home / "objects").rglob("*"))
        code, output, error = self.run_cli(
            [
                "conversations",
                *self.append_arguments(conversation),
                "--actor-id",
                principal,
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("Private conversation is unavailable", error)
        self.assertEqual(self.events(), before)
        self.assertEqual(set((self.home / "objects").rglob("*")), objects)

    def test_malformed_trace_rejects_recording_and_discloses_only_bounded_diagnostics(self):
        created = self.seed()
        with self.provider.session() as session, session.transaction():
            malformed = session.events.append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=None,
                source="kernel.capabilities.invocation",
                payload={"schema_version": 1, "private": "never disclose this value"},
            )
        before = self.events()
        code, output, error = self.run_cli(
            [
                "conversations",
                *self.append_arguments(created["conversation_id"], trace_id=malformed.id),
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("trace event is invalid", error)
        inspected = self.command("provenance", "capability-invocation", malformed.id)
        self.assertEqual(inspected["trace_event"]["event_error"], "trace event payload invalid")
        self.assertNotIn("never disclose", repr(inspected) + error)
        self.assertEqual(self.events(), before)

    def interrupted_recording(self, fault):
        from branespace.kernel.domain.substrate.branes import BraneValidationError
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.events import EventReadError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        created = self.seed()
        before = self.events()
        provider, trace_id = self.provider, self.trace.id
        attempts, interceptions = [], []

        class InterruptedProvider:
            @contextmanager
            def session(self, **options):
                readonly = options.get("readonly", False)
                with provider.session(**options) as session:
                    if not readonly:
                        original_transaction = session.transaction
                        original_read = session.events.get_event
                        original_relation = session.relations.create_relation
                        original_history = session.history.require_current

                        @contextmanager
                        def transaction():
                            attempts.append(True)
                            try:
                                with original_transaction() as scope:
                                    yield scope
                                    if fault in ("rollback", "rollback_ack"):
                                        interceptions.append(fault)
                                        raise ConversationStorageError(
                                            "private rollback diagnostic"
                                        )
                            except ConversationStorageError:
                                if fault == "rollback_ack":
                                    raise TransactionRollbackOutcomeUnknownError(
                                        "private rollback diagnostic"
                                    ) from None
                                raise
                            if fault == "commit_ack":
                                interceptions.append(fault)
                                raise TransactionCommitOutcomeUnknownError(
                                    "private commit diagnostic"
                                )

                        def read(event_id):
                            event = original_read(event_id)
                            if fault == "trace" and event_id == trace_id:
                                interceptions.append(fault)
                                return replace(event, id=str(uuid4()))
                            return event

                        def relation(**values):
                            if (
                                fault == "provenance"
                                and values["relation_type"]
                                == CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE
                            ):
                                interceptions.append(fault)
                                raise BraneValidationError("private relation diagnostic")
                            return original_relation(**values)

                        def history(expected, **values):
                            if fault == "history" and expected is not None:
                                interceptions.append(fault)
                                expected = replace(
                                    expected,
                                    identity=replace(expected.identity, store_id=str(uuid4())),
                                )
                            return original_history(expected, **values)

                        session.transaction = transaction
                        session.events.get_event = read
                        session.relations.create_relation = relation
                        session.history.require_current = history
                    elif attempts and fault == "readback":

                        def unavailable(event_id):
                            interceptions.append(fault)
                            raise EventReadError("private read diagnostic")

                        session.events.get_event = unavailable
                    yield session

        code, output, error = self.with_provider(
            InterruptedProvider(), *self.append_arguments(created["conversation_id"])
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertEqual(attempts, [True])
        self.assertEqual(interceptions, [fault])
        self.assertNotIn("private", error)
        if fault in ("commit_ack", "rollback_ack", "readback"):
            self.assertIn("unconfirmed", error)
        else:
            self.assertNotIn("unconfirmed", error)
        committed = fault in ("commit_ack", "readback")
        after = self.events()
        if committed:
            self.assertEqual(after[: len(before)], before)
            self.assertEqual(len(after) - len(before), 4)
        else:
            self.assertEqual(after, before)
        window = self.command("window", created["conversation_id"], "--include-content")
        self.assertEqual(window["returned_count"], 2 if committed else 1)
        inspected = self.command("provenance", "capability-invocation", self.trace.id)
        self.assertEqual(inspected["relation_count"], 1 if committed else 0)

    def test_provenance_failure_rolls_back_message_content_reference_and_membership(self):
        self.interrupted_recording("provenance")

    def test_known_rollback_leaves_no_partial_message_graph(self):
        self.interrupted_recording("rollback")

    def test_unknown_rollback_does_not_authorize_retry(self):
        self.interrupted_recording("rollback_ack")

    def test_lost_commit_acknowledgement_keeps_one_graph_and_does_not_retry(self):
        self.interrupted_recording("commit_ack")

    def test_failed_committed_readback_reports_unconfirmed_without_retry(self):
        self.interrupted_recording("readback")

    def test_writer_revalidates_the_exact_trace_before_recording(self):
        self.interrupted_recording("trace")

    def test_writer_rejects_a_different_captured_history_before_recording(self):
        self.interrupted_recording("history")

    def test_provenance_projection_cannot_substitute_its_canonical_event(self):
        created = self.seed()
        result = self.command(*self.append_arguments(created["conversation_id"]))
        provider, trace_id = self.provider, self.trace.id
        relation_id = result["capability_result_provenance_relation_id"]
        before = self.events()
        interceptions = []

        class ForgedProjectionProvider:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original_get = session.relations.get_relation
                    original_list = session.relations.list_relations_for_target_by_types

                    def forged(relation):
                        if relation is not None and relation.id == relation_id:
                            interceptions.append(True)
                            return replace(relation, source_event_id=trace_id)
                        return relation

                    session.relations.get_relation = lambda key: forged(original_get(key))
                    session.relations.list_relations_for_target_by_types = lambda **values: tuple(
                        forged(relation) for relation in original_list(**values)
                    )
                    yield session

        for direction, anchor in (
            ("capability-result-message", result["message_id"]),
            ("capability-invocation", trace_id),
        ):
            before_interception = len(interceptions)
            code, output, error = self.with_provider(
                ForgedProjectionProvider(), "provenance", direction, anchor
            )
            self.assertEqual((code, error), (0, ""))
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["relations"], [])
            self.assertGreater(len(interceptions), before_interception)
        self.assertEqual(self.events(), before)

    def test_failed_read_snapshot_cleanup_withholds_results_and_prevents_new_writes(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        created = self.seed()
        result = self.command(*self.append_arguments(created["conversation_id"]))
        provider, before = self.provider, self.events()
        failures, writes = [], []

        class FailedSnapshotProvider:
            @contextmanager
            def session(self, **options):
                if not options.get("readonly", False):
                    writes.append(True)
                with provider.session(**options) as session:
                    original_snapshot = session.read_snapshot

                    @contextmanager
                    def snapshot():
                        with original_snapshot():
                            yield
                        failures.append(True)
                        raise TransactionRollbackOutcomeUnknownError("private cleanup diagnostic")

                    session.read_snapshot = snapshot
                    yield session

        for direction, anchor in (
            ("capability-result-message", result["message_id"]),
            ("capability-invocation", self.trace.id),
        ):
            code, output, error = self.with_provider(
                FailedSnapshotProvider(), "provenance", direction, anchor
            )
            self.assertEqual((code, error), (0, ""))
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["relations"], [])
            self.assertNotIn("private cleanup diagnostic", output)
        code, output, error = self.with_provider(
            FailedSnapshotProvider(), *self.append_arguments(created["conversation_id"])
        )
        self.assertEqual((code, output), (1, ""))
        self.assertNotIn("private", error)
        self.assertEqual(writes, [])
        self.assertEqual(len(failures), 3)
        self.assertEqual(self.events(), before)

    def test_provenance_inspection_retains_one_native_snapshot_during_another_write(self):
        created = self.seed()
        first = self.command(*self.append_arguments(created["conversation_id"]))
        provider, home, trace_id = self.provider, self.home, self.trace.id
        concurrent, failures = [], []
        writer_ready, allow_commit = Event(), Event()

        class WriterProvider:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    if not options.get("readonly", False):
                        original_transaction = session.transaction

                        @contextmanager
                        def transaction():
                            with original_transaction() as scope:
                                yield scope
                                writer_ready.set()
                                if not allow_commit.wait(5):
                                    raise TimeoutError("Test writer was not released.")

                        session.transaction = transaction
                    yield session

        def write():
            try:
                concurrent.append(
                    append_capability_result_message(
                        home=home,
                        storage_provider=WriterProvider(),
                        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                        conversation_id=created["conversation_id"],
                        trace_event_id=trace_id,
                        text_blocks=("concurrent private result",),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                )
            except BaseException as exc:
                failures.append(exc)
                writer_ready.set()

        writer = Thread(target=write, daemon=True)

        class ConcurrentWriterProvider:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original_snapshot = session.read_snapshot

                    @contextmanager
                    def snapshot():
                        with original_snapshot():
                            session.events.head_sequence()
                            writer.start()
                            if not writer_ready.wait(5):
                                raise TimeoutError("Test writer did not reach settlement.")
                            allow_commit.set()
                            yield

                    session.read_snapshot = snapshot
                    yield session

        try:
            code, output, error = self.with_provider(
                ConcurrentWriterProvider(), "provenance", "capability-invocation", trace_id
            )
        finally:
            allow_commit.set()
            if writer.ident is not None:
                writer.join(8)
        self.assertFalse(writer.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual((code, error), (0, ""))
        inspected = loads(output)
        self.assertEqual(len(concurrent), 1)
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(inspected["relation_count"], 1)
        self.assertEqual(inspected["relations"][0]["message_id"], first["message_id"])
        after = self.command("provenance", "capability-invocation", trace_id)
        self.assertEqual(after["relation_count"], 2)


class SQLiteSelectedCapabilityMessageTests(SelectedCapabilityMessageContract, LocalCliTestCase):
    setUp = cli_fixture.SQLiteSelectedConversationCliTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedCapabilityMessageTests(
    SelectedCapabilityMessageContract,
    cli_fixture.PostgreSQLTLSFixture,
    unittest.TestCase,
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

    run_cli = cli_fixture.PostgreSQLSelectedConversationCliTests.run_cli


if __name__ == "__main__":
    unittest.main()
