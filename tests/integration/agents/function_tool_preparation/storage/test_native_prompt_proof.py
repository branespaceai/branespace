"""Each native adapter refuses drift after a prompt's earlier checked history."""

import multiprocessing
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from tests.integration.agents.function_tool_preparation.observations.history_confirmation import (
    confirm_during_history_read,
)
from tests.integration.agents.function_tool_preparation.observations.oracle_writer_history import (
    OracleWriterHistoryChecks,
)
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tool_preparation.storage import (
    test_prompt_proof as history_fixture,
)
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.database import process_destination


def _write_projection(session, dialect, message, replacement):
    table = (
        "[__core__].relation_participants" if dialect == "sqlserver" else "relation_participants"
    )
    marker = (lambda name: ":" + name) if dialect == "oracle" else lambda name: "%(" + name + ")s"
    sql = (
        f"UPDATE {table} SET target_id={marker('new')} "
        f"WHERE target_id={marker('old')} AND role='message'"
    )
    values = {"new": replacement, "old": message}
    if dialect == "postgresql":
        session._connection.execute(sql, values).close()
    else:
        import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
            session._connection,
            sql,
            values,
        )


def _foreign_write(
    dialect, kind, destination, store_id, revision, history, message, replacement, result
):
    """Fresh process and owner; fixture credentials stay in inherited references."""
    provider = resources = None
    try:
        options = {}
        if dialect == "sqlserver":
            from branespace.data_layer.sqlserver.transactions.ownership import (
                SQLServerRuntimeConnections,
            )

            resources = SQLServerRuntimeConnections(destination)
            options["connections"] = resources
        provider = kind(
            destination, store_id, expected_revision=revision, expected_history=history, **options
        )
        with provider.session() as session, session.transaction():
            _write_projection(session, dialect, message, replacement)
        result.put(None)
    except BaseException as error:
        result.put(type(error).__name__)
    finally:
        if resources is not None:
            resources.close()
        if provider is not None and hasattr(provider, "close"):
            provider.close()


class PromptProofContract(fixture.ProfileFixture):
    authority = history_fixture.SQLitePromptProofTests.authority
    command = history_fixture.SQLitePromptProofTests.command
    arrange_input = history_fixture.SQLitePromptProofTests.arrange_input
    prepare_context = history_fixture.SQLitePromptProofTests.prepare_context
    history_read = history_fixture.SQLitePromptProofTests.history_read

    def warm(self):
        self.arrange_input(prior_blocks=("Previously verified native content.",))
        self.consent = self.prepare_context()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        source = self.consent.conversation_source
        self.consent = replace(
            self.consent,
            conversation_source=replace(
                source,
                context_owner=replace(source.context_owner, prompt_observations=self.observed),
            ),
        )
        self.reads = self.enterContext(
            patch.object(
                context, "materialize_turn_history", wraps=context.materialize_turn_history
            )
        )
        self.history_read()
        self.history_read()
        # An adapter without protected proof must take the ordinary full path.
        self.assertEqual(self.reads.call_count, 1 if self.observed._prompt_answers else 2)
        capture_function_tool_initial_authority(self.consent)

    def corrupt(self, *, external, close_observation=False):
        self.warm()
        if close_observation:
            self.observed.close()
        message = self.consent.conversation_source.messages[0].message_id
        provider = self.observed.provider
        if external:
            process = multiprocessing.get_context("spawn")
            results = process.Queue()
            with process_destination(provider.destination) as destination:
                child = process.Process(
                    target=_foreign_write,
                    args=(
                        self.engine,
                        type(provider),
                        destination,
                        provider.expected_store_id,
                        provider.expected_revision,
                        self.observed.history,
                        message,
                        self.turn.submitted_message_id,
                        results,
                    ),
                )
                child.start()
            child.join(45)
            if child.is_alive():
                child.terminate()
                child.join(10)
                self.fail("Independent fixture mutation timed out")
            self.assertEqual(child.exitcode, 0)
            self.assertIsNone(results.get(timeout=5))
            results.close()
        else:
            with provider.session() as session, session.transaction():
                _write_projection(session, self.engine, message, self.turn.submitted_message_id)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_closed_optional_history_owner_uses_fresh_reads_at_next_exit(self):
        self.warm()
        self.observed.close()
        before = self.reads.call_count
        capture_function_tool_initial_authority(self.consent)
        self.assertGreater(self.reads.call_count, before)
        self.assertFalse(self.observed._prompt_answers)
        self.assertFalse(self.source.requests())

    def test_closed_optional_owner_still_refuses_local_graph_drift(self):
        self.corrupt(external=False, close_observation=True)

    def test_closed_optional_owner_still_refuses_other_process_graph_drift(self):
        self.corrupt(external=True, close_observation=True)

    def test_local_graph_mutation_refuses_next_exit(self):
        self.corrupt(external=False)

    def test_live_history_owner_can_bind_a_run(self):
        history_fixture.consume_with_prompt_history(self, self.warm)

    def test_other_process_graph_mutation_refuses_next_exit(self):
        self.corrupt(external=True)

    def test_rollback_and_human_wait_cannot_lend_an_earlier_observation(self):
        self.warm()
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.observed.provider.session() as session,
            session.transaction(),
        ):
            raise RuntimeError("fixture rollback")
        # No owner/proof means no retained answer in the first place.
        self.assertFalse(self.observed._prompt_answers)
        self.history_read()
        self.observed.discard_prompt_facts()
        before = self.reads.call_count
        self.history_read()
        self.assertEqual(self.reads.call_count, before + 1)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPromptProofTests(PromptProofContract, unittest.TestCase):
    engine = "postgresql"
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class _NativePromptFixture(PromptProofContract, _NativeFactsFixture):
    setUp = _NativeFactsFixture.setup_selected_fixture


