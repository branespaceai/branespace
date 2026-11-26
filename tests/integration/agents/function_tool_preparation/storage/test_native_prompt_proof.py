"""Each native adapter refuses drift after a prompt's earlier checked history."""

import multiprocessing
import os
import unittest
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


class OracleWriterHistoryObservationTests(OracleRestoreFixture):
    def selected(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        return select_initialized_native_provider(
            self, self.provider(), engine="oracle", identity=self.identity
        )

    def test_locked_entry_reads_each_check_the_native_writer_once_and_refuse_rollback_drift(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.support.agents.performance.timer import StageTimer

        provider = self.selected()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            expected = session.observe_prompt_reads(dependency="history")
        self.assertIsNotNone(expected)
        self.addCleanup(provider.local_changes.track_prompt_history())
        reached_rollback = False
        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            timer = StageTimer()
            timer.watch(OracleUnitOfWork._native_witness, kind="count", label="writer_check")
            with timer:
                for _ in range(3):
                    self.assertEqual(session.observe_prompt_reads(dependency="history"), expected)
            self.assertEqual(
                sum(
                    item["calls"]
                    for item in timer.snapshot()["calls"]
                    if item["boundary"] == "writer_check"
                ),
                3,
            )
            checkpoint = session.transactions.phase_checkpoint(scope)
            execute(session._connection, "SAVEPOINT prompt_read_guard")
            execute(
                session._connection,
                "UPDATE relation_participants SET target_id=target_id WHERE ROWNUM=1",
            )
            execute(session._connection, "ROLLBACK TO prompt_read_guard")
            reached_rollback = True
            proof = session.observe_prompt_reads(dependency="history")
            self.assertIsNone(proof)
            session.transactions.require_phase_unchanged(scope, checkpoint)
        self.assertTrue(reached_rollback)

    def test_selected_current_reader_withholds_facts_after_substituted_acquisition_writes(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.runtime import history
        from branespace.data_layer.oracle.transactions.fixed_reads import fixed_current_reader
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider = self.selected()
        with provider.phase_session() as owner:
            self.assertTrue(fixed_current_reader(owner._session, owner._acquire_current))
            original = history._read_current_admission
            calls = []

            def supplied(connection, **options):
                facts = original(connection, **options)
                execute(connection, "UPDATE relation_participants SET target_id=target_id")
                calls.append(True)
                return facts

            with patch.object(history, "_read_current_admission", supplied):
                self.assertFalse(fixed_current_reader(owner._session, owner._acquire_current))
                with self.assertRaises(TransactionScopeError), owner.admitted_transaction():
                    self.fail("An acquisition that wrote disclosed its facts")
            self.assertEqual(calls, [True])

    def test_only_unchanged_locked_writer_shares_its_canonical_confirmation(self):
        from branespace.data_layer.oracle.runtime.history import read_current_admission
        from tests.support.agents.performance.timer import StageTimer

        provider = self.selected()
        self.addCleanup(provider.local_changes.track_prompt_history())
        for write, expected in ((False, 1), (True, 2)):
            timer = StageTimer()
            timer.watch(read_current_admission, kind="count", label="canonical")
            with (
                self.subTest(write=write),
                provider.phase_session() as owner,
                timer,
                owner.admitted_transaction() as (session, scope, _),
            ):
                self.assertIsNotNone(session.transactions._prompt_write_interval)
                if write:
                    session.runtime_commands.create_job_in_current_transaction(
                        scope=scope, job_type="fixture.prompt", payload={}, actor_id=None
                    )
            self.assertEqual(
                sum(
                    item["calls"]
                    for item in timer.snapshot()["calls"]
                    if item["boundary"] == "canonical"
                ),
                expected,
            )

    def test_first_history_observation_inside_callback_keeps_original_phase(self):
        provider = self.selected()
        self.assertFalse(provider.local_changes.prompt_reads_active)
        with provider.phase_session() as owner, owner.admitted_transaction() as (session, scope, _):
            checkpoint = session.transactions.phase_checkpoint(scope)
            first = session.observe_prompt_reads(dependency="history")
            self.assertIsNotNone(first)
            session.transactions.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
            self.assertIsNone(session.transactions._prompt_write_interval)

    def test_retained_history_still_acquires_clock_before_phase_and_survives_owned_write(self):
        provider = self.selected()
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            first = session.observe_prompt_reads(dependency="history")
        remove = provider.local_changes.track_prompt_history()
        self.addCleanup(remove)
        with provider.phase_session() as owner, owner.admitted_transaction() as (session, scope, _):
            self.assertIsNotNone(session.transactions._prompt_write_interval)
            checkpoint = session.transactions.phase_checkpoint(scope)
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
            session.transactions.require_phase_unchanged(scope, checkpoint)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            self.assertEqual(session.observe_prompt_reads(dependency="history"), first)

    def test_late_history_observation_cannot_hide_callback_dml_or_savepoint_rollback(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider = self.selected()
        for rollback in (False, True):
            reached_mutation = False
            with (
                self.subTest(rollback=rollback),
                self.assertRaises(TransactionScopeError),
                provider.phase_session() as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                checkpoint = session.transactions.phase_checkpoint(scope)
                session.observe_prompt_reads(dependency="history")
                session.transactions.require_phase_unchanged(scope, checkpoint)
                if rollback:
                    execute(session._connection, "SAVEPOINT callback_write")
                execute(session._connection, "UPDATE relation_participants SET target_id=target_id")
                reached_mutation = True
                if rollback:
                    execute(session._connection, "ROLLBACK TO callback_write")
                session.transactions.require_phase_unchanged(scope, checkpoint)
            self.assertTrue(reached_mutation)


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

    def read(self, session=None):
        if session is None:
            with (
                self.provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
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

    def test_bounded_history_counts_preserve_independent_windows_and_dispatch(self):
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.ports.substrate.relations import RelationMatch, RelationTargetWindow

        with self.provider.session() as session, session.transaction() as scope:

            def brane(kind):
                return session.brane_commands.create_brane_in_current_transaction(
                    scope=scope, brane_type=kind, actor_id=None
                ).id

            parent, child = brane("fixture.parent"), brane("fixture.child")
            members = (
                RelationParticipant("conversation", RelationTargetType.BRANE, parent, 1),
                RelationParticipant("turn", RelationTargetType.BRANE, child, 2),
            )
            session.brane_commands.create_relation_in_current_transaction(
                scope=scope, relation_type="fixture.has_turn", participants=members, actor_id=None
            )
        kind = "fixture.has_turn"
        required = ((parent, "fixture.parent"), (child, "fixture.child"))
        selectors = (
            RelationMatch(kind, members),
            RelationTargetWindow("brane", child, (kind,), 2),
            RelationTargetWindow("brane", child, ("fixture.no_output",), 1),
        )
        expected = ((1, "match", None), (1, "window", members), (0, "window", None))

        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            source = session.branes.get_brane(child).source_event_id
            self.assertIsNotNone(session.events.get_events((source,))[0])
            with patch.object(session.events, "get_event", return_value=None) as supplied:
                self.assertEqual(session.events.get_events((source, source)), (None, None))
            self.assertEqual(supplied.call_count, 2)
            ordinary = session.relations.read_matches(selectors)
            self.assertEqual(tuple(map(len, ordinary)), (1, 1, 0))
            self.assertEqual(session.history_graph_counts(required, selectors, expected), (2, 3))
            wrong = ((parent, "fixture.child"), required[1])
            self.assertEqual(session.history_graph_counts(wrong, selectors, expected), (1, 3))
            with patch.object(
                session.relations, "read_matches", wraps=session.relations.read_matches
            ):
                self.assertIsNone(session.history_graph_counts(required, selectors, expected))

        with self.provider.session() as session, session.transaction() as scope:
            session.brane_commands.create_relation_in_current_transaction(
                scope=scope, relation_type=kind, participants=members, actor_id=None
            )
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(tuple(map(len, session.relations.read_matches(selectors))), (1, 2, 0))
            self.assertEqual(session.history_graph_counts(required, selectors, expected), (2, 1))

    def test_prompt_domain_set_acquires_one_clock_and_matches_individual_proofs(self):
        from branespace.data_layer.transactions import fact_readers, observations
        from tests.support.agents.performance.timer import StageTimer

        self.read()
        dependencies = ("history", "catalog", "authorization")
        for writer in (False, True):
            with (
                self.subTest(writer=writer),
                self.provider.phase_session(readonly=not writer) as owner,
            ):
                boundary = owner.admitted_transaction() if writer else owner.admitted_read()
                with boundary as captured:
                    session = captured[0]
                    expected = {
                        key: session.observe_prompt_reads(dependency=key) for key in dependencies
                    }
                    timer = StageTimer()
                    timer.watch(
                        observations._acquire_prompt_observations, kind="count", label="proof_set"
                    )
                    timer.watch(
                        fact_readers.read_committed_revision, kind="count", label="read_clock"
                    )
                    timer.watch(
                        observations.read_serialized_clock, kind="count", label="writer_clock"
                    )
                    if self.engine == "oracle" and writer:
                        from branespace.data_layer.oracle.transactions.prompt_clock import (
                            entry_prompt_versions,
                        )

                        timer.watch(entry_prompt_versions, kind="count", label="admission_clock")
                    with timer:
                        acquired = session._observe_prompt_read_set(dependencies)
                    self.assertEqual({key: acquired.get(key) for key in dependencies}, expected)
                    calls = {row["boundary"]: row["calls"] for row in timer.snapshot()["calls"]}
                    self.assertEqual(calls.get("proof_set"), 1)
                    clock = "writer_clock" if writer else "read_clock"
                    if self.engine == "oracle" and writer:
                        clock = "admission_clock"
                        self.assertNotIn("writer_clock", calls)
                    self.assertEqual(calls.get(clock), 1)

    def test_prompt_domain_set_preserves_supplied_observer_dispatch(self):
        from branespace.data_layer.transactions import observations

        dependencies = ("history", "catalog", "authorization")
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            marker = object()
            with patch.object(session, "observe_prompt_reads", return_value=marker) as supplied:
                self.assertEqual(
                    session._observe_prompt_read_set(dependencies),
                    dict.fromkeys(dependencies, marker),
                )
                self.assertEqual(supplied.call_count, len(dependencies))
            with patch.object(
                observations, "observe_prompt_reads", return_value=marker
            ) as supplied:
                self.assertEqual(
                    session._observe_prompt_read_set(dependencies),
                    dict.fromkeys(dependencies, marker),
                )
                self.assertEqual(supplied.call_count, len(dependencies))

    def test_prompt_domain_set_refuses_mixed_local_writer_generation(self):
        self.read()
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            reference = session.observe_prompt_reads(dependency="catalog")
            if reference is None:
                self.assertEqual(session._observe_prompt_read_set(("catalog", "authorization")), {})
                return
            changes, tokens = reference.local_owner, []
            original = changes.prompt_dependency_version

            def changed(*args, **kwargs):
                result = original(*args, **kwargs)
                if not tokens:
                    tokens.append(changes.begin())
                return result

            try:
                with patch.object(changes, "prompt_dependency_version", side_effect=changed):
                    self.assertEqual(
                        session._observe_prompt_read_set(("catalog", "authorization")), {}
                    )
            finally:
                for token in tokens:
                    changes.settle(token, outcome="rolled_back")

    def test_known_job_writer_preserves_admitted_domains_and_reads_actual_values(self):
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        before = self.sql_reads.copy()
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        self.assert_preserved(before)

    def test_local_raw_write_cannot_be_explained_by_later_known_job(self):
        self.read()
        before = self.sql_reads.copy()
        with self.provider.session() as session, session.transaction() as scope:
            self.raw_change(session, 0)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertTrue(all(self.sql_reads[kind] > before[kind] for kind in before))

    def test_independent_process_write_invalidates_both_domains(self):
        from tests.support.substrate.database import mutate_native_from_process

        self.read()
        before = self.sql_reads.copy()
        statement, parameters = self.mutation(0)
        if self.engine == "sqlite":
            import json
            import subprocess
            import sys

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; db=sqlite3.connect(sys.argv[1]); "
                    "db.execute(sys.argv[2],json.loads(sys.argv[3])); db.commit(); db.close()",
                    str(self.provider.path),
                    statement,
                    json.dumps(parameters),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            mutate_native_from_process(
                self, self.provider, dialect=self.engine, statement=statement, parameters=parameters
            )
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertTrue(all(self.sql_reads[kind] > before[kind] for kind in before))

    def test_rollback_without_dml_discards_both_domains(self):
        self.read()
        before = self.sql_reads.copy()
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.provider.session() as session,
            session.transaction(),
        ):
            raise RuntimeError("fixture rollback")
        self.assertFalse(self.observed._prompt_answers)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        self.assertTrue(all(self.sql_reads[kind] > before[kind] for kind in before))

    def test_event_decode_loan_keeps_fresh_native_reads_and_prompt_lifetime(self):
        import sys

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.data_layer.transactions import event_commands

        with self.provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="fixture.prompt.event-decode",
                actor_id=None,
                source="test.native-prompt",
                payload={"nested": ["original"]},
            )
        storage = RunStorage(self.provider, self.observed.history)
        self.addCleanup(storage.close)
        self.enterContext(storage.observe_prompt(self.observed))
        previous, decodes = sys.getprofile(), []
        code = event_commands._decode_stored_event.__code__

        def observe(frame, kind, argument):
            if kind == "call" and frame.f_code is code and frame.f_locals["columns"][1] == event.id:
                decodes.append(True)
            if previous is not None:
                previous(frame, kind, argument)

        def read():
            with storage.read("fixture_native_event_decode") as phase:
                rows = phase.session.events.list_events_by_type(
                    event_types=(event.event_type,), limit=1
                )
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0], event)
                rows[0].payload["nested"]._values = ("caller mutation",)

        sys.setprofile(observe)
        try:
            for _ in range(3):
                read()
            self.assertEqual(len(decodes), 1)
            self.observed.discard_prompt_facts()
            self.assertFalse(self.observed._event_decoding._rows._entries)
            read()
            self.assertEqual(len(decodes), 2)
            with (
                self.assertRaisesRegex(RuntimeError, "fixture decode rollback"),
                self.provider.session() as session,
                session.transaction(),
            ):
                raise RuntimeError("fixture decode rollback")
            self.assertFalse(self.observed._event_decoding._rows._entries)
            # That session has its own unbound admission/head decoding. The
            # next owned read must decode afresh after the rollback discard.
            after_rollback = len(decodes)
            read()
            self.assertEqual(len(decodes), after_rollback + 1)
        finally:
            sys.setprofile(previous)

    def test_foreign_event_append_does_not_reuse_a_warm_selected_row(self):
        import json
        from uuid import uuid4

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from tests.support.substrate.database import mutate_native_from_process

        with self.provider.session() as session, session.transaction():
            original = session.events.append(
                event_type="fixture.prompt.foreign-event",
                actor_id=None,
                source="test.native-prompt",
                payload={"nested": ["original"]},
            )
        storage = RunStorage(self.provider, self.observed.history)
        self.addCleanup(storage.close)
        self.enterContext(storage.observe_prompt(self.observed))

        def read():
            with storage.read("fixture_foreign_event_decode") as phase:
                return phase.session.events.list_events_by_type(
                    event_types=(original.event_type,), limit=2
                )[-1]

        self.assertEqual(read(), original)
        self.assertTrue(self.observed._event_decoding._rows._entries)
        table = "[__core__].events" if self.engine == "sqlserver" else "events"
        marker = (
            (lambda name: ":" + name)
            if self.engine in {"sqlite", "oracle"}
            else lambda name: "%(" + name + ")s"
        )
        parameters = {
            "id": str(uuid4()),
            "event_type": original.event_type,
            "source": original.source,
            "payload_json": '{"nested":["foreign"]}',
        }
        statement = (
            f"INSERT INTO {table} (id,event_type,source,payload_json) VALUES ("
            + ",".join(marker(name) for name in parameters)
            + ")"
        )
        if self.engine == "sqlite":
            import subprocess
            import sys

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; db=sqlite3.connect(sys.argv[1]); "
                    "db.execute(sys.argv[2],json.loads(sys.argv[3])); db.commit(); db.close()",
                    str(self.provider.path),
                    statement,
                    json.dumps(parameters),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            mutate_native_from_process(
                self, self.provider, dialect=self.engine, statement=statement, parameters=parameters
            )
        fresh = read()
        self.assertEqual(fresh.id, parameters["id"])
        self.assertEqual(fresh.payload["nested"], ["foreign"])
        self.assertNotEqual(fresh, original)

    def test_raw_callback_mutation_cannot_publish_an_observation(self):
        from branespace.kernel.ports.substrate.transactions import TransactionError

        self.read()
        with (
            self.assertRaises(TransactionError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, __),
        ):

            def mutation():
                self.raw_change(session, 0)
                return "obsolete"

            self.observed.read_in_session(session, "callback", mutation, dependency="catalog")
        self.assertNotIn("callback", self.observed._prompt_answers)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_revoked_grant_is_fresh_after_retained_history_and_domain_reads(self):
        from dataclasses import asdict

        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrant,
            scoped_authority_scope_digest,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        grant = ScopedPermissionGrant(
            "fixture.domain",
            "fixture.domain.read",
            "low",
            "fixture.domain.scope",
            scoped_authority_scope_digest({}),
        )

        def service(session):
            return ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            )

        with self.provider.session() as session:
            service(session).grant(**asdict(grant), authority_scope={}, actor_id="fixture")

        def status():
            with (
                self.provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                return self.observed.read_in_session(
                    session,
                    "grant",
                    lambda: session.scoped_permissions.get(**asdict(grant)).status.value,
                    dependency="authorization",
                )

        self.assertEqual(status(), "active")
        self.read()
        with self.provider.session() as session:
            service(session).revoke(**asdict(grant), actor_id="fixture")
        self.assertEqual(status(), "revoked")

    def test_context_writers_preserve_only_unrelated_domains(self):
        from branespace.app.services.models.context.journal import _journal_transaction
        from branespace.app.services.models.context.readback import read_generation
        from tests.integration.models.context import test_journal, test_tool_retention

        case = test_journal.ContextJournalTests()
        self.addCleanup(case.doCleanups)
        case.prepare_provider = lambda: setattr(case, "provider", self.provider)
        case.setUp()
        self.read()
        before = self.sql_reads.copy()
        journal = case.begin()
        self.assert_preserved(before)
        publication = journal.publish(
            (case.original,),
            (),
            case.measurement,
            budget=case.budget,
            validate_source=case.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
        generation, units, _ = read_generation(journal, read_source=case.read_source)
        self.assertEqual((generation, units), (publication.generation_id, (case.original,)))
        self.assert_preserved(before)
        with _journal_transaction(self.provider, admitted=True) as (session, scope):
            retained = session.apply_context_tool_sources(
                test_tool_retention.ToolSourceContract.command(case),
                scope=scope,
            )
        self.assertEqual(len(retained), 2)
        self.assert_preserved(before)

    def test_queue_enqueue_claim_and_control_keep_current_facts(self):
        import json

        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
        )
        from tests.integration.agents.pending_inputs import test_queue

        case = test_queue.SQLitePersonalPendingTests()
        self.addCleanup(case.doCleanups)
        case.home, case.storage = self.home, self.provider
        case.initialize()
        record = case.record()
        inputs = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(
                self.provider,
                expected_history=self.provider.expected_history,
            ),
        )
        self.addCleanup(inputs.close)
        self.read()
        before = self.sql_reads.copy()
        queued = inputs.enqueue(
            session_id=record.session_id,
            input_id=record.input_id,
            mode="queue",
            command=json.loads(case.input_content),
        )
        self.assertEqual(queued.state, "pending")
        self.assert_preserved(before)
        claimed = inputs.claim(record.session_id)
        self.assertEqual((claimed.input_id, claimed.state), (record.input_id, "dispatching"))
        self.assert_preserved(before)
        with case.transaction() as (_, store, __):
            current = store.control(record.session_id)
            store.set_control(record.session_id, expected_revision=current["revision"], paused=True)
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
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
        from branespace.data_layer.transactions.canonical_commands import (
            finish_prompt_write_interval,
        )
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
        from branespace.data_layer.transactions.observations import _PromptWriteInterval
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
