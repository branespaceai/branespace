from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.conversations.provenance.model_capability_causality as causality_service
from branespace.app.services.agents.conversations import (
    ConversationCommandError,
    record_model_capability_request_causality,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_event_result_by_id
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
)
from tests.support.conversations import selected as native_fixture
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_event,
    append_model_invocation_event,
)
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    write_stale_core_conversations_manifest,
)
from tests.support.substrate.home import initialized_home


class ModelCapabilityRequestCausalityTests(unittest.TestCase):
    def test_missing_command_origin_fails_before_home_or_database_work(self) -> None:
        for command_origin in (None, ""):
            with (
                self.subTest(command_origin=command_origin),
                patch.object(causality_service, "resolve_home") as resolve_home,
                self.assertRaisesRegex(
                    ConversationCommandError,
                    "conversation command is not allowed from this origin.",
                ),
            ):
                record_model_capability_request_causality(
                    storage_provider=SQLiteConversationStorageProvider(
                        database_path(Path("/unused"))
                    ),
                    home=Path("/unused"),
                    plugin_source_roots=(),
                    model_invocation_event_id="unused-model-event",
                    capability_invocation_trace_event_id="unused-trace-event",
                    command_origin=command_origin,
                )
            resolve_home.assert_not_called()

    def test_record_model_capability_request_creates_event_to_event_relation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            result = record_model_capability_request_causality(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )
            self.assertEqual(len(relations), 1)
            relation = relations[0]
            link_event = read_event_result_by_id(
                database_path(app_home), event_id=relation.source_event_id
            )

        assert link_event is not None and link_event.event is not None
        self.assertEqual(link_event.event.actor_id, "local-user")
        self.assertEqual(result.state, "created")
        self.assertEqual(
            result.command_name,
            "kernel.conversations.record_model_capability_request",
        )
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(
            result.relation_type,
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(result.model_invocation_event_id, model_event.id)
        self.assertEqual(result.model_invocation_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.model_invocation_id, "model-invocation-1")
        self.assertEqual(result.selected_model_id, "deterministic.echo")
        self.assertEqual(result.capability_invocation_trace_event_id, trace_event.id)
        self.assertEqual(result.trace_event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        self.assertEqual(result.trace_invocation_id, "capability-invocation-1")
        self.assertEqual(result.trace_invocation_state, "succeeded")
        self.assertEqual(result.trace_capability_name, "fixture.search")
        self.assertEqual(relation.id, result.relation_id)
        self.assertEqual(relation.relation_type, result.relation_type)
        self.assertEqual(
            [
                (
                    participant.role,
                    participant.target_type.value,
                    participant.target_id,
                    participant.position,
                )
                for participant in relation.participants
            ],
            [
                ("model_invocation_event", "event", model_event.id, 1),
                ("capability_invocation_event", "event", trace_event.id, 2),
            ],
        )
        self.assertNotIn("private model output", repr(result))
        self.assertNotIn("private capability result", repr(result))

    def test_record_model_capability_request_is_idempotent_for_same_event_pair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            first = record_model_capability_request_causality(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            second = record_model_capability_request_causality(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                model_invocation_event_id=model_event.id,
                capability_invocation_trace_event_id=trace_event.id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(first.state, "created")
        self.assertEqual(second.state, "found")
        self.assertEqual(second.relation_id, first.relation_id)
        self.assertEqual([relation.id for relation in relations], [first.relation_id])

    def test_concurrent_record_model_capability_request_is_idempotent_for_same_event_pair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def record() -> None:
                try:
                    barrier.wait(timeout=10)
                    results.append(
                        record_model_capability_request_causality(
                            storage_provider=SQLiteConversationStorageProvider(
                                database_path(app_home)
                            ),
                            home=app_home,
                            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                            model_invocation_event_id=model_event.id,
                            capability_invocation_trace_event_id=trace_event.id,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        )
                    )
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            threads = tuple(threading.Thread(target=record) for _ in range(2))
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sorted(result.state for result in results), ["created", "found"])
        self.assertEqual({result.relation_id for result in results}, {relations[0].id})
        self.assertEqual(len(relations), 1)

    def test_missing_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "model invocation event was not found",
            ):
                record_model_capability_request_causality(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id="missing-model-event",
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=trace_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())

    def test_failed_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="failed")
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "expected kernel.model.invocation.completed",
            ):
                record_model_capability_request_causality(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())

    def test_malformed_model_event_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_event(
                app_home,
                event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                source=MODEL_INVOCATION_EVENT_SOURCE,
                payload={"schema_version": 1, "terminal_reason": "private model output"},
            )
            trace_event = append_capability_trace_event(app_home)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "model invocation event is invalid",
            ) as raised:
                record_model_capability_request_causality(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())
        self.assertNotIn("private model output", str(raised.exception))

    def test_stale_source_contract_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable",
            ):
                record_model_capability_request_causality(
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                    home=app_home,
                    plugin_source_roots=(stale_source_root,),
                    model_invocation_event_id=model_event.id,
                    capability_invocation_trace_event_id=trace_event.id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=model_event.id,
                limit=10,
            )

        self.assertEqual(relations, ())