class MySQLPromptProofTests(_NativePromptFixture, MySQLRestoreFixture):
    engine = "mysql"
    fixture_type = MySQLRestoreFixture


class OraclePromptProofTests(_NativePromptFixture, OracleRestoreFixture):
    engine = "oracle"
    fixture_type = OracleRestoreFixture

    def test_background_commit_during_quarantine_read_allows_initial_consumption(self):
        history_fixture.consume_during_background_commit(self, self.warm)

    def test_background_commit_during_history_confirmation_preserves_launch(self):
        confirm_during_history_read(self, self.warm)


class OracleWriterHistoryObservationTests(OracleWriterHistoryChecks, OracleRestoreFixture):
    def selected(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        return select_initialized_native_provider(
            self, self.provider(), engine="oracle", identity=self.identity
        )


class SQLServerPromptProofTests(_NativePromptFixture, SQLServerRestoreFixture):
    engine = "sqlserver"
    fixture_type = SQLServerRestoreFixture


class PromptDomainContract:
    """Actual domain reads on every adapter, with reuse only where admitted."""

    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from tests.integration.models.context.test_preparation import ContextPromptDomainTests
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        self.home = Path(self.enterContext(TemporaryDirectory())) / "unselected-home"
        if self.engine == "sqlite":
            ContextPromptDomainTests.prepare_provider(self)
        else:
            self.fixture_type.setUp(self)
            provider = self.fixture_type.provider(self)
            self.provider = select_initialized_native_provider(
                self,
                provider,
                engine=self.engine,
                identity=self.identity,
            )
        self.connection_id = "conn_" + "a" * 32
        with self.provider.session() as session, session.transaction():
            session.connections.create(
                connection_id=self.connection_id,
                display_name="1",
                connection_type_id="fixture.prompt",
                declaring_plugin_id="fixture.prompt",
                connection_type_digest="sha256:" + "a" * 64,
                settings={},
                secret_refs={},
            )
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (_, history),
        ):
            self.observed = self.enterContext(
                PreparationObservations(
                    provider=self.provider,
                    history=history,
                    require_local=lambda: None,
                )
            )
        self.sql_reads = dict.fromkeys(("catalog", "authorization"), 0)

    @contextmanager
    def admitted_reader(self):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            yield session

    def read(self, session=None):
        if session is None:
            with self.admitted_reader() as session:
                return self.read(session)
        result = {}
        for dependency in self.sql_reads:

            def acquire(dependency=dependency):
                self.sql_reads[dependency] += 1
                return int(session.connections.get(self.connection_id).display_name)

            result[dependency] = self.observed.read_in_session(
                session,
                dependency,
                acquire,
                dependency=dependency,
            )
        return result

    def assert_preserved(self, before):
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        if self.engine in {"sqlite", "oracle"}:
            self.assertEqual(self.sql_reads, before)
        else:
            self.assertTrue(all(self.sql_reads[kind] >= before[kind] for kind in before))

    def mutation(self, value):
        table = "[__core__].connections" if self.engine == "sqlserver" else "connections"
        marker = (
            (lambda name: ":" + name)
            if self.engine in {"sqlite", "oracle"}
            else lambda name: "%(" + name + ")s"
        )
        return (
            f"UPDATE {table} SET display_name={marker('value')} WHERE connection_id={marker('identity')}",
            {"value": str(value), "identity": self.connection_id},
        )

    def raw_change(self, session, value):
        statement, parameters = self.mutation(value)
        if self.engine in {"sqlite", "postgresql"}:
            session._connection.execute(statement, parameters).close()
        else:
            import_module(f"branespace.data_layer.{self.engine}.database.statements").execute(
                session._connection,
                statement,
                parameters,
            )

    @staticmethod
    def create_prompt_job(session, scope):
        session.runtime_commands.create_job_in_current_transaction(
            scope=scope,
            job_type="fixture.prompt.proof",
            payload={},
            actor_id=None,
        )

    def test_known_job_writer_preserves_admitted_domains_and_reads_actual_values(self):
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        before = self.sql_reads.copy()
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.create_prompt_job(session, scope)
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        self.assert_preserved(before)


