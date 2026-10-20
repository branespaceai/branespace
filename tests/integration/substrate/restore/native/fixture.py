"""Native history fixtures and shared coherent-session contract scenarios."""

import hashlib
import os
import secrets
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class HistorySessionContract:
    """The same session, cursor and reporting behavior on independently native stores."""

    def test_transaction_clock_returns_canonical_utc_seconds(self):
        with self.provider().session() as session, session.transaction() as scope:
            stamp = session.transaction_utc_timestamp(scope)
            parsed = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
            self.assertEqual(parsed.strftime("%Y-%m-%dT%H:%M:%SZ"), stamp)

    def test_causality_recording_retains_explicitly_admitted_enrolled_history(self):
        import tempfile

        from branespace.app.services.agents.conversations import (
            inspect_model_invocation_capability_request_links,
            record_model_capability_request_causality,
        )
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.conversations.events import (
            capability_trace_payload,
            model_terminal_payload,
        )
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.provider().session() as session, session.transaction() as scope:
            session.require_participants(scope)
            model = session.events.append(
                event_type="kernel.model.invocation.completed",
                actor_id=None,
                source="kernel.model.invocation",
                payload=model_terminal_payload(terminal_state="completed"),
            )
            trace = session.events.append(
                event_type="kernel.capability.invocation.traced",
                actor_id=None,
                source="kernel.capabilities.invocation",
                payload=capability_trace_payload(),
            )
        admitted = self.provider(self.enroll())
        values = dict(
            home=home,
            storage_provider=admitted,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            model_invocation_event_id=model.id,
            capability_invocation_trace_event_id=trace.id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        first = record_model_capability_request_causality(**values)
        again = record_model_capability_request_causality(**values)
        self.assertEqual((first.state, again.state), ("created", "found"))
        self.assertEqual(first.relation_id, again.relation_id)
        inspected = inspect_model_invocation_capability_request_links(
            home=home,
            storage_provider=admitted,
            model_invocation_event_id=model.id,
        )
        self.assertIsNone(inspected.database_error)
        self.assertEqual(inspected.relation_count, 1)
        self.assertEqual(inspected.relations[0].relation_id, first.relation_id)

    def test_capability_result_recording_retains_explicitly_admitted_enrolled_history(self):
        import tempfile

        from branespace.app.services.agents.conversations import (
            append_capability_result_message,
            create_text_message,
            inspect_capability_invocation_message_links,
            inspect_message_capability_result_provenance,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.conversations.events import capability_trace_payload
        from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            trace = session.events.append(
                event_type="kernel.capability.invocation.traced",
                actor_id=None,
                source="kernel.capabilities.invocation",
                payload=capability_trace_payload(),
            )
        seed = create_text_message(
            home=home,
            storage_provider=provider,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            text="private seed",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        history = self.enroll()
        admitted = self.provider(history)
        result = append_capability_result_message(
            home=home,
            storage_provider=admitted,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            conversation_id=seed.conversation_id,
            trace_event_id=trace.id,
            text_blocks=("private enrolled result",),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for inspected in (
            inspect_capability_invocation_message_links(
                home=home, storage_provider=admitted, trace_event_id=trace.id
            ),
            inspect_message_capability_result_provenance(
                home=home, storage_provider=admitted, message_id=result.message_id
            ),
        ):
            self.assertIsNone(inspected.database_error)
            self.assertEqual(inspected.relation_count, 1)
            self.assertEqual(inspected.relations[0].message_id, result.message_id)

    def _statistics_observation(self):
        from branespace.kernel.domain.substrate.native_stats import (
            INPUT_TOKENS,
            NativeStatsObservation,
        )

        return NativeStatsObservation(
            str(uuid4()),
            "test.agent",
            "model.infer",
            "test.model",
            "test.provider",
            {INPUT_TOKENS: 7},
        )

    def _statistics_summary(self, repository):
        from branespace.kernel.services.substrate.events.token_usage import token_usage_summary

        return token_usage_summary(repository, days=30, today=datetime.now(UTC).date())

    def _history_head(self, history):
        with self.provider(history).session(readonly=True) as session, session.read_snapshot():
            return session.events.head_sequence()

    def _assert_statistics_unavailable(self, repository, current):
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        head = self._history_head(current)
        for operation in (
            lambda: repository.record(self._statistics_observation()),
            lambda: self._statistics_summary(repository),
            lambda: repository.read_agent_runs((AgentRunStatsScope("invocation", "job", "run"),)),
            repository.rebuild,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        self.assertEqual(self._history_head(current), head)

    def test_statistics_round_trip_retains_current_history_after_transition(self):
        history = self.publish_next(self.enroll())
        repository = self.statistics_repository(history)
        observation = self._statistics_observation()
        repository.record(observation)
        repository.record(observation)
        expected = self._statistics_summary(repository)
        self.assertEqual(expected.input_tokens, 7)
        self.assertEqual(expected.reported_calls, 1)
        reopened = self.statistics_repository(history)
        reopened.rebuild()
        self.assertEqual(self._statistics_summary(reopened), expected)

    def test_statistics_captured_before_enrollment_reject_late_optional_reporting(self):
        from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats

        repository = self.statistics_repository()
        observation = self._statistics_observation()
        recorder = InvocationNativeStats(
            repository,
            **{
                key: value
                for key, value in observation.payload.items()
                if key not in {"metrics", "schema_version"}
            },
        )
        recorder.record(observation.metrics)
        current = self.enroll()
        head = self._history_head(current)
        recorder.finish()
        recorder.finish()
        self.assertEqual(self._history_head(current), head)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 0
        )

    def test_statistics_pinned_before_transition_cannot_read_or_change_new_history(self):
        history = self.enroll()
        repository = self.statistics_repository(history)
        repository.record(self._statistics_observation())
        current = self.publish_next(history)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 1
        )

    def test_statistics_reject_foreign_history_without_disclosure_or_mutation(self):
        current = self.publish_next(self.enroll())
        for foreign in (
            replace(current, history_id=str(uuid4())),
            replace(current, identity=replace(current.identity, store_id=str(uuid4()))),
            replace(current, transition_digest="0" * 64),
        ):
            self._assert_statistics_unavailable(self.statistics_repository(foreign), current)

    def test_configuration_round_trip_retains_current_history_after_transition(self):
        history = self.publish_next(self.enroll())
        coordinate = dict(scope_type="test", scope_id="history-proof", key="message")
        provider = self.configuration_provider(history)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type="test.configuration.changed",
                source="test",
                actor_id="test",
                payload={"history_id": history.history_id},
            )
            session.settings_registry.set_value(**coordinate, value=history.history_id)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.settings_registry.get(**coordinate).value, history.history_id)
            self.assertEqual(
                session.preparation_changes.read().cursor.history_id, history.history_id
            )
        with closing(provider.preparation_reader()) as reader:
            self.assertEqual(reader.read().cursor.history_id, history.history_id)

    def test_already_open_selected_sessions_reject_enrollment_before_new_work(self):
        with ExitStack() as stack:
            sessions = [
                stack.enter_context(provider.session())
                for provider in (self.provider(), self.configuration_provider())
            ]
            self.enroll()
            for session in sessions:
                with self.subTest(session=type(session).__name__):
                    with self.assertRaises(CoreStorageUnavailable), session.transaction():
                        self.fail("an unpinned session admitted work after enrollment")
                    with self.assertRaises(CoreStorageUnavailable), session.read_snapshot():
                        self.fail("an unpinned session read enrolled history")

    def test_already_open_pinned_sessions_reject_later_history_before_reads_and_writes(self):
        history = self.enroll()
        with ExitStack() as stack:
            sessions = [
                stack.enter_context(provider.session())
                for provider in (self.provider(history), self.configuration_provider(history))
            ]
            current = self.publish_next(history)
            for session in sessions:
                with self.subTest(session=type(session).__name__):
                    with self.assertRaises(CoreStorageUnavailable), session.transaction():
                        self.fail("a stale session admitted a mutation")
                    with self.assertRaises(CoreStorageUnavailable), session.read_snapshot():
                        self.fail("a stale session disclosed a new history")
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.history.current(), current)

    def test_retained_preparation_readers_reject_stale_history_and_new_pins_reset_cursors(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        history = self.enroll()
        with ExitStack() as stack:
            readers = [
                stack.enter_context(closing(provider.preparation_reader()))
                for provider in (self.provider(history), self.configuration_provider(history))
            ]
            cursors = [reader.read().cursor for reader in readers]
            current = self.publish_next(history)
            for reader, cursor in zip(readers, cursors, strict=True):
                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    reader.read(cursor=cursor)
            for provider in (self.provider(current), self.configuration_provider(current)):
                with closing(provider.preparation_reader()) as reader:
                    observation = reader.read(cursor=cursors[0])
                    self.assertTrue(observation.invalidate_all)
                    self.assertEqual(observation.cursor.history_id, current.history_id)
                with (
                    provider.session() as session,
                    session.transaction() as scope,
                    self.assertRaises(ProfilePreparationChangesUnavailable),
                ):
                    session.preparation_changes.require_runtime_current(cursors[0], scope=scope)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLRestoreFixture(unittest.TestCase):
    def setUp(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.operator = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "history_test_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.identity = CoreStoreIdentity(
            str(uuid4()), str(uuid4()), str(uuid4()), digest("test binding")
        )
        initialize_postgresql_core(self.operator, self.identity)
        self.role = "history_runtime_" + uuid4().hex
        password = secrets.token_urlsafe(32)
        self.runtime = replace(self.operator, user=self.role, password=lambda: password)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.role), sql.Literal(password)
                )
            )
        self.addCleanup(self._cleanup)
        self.namespace = PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
        )
        self.prepare_namespace()
        self.enrollment = CoreAnchorEnrollment(
            self.identity, str(uuid4()), digest("anchor descriptor")
        )

    def prepare_namespace(self):
        self.namespace.provision()
        self.namespace.provision_runtime_access()

    def _cleanup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.operator.namespace))
            )
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(self.role)))

    def provider(self, history=None, *, operator=False):
        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationProofProvider,
        )

        return PostgreSQLConversationProofProvider(
            self.operator if operator else self.runtime,
            self.identity.store_id,
            expected_history=history,
        )

    def enroll(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        with open_connection(self.operator) as connection:
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction() as scope:
                return PostgreSQLHistoryStore(connection, transactions).enroll_anchor(
                    self.enrollment, scope=scope
                )

    def bound_namespace(self, history):
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        return PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
            expected_history=history,
        )

    def transition(self, history, departed):
        with self.provider(history, operator=True).session() as session, session.read_snapshot():
            head = session._connection.execute(
                "SELECT id, sequence FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
        return CoreHistoryTransition(
            self.identity,
            str(uuid4()),
            digest("intent"),
            departed.history_id,
            departed.generation,
            history.history_id,
            head["id"],
            head["sequence"],
            str(uuid4()),
            2_000_000_001,
            digest("archive"),
            digest("fingerprint"),
            digest("tail"),
            digest("review"),
            permanent_exclusions_digest(()),
            history.anchor_id,
            history.anchor_digest,
        )