class SelectedCausalityContract:
    def test_session_cleanup_failure_after_commit_is_reported_as_unconfirmed(self):
        from contextlib import contextmanager

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.seed()
        original = self.provider
        writes = []

        class FailedCleanup:
            @contextmanager
            def session(self, *, readonly=False):
                if not readonly:
                    writes.append(True)
                with original.session(readonly=readonly) as session:
                    yield session
                if not readonly:
                    raise ConversationStorageError("private close diagnostic")

        head = self.event_head()
        code, output, error = self.with_provider(FailedCleanup(), *self.record_arguments())
        self.assertEqual(code, 1, output + error)
        self.assertEqual(output, "")
        self.assertEqual(writes, [True])
        self.assertEqual(self.event_head(), head + 1)
        self.assertNotIn("private close diagnostic", error)
        self.assertIn("unconfirmed", error)
        self.assertEqual(
            self.command("causality", "capability-request", self.trace.id)["relation_count"], 1
        )

    def test_cli_records_exact_pair_and_inspects_both_directions_without_repeating(self):
        self.seed()
        first = self.command(*self.record_arguments())
        head = self.event_head()
        again = self.command(*self.record_arguments())
        self.assertEqual(first["state"], "created")
        self.assertEqual(again["state"], "found")
        self.assertEqual(first["relation_id"], again["relation_id"])
        for direction, anchor in (
            ("model-request", self.model.id),
            ("capability-request", self.trace.id),
        ):
            inspected = self.command("causality", direction, anchor)
            self.assertIsNone(inspected["database_error"])
            self.assertEqual(inspected["relation_count"], 1)
            self.assertEqual(inspected["relations"][0]["relation_id"], first["relation_id"])
        self.assertEqual(self.event_head(), head)

    def test_exact_pair_idempotence_is_not_limited_to_first_hundred_relations(self):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.app.services.agents.conversations.provenance.model_capability_causality import (
            causality_participants,
        )

        self.seed()
        with self.provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            registry = registry_for(session)
            for _ in range(100):
                trace = self.trace_event(session)
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type="core.model_invocation.requested_capability_invocation",
                    participants=causality_participants(self.model.id, trace.id),
                    actor_id=None,
                )
        first = self.command(*self.record_arguments())
        head = self.event_head()
        again = self.command(*self.record_arguments())
        self.assertEqual(again["state"], "found")
        self.assertEqual(again["relation_id"], first["relation_id"])
        self.assertEqual(self.event_head(), head)

    def test_concurrent_native_recording_commits_one_exact_pair(self):
        self.seed()
        barrier = threading.Barrier(2)
        results, failures = [], []
        head = self.event_head()

        def record():
            try:
                barrier.wait(timeout=5)
                results.append(
                    record_model_capability_request_causality(
                        home=self.home,
                        storage_provider=self.provider,
                        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                        model_invocation_event_id=self.model.id,
                        capability_invocation_trace_event_id=self.trace.id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                )
            except Exception as error:
                failures.append(type(error).__name__)

        threads = [threading.Thread(target=record, daemon=True) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(8)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(failures, [])
        self.assertEqual(sorted(result.state for result in results), ["created", "found"])
        self.assertEqual(len({result.relation_id for result in results}), 1)
        self.assertEqual(self.event_head(), head + 1)

    def assert_native_write_failure(self, failure):
        from contextlib import contextmanager

        from branespace.kernel.domain.substrate.branes import BraneValidationError
        from branespace.kernel.ports.substrate.relations import RelationReadError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        self.seed()
        head = self.event_head()

        def configure(session, index, readonly):
            if readonly:
                if failure == "readback":

                    def unavailable(relation_id):
                        raise RelationReadError("private failure diagnostic")

                    session.relations.get_relation = unavailable
                return
            original = session.transaction

            @contextmanager
            def transaction():
                try:
                    with original() as scope:
                        yield scope
                        if failure in {"rollback", "unknown_rollback"}:
                            raise BraneValidationError("private failure diagnostic")
                except BraneValidationError:
                    if failure == "unknown_rollback":
                        raise TransactionRollbackOutcomeUnknownError(
                            "private failure diagnostic"
                        ) from None
                    raise
                if failure == "lost_ack":
                    raise TransactionCommitOutcomeUnknownError("private failure diagnostic")

            session.transaction = transaction

        intercepted = native_fixture.SessionIntercept(self.provider, configure)
        code, output, error = self.with_provider(intercepted, *self.record_arguments())
        self.assertEqual(code, 1, output + error)
        self.assertEqual(output, "")
        self.assertNotIn("private failure diagnostic", error)
        if failure != "rollback":
            self.assertIn("unconfirmed", error)
        self.assertEqual(intercepted.sessions.count(False), 1)
        committed = failure in {"lost_ack", "readback"}
        self.assertEqual(self.event_head(), head + int(committed))
        inspected = self.command("causality", "capability-request", self.trace.id)
        self.assertEqual(inspected["relation_count"], int(committed))

    def test_confirmed_rollback_leaves_no_relation_or_event(self):
        self.assert_native_write_failure("rollback")

    def test_unknown_rollback_does_not_authorize_retry(self):
        self.assert_native_write_failure("unknown_rollback")

    def test_lost_commit_acknowledgement_keeps_one_relation_without_retry(self):
        self.assert_native_write_failure("lost_ack")

    def test_failed_readback_withholds_success_without_repeating_mutation(self):
        self.assert_native_write_failure("readback")

    def test_existing_relation_must_match_its_canonical_fact(self):
        from dataclasses import replace

        self.seed()
        self.command(*self.record_arguments())
        head = self.event_head()

        def configure(session, index, readonly):
            original = session.relations.find_relation_by_type_and_participants

            def find(**values):
                return replace(original(**values), source_event_id=self.trace.id)

            session.relations.find_relation_by_type_and_participants = find

        code, output, error = self.with_provider(
            native_fixture.SessionIntercept(self.provider, configure), *self.record_arguments()
        )
        self.assertEqual(code, 1, output + error)
        self.assertEqual(output, "")
        self.assertEqual(self.event_head(), head)


class SQLiteSelectedCausalityTests(
    SelectedCausalityContract, native_fixture.SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedCausalityTests(
    SelectedCausalityContract, native_fixture.PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