class SQLitePortablePromptDomainTests(PromptDomainContract, unittest.TestCase):
    engine = "sqlite"


class PostgreSQLPromptDomainTests(PromptDomainContract, PostgreSQLRestoreFixture):
    engine, fixture_type = "postgresql", PostgreSQLRestoreFixture


class MySQLPromptDomainTests(PromptDomainContract, MySQLRestoreFixture):
    engine, fixture_type = "mysql", MySQLRestoreFixture


class OraclePromptDomainTests(PromptDomainContract, OracleRestoreFixture):
    engine, fixture_type = "oracle", OracleRestoreFixture

    def test_exact_sealed_interval_finish_needs_no_additional_native_probe(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            finish_prompt_write_interval,
        )
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from tests.support.agents.performance.timer import StageTimer

        self.read()
        timer = StageTimer()
        timer.watch(finish_prompt_write_interval, kind="stage", label="sealed_interval_finish")
        timer.watch(OracleUnitOfWork._native_witness, kind="count", label="native_witness")
        with (
            timer,
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.sealed-exit",
                payload={},
                actor_id=None,
            )
        calls = timer.snapshot()["calls"]
        self.assertEqual(
            sum(row["calls"] for row in calls if row["boundary"] == "sealed_interval_finish"), 1
        )
        self.assertEqual(
            sum(
                row["calls"]
                for row in calls
                if row["stage"] == "sealed_interval_finish" and row["boundary"] == "native_witness"
            ),
            0,
        )
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_substituted_finish_cannot_write_or_commit_after_the_seal(self):
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval
        from branespace.kernel.ports.substrate.transactions import TransactionError

        original = _PromptWriteInterval.finish
        for mutation in ("write", "savepoint_rollback", "commit"):
            with self.subTest(mutation=mutation):
                self.read()
                called = []

                def supplied(interval, *, mutation=mutation, called=called):
                    result = original(interval)
                    called.append(True)
                    if mutation == "commit":
                        interval.session._connection.commit()
                    elif mutation == "savepoint_rollback":
                        with (
                            self.assertRaisesRegex(RuntimeError, "fixture savepoint"),
                            interval.transactions.savepoint(),
                        ):
                            self.raw_change(interval.session, 0)
                            raise RuntimeError("fixture savepoint")
                    else:
                        self.raw_change(interval.session, 0)
                    return result

                with (
                    patch.object(_PromptWriteInterval, "finish", supplied),
                    self.assertRaises(TransactionError),
                    self.provider.phase_session() as owner,
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    session.runtime_commands.create_job_in_current_transaction(
                        scope=scope,
                        job_type="fixture.prompt.sealed-exit",
                        payload={},
                        actor_id=None,
                    )
                self.assertEqual(called, [True])
                self.assertFalse(self.observed._prompt_answers)
                self.assertEqual(
                    scope.outcome, "unknown" if mutation == "commit" else "rolled_back"
                )
                self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})


class SQLServerPromptDomainTests(PromptDomainContract, SQLServerRestoreFixture):
    engine, fixture_type = "sqlserver", SQLServerRestoreFixture
