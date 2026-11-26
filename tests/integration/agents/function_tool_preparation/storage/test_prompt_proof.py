"""Prompt history reuse cannot conceal local or independent-process mutations."""

import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    read_bound_function_tool_turn,
)
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.transactions import event_commands
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.memory import memory_operation_invocations as memory
from branespace.kernel.domain.models import model_embedding_invocations as embedding
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_consent,
    test_context,
    test_profile,
)
from tests.integration.memory.operations.execution.test_memory_operation_invocation_events import (
    recall_fact_arguments,
)
from tests.integration.models.embedding.test_model_embedding_invocation_events import (
    expected_started_payload,
    terminal_payload_arguments,
)


class SQLitePromptProofTests(fixture.ProfileFixture, unittest.TestCase):
    engine = "sqlite"
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen
    authority = test_consent.ConsentContract.authority
    command = test_consent.ConsentContract.command
    arrange_input = test_consent.ConsentContract.arrange_input
    prepare_context = test_context.ContextContract.prepare_context

    def warm_consent(self):
        self.arrange_input(prior_blocks=("Earlier content verified before reuse.",))
        self.consent = self.prepare_context()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        source = self.consent.conversation_source
        source = replace(
            source,
            context_owner=replace(
                source.context_owner,
                prompt_observations=self.observed,
            ),
        )
        self.consent = replace(self.consent, conversation_source=source)
        self.reads = self.enterContext(
            patch.object(
                context,
                "materialize_turn_history",
                wraps=context.materialize_turn_history,
            )
        )
        self.history_read()
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)
        capture_function_tool_initial_authority(self.consent)
        self.assertEqual(self.reads.call_count, 1)

    def history_read(self, session=None):
        if session is not None:
            return context._history(
                None, self.home, self.turn, storage=session, observations=self.observed
            )
        with (
            self.observed.provider.phase_session(
                readonly=True, expected_history=self.observed.history
            ) as owner,
            owner.admitted_read() as (session, _),
        ):
            return self.history_read(session)

    def mutate(self, sql, parameters, *, external):
        if external:
            # A fresh process has neither this owner's invalidation channel nor
            # any of its cached values. Only the protected DB clock can detect it.
            import json

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.home)),
                    sql,
                    json.dumps(parameters),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.observed.provider.session() as session, session.transaction():
                session._connection.execute(sql, parameters)

    def corrupt_content(self, *, external, close_observation=False):
        self.warm_consent()
        if close_observation:
            self.observed.close()
        before = self.reads.call_count
        identity = self.consent.conversation_source.messages[0].content_object_id
        self.mutate(
            "INSERT OR REPLACE INTO structured_content_objects(object_id,size_bytes,payload_text) "
            "SELECT object_id,size_bytes+1,payload_text||' ' FROM structured_content_objects "
            "WHERE object_id=?",
            (identity,),
            external=external,
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertGreater(self.reads.call_count, before)
        self.assertFalse(self.source.requests())

    def corrupt_graph(self, *, external):
        self.warm_consent()
        identity = self.consent.conversation_source.messages[0].message_id
        self.mutate(
            "UPDATE relation_participants SET target_id=? WHERE target_id=? AND role='message'",
            (self.turn.submitted_message_id, identity),
            external=external,
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_local_content_change_refuses_next_exit(self):
        self.corrupt_content(external=False)

    def test_other_process_content_change_refuses_next_exit(self):
        self.corrupt_content(external=True)

    def test_closed_optional_history_owner_uses_fresh_reads_at_next_exit(self):
        self.warm_consent()
        self.observed.close()
        before = self.reads.call_count
        capture_function_tool_initial_authority(self.consent)
        self.assertGreater(self.reads.call_count, before)
        self.assertFalse(self.observed._prompt_answers)
        self.assertFalse(self.source.requests())

    def test_background_commit_during_quarantine_read_allows_initial_consumption(self):
        import sqlite3

        # Allow a real concurrent commit while the fixture holds its read snapshot.
        with closing(sqlite3.connect(database_path(self.home))) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        consume_during_background_commit(self, self.warm_consent)

    def test_explicit_discard_during_quarantine_read_still_stops_preparation(self):
        from branespace.data_layer.agent_custody.graph_sets import observations as inventories

        self.warm_consent()
        test_consent.ConsentContract.approve(self)
        self.observed.discard_prompt_facts()
        original = inventories._quarantine_present

        def discard_during_read(connection, dialect):
            present = original(connection, dialect)
            self.observed.discard_prompt_facts()
            return present

        with (
            patch.object(inventories, "_quarantine_present", discard_during_read),
            self.assertRaises(FunctionToolInitialConsentUnavailable),
        ):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.observed._prompt_answers)
        self.assertFalse(self.source.requests())

    def test_closed_optional_owner_still_refuses_local_content_drift(self):
        self.corrupt_content(external=False, close_observation=True)

    def test_closed_optional_owner_still_refuses_other_process_content_drift(self):
        self.corrupt_content(external=True, close_observation=True)

    def test_local_graph_change_refuses_next_exit(self):
        self.corrupt_graph(external=False)

    def test_other_process_graph_change_refuses_next_exit(self):
        self.corrupt_graph(external=True)

    def test_local_grant_revocation_refuses_exit_even_when_history_is_still_valid(self):
        self.warm_consent()
        grant = next(
            item for item in self.grant_owner.inspect().requirements if item.role == "agent_use"
        )
        with self.reopen().session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**asdict(grant.grant), actor_id="fixture-operator")
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_other_process_grant_change_refuses_next_exit(self):
        self.warm_consent()
        grant = next(
            item for item in self.grant_owner.inspect().requirements if item.role == "agent_use"
        )
        self.mutate(
            "UPDATE scoped_permission_grants SET status='revoked', revoked_at=granted_at "
            "WHERE caller_plugin_id=? AND capability_name=?",
            (grant.grant.caller_plugin_id, grant.grant.capability_name),
            external=True,
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_exact_runtime_bookkeeping_preserves_history_across_commit(self):
        self.warm_consent()
        with (
            self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
            owner.transaction() as (session, scope),
        ):
            self.history_read(session)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
            self.history_read(session)
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)

    def test_live_history_owner_can_bind_a_run(self):
        consume_with_prompt_history(self, self.warm_consent)

    def test_rollback_and_human_wait_retire_checked_history(self):
        self.warm_consent()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
            owner.transaction() as (session, scope),
        ):
            self.history_read(session)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
            raise RuntimeError("rollback")
        self.assertEqual(self.observed._prompt_answers, {})
        self.history_read()
        self.assertEqual(self.reads.call_count, 2)
        self.observed.discard_prompt_facts()
        self.history_read()
        self.assertEqual(self.reads.call_count, 3)

    def test_raw_mutation_cannot_be_explained_by_later_known_bookkeeping(self):
        self.warm_consent()
        identity = self.consent.conversation_source.messages[0].content_object_id
        with (
            self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
            owner.transaction() as (session, scope),
        ):
            self.history_read(session)
            session._connection.execute(
                "INSERT OR REPLACE INTO structured_content_objects(object_id,size_bytes,payload_text) "
                "SELECT object_id,size_bytes+1,payload_text||' ' FROM structured_content_objects "
                "WHERE object_id=?",
                (identity,),
            )
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="fixture.prompt.proof",
                payload={},
                actor_id=None,
            )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())


def consume_during_background_commit(case, warm):
    from branespace.data_layer.agent_custody.graph_sets import observations as inventories

    warm()
    test_consent.ConsentContract.approve(case)
    case.observed.discard_prompt_facts()
    original = inventories._quarantine_present
    visits = []

    def commit():
        with case.observed.provider.session() as writer, writer.transaction():
            writer.events.append(
                event_type="fixture.background.completed",
                source="fixture.background",
                actor_id=None,
                payload={"completed": True},
            )

    with ThreadPoolExecutor(max_workers=1) as worker:

        def overlapping_commit(connection, dialect):
            present = original(connection, dialect)
            if not visits:
                worker.submit(commit).result(timeout=20)
            visits.append(present)
            return present

        with patch.object(inventories, "_quarantine_present", overlapping_commit):
            captured = capture_function_tool_initial_authority(case.consent)
    case.assertTrue(visits)
    case.assertFalse(any(key[0] == "canonical_inventory" for key in case.observed._prompt_answers))
    initialized = test_consent.ConsentContract.consume(case, captured)
    case.assertEqual(initialized.state, "initialized", initialized.reason)
    case.assertFalse(case.source.requests())


def consume_with_prompt_history(case, warm):
    """Exercise the actual consent writer while its prompt history is retained."""
    warm()
    test_consent.ConsentContract.approve(case)
    case.history_read()
    if case.engine in ("sqlite", "oracle"):
        case.assertTrue(case.observed.provider.local_changes.prompt_reads_active)
    captured = capture_function_tool_initial_authority(case.consent)
    result = test_consent.ConsentContract.consume(case, captured)
    case.assertEqual(result.state, "initialized", result.reason)
    claim = result.custody.claim_for_worker_launch()
    with case.assertRaises(RuntimeError):
        result.custody.claim_for_worker_launch()
    bound = read_bound_function_tool_turn(
        consent=case.consent,
        challenge=result.consumed_challenge,
        storage_provider=case.reopen(),
        expected_history=captured.history,
    )
    case.assertEqual((bound.job_id, bound.run_id), (claim.job.id, claim.run.id))
    case.assertFalse(case.source.requests())


class SQLitePromptDomainTests(unittest.TestCase):
    """Real SQL readers share only explicitly classified local writer cuts."""

    def setUp(self):
        from tests.integration.models.context.test_preparation import ContextPromptDomainTests

        ContextPromptDomainTests.prepare_provider(self)
        with self.provider.session() as session, session.transaction():
            session.connections.create(
                connection_id="conn_" + "a" * 32,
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
            self.history = history
        self.observed = self.enterContext(
            PreparationObservations(
                provider=self.provider, history=self.history, require_local=lambda: None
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
                return int(
                    session._connection.execute("SELECT display_name FROM connections").fetchone()[
                        0
                    ]
                )

            result[dependency] = self.observed.read_in_session(
                session, dependency, acquire, dependency=dependency
            )
        return result

    def test_known_job_writer_keeps_one_sql_read_per_domain(self):
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.prompt.proof", payload={}, actor_id=None
            )
            self.read(session)
        self.read()
        self.assertEqual(self.sql_reads, {"catalog": 1, "authorization": 1})

    def test_local_raw_mutation_forces_both_readers_to_current_rows(self):
        self.read()
        with self.provider.session() as session, session.transaction():
            session._connection.execute("UPDATE connections SET display_name='0'")
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_other_process_mutation_forces_both_readers_to_current_rows(self):
        self.read()
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
                "c.execute(\"UPDATE connections SET display_name='0'\"); c.commit(); c.close()",
                str(self.provider.path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_rollback_even_without_a_write_discards_both_domains(self):
        self.read()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction(),
        ):
            raise RuntimeError("rollback")
        self.assertFalse(self.observed._prompt_answers)
        self.read()
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_nested_unknown_command_cannot_inherit_outer_classification(self):
        from branespace.data_layer.transactions.observations import prompt_domain_command

        self.read()
        with (
            self.provider.session() as session,
            session.transaction(),
            prompt_domain_command(session.transactions, preserved=("catalog", "authorization")),
            prompt_domain_command(session.transactions, preserved=()),
        ):
            session._connection.execute("UPDATE connections SET display_name='0'")
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_raw_callback_mutation_cannot_publish_or_be_explained_by_known_job(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.read()
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):

            def mutation():
                session._connection.execute("UPDATE connections SET display_name='0'")
                return "obsolete"

            self.observed.read_in_session(session, "callback", mutation, dependency="catalog")
            self.assertNotIn("callback", self.observed._prompt_answers)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.prompt.proof", payload={}, actor_id=None
            )
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_each_read_phase_reads_one_clock_for_all_named_proofs(self):
        from branespace.data_layer.transactions.leased_handles import LeaseConnection

        native, clocks = LeaseConnection._invoke_native, []

        def counted(connection, call, *args, **kwargs):
            if args and type(args[0]) is str and "committed_change_input AS" in args[0]:
                clocks.append(args[0])
            return native(connection, call, *args, **kwargs)

        with patch.object(LeaseConnection, "_invoke_native", counted):
            for _ in range(2):
                with (
                    self.provider.phase_session(readonly=True) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    for domain in ("history", "catalog", "authorization", None) * 2:
                        self.assertIsNotNone(session.observe_prompt_reads(dependency=domain))
        self.assertEqual(len(clocks), 2)

    def test_read_phase_clock_reuse_still_requires_current_native_eligibility(self):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertIsNotNone(session.observe_prompt_reads(dependency="catalog"))
            # Supported own maintenance invalidates the physical profile before
            # it changes structure. No old per-visit counter may outlive that cut.
            self.provider.local_changes.invalidate_structure()
            self.assertIsNone(session.observe_prompt_reads(dependency="catalog"))

    def test_rolled_back_acquisition_callback_cannot_publish(self):
        self.read()
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, __),
        ):

            def mutate():
                session._connection.execute("SAVEPOINT callback_mutation")
                session._connection.execute("UPDATE connections SET display_name='0'")
                session._connection.execute("ROLLBACK TO callback_mutation")
                session._connection.execute("RELEASE callback_mutation")
                return "obsolete"

            self.observed.read_in_session(session, "callback", mutate, dependency="catalog")
            self.fail("A rolled-back raw callback mutation escaped its native bracket.")
        self.assertNotIn("callback", self.observed._prompt_answers)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_retention_callback_mutation_cannot_publish(self):
        self.read()
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, __),
        ):

            def retain(_result):
                session._connection.execute("UPDATE connections SET display_name='0'")
                return True

            self.observed.read_in_session(
                session, "callback", lambda: "obsolete", dependency="catalog", retain=retain
            )
            self.fail("A raw retention callback mutation escaped its native bracket.")
        self.assertNotIn("callback", self.observed._prompt_answers)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_mutating_acquisition_is_refused_before_retention_callback(self):
        from unittest.mock import Mock

        self.read()
        retain = Mock(return_value=True)
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, __),
        ):

            def mutate():
                session._connection.execute("UPDATE connections SET display_name='0'")
                return "obsolete"

            self.observed.read_in_session(
                session, "callback", mutate, dependency="catalog", retain=retain
            )
            self.fail("An unchecked acquisition reached its retention callback.")
        retain.assert_not_called()
        self.assertNotIn("callback", self.observed._prompt_answers)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_acquisition_callback_cannot_replace_its_transaction_owner(self):
        self.read()
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, _, __),
        ):
            transactions = session.transactions

            def mutate():
                session.transactions = object()
                return "obsolete"

            try:
                self.observed.read_in_session(session, "callback", mutate, dependency="catalog")
                self.fail("A callback replaced its captured transaction owner.")
            finally:
                session.transactions = transactions
        self.assertNotIn("callback", self.observed._prompt_answers)


class SQLiteMemoryPromptDomainTests(unittest.TestCase):
    read = SQLitePromptDomainTests.read

    def setUp(self):
        SQLitePromptDomainTests.setUp(self)
        self.sql_reads["history"] = 0
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            job = session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.memory", payload={}, actor_id=None
            )
            self.run = session.runtime_commands.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id=None
            )

    def append(self, session, scope, kind, source, payload):
        return session.events.append_in_current_transaction(
            scope=scope, event_type=kind, source=source, actor_id=None, payload=payload
        )

    def intent(self, session, scope):
        return self.append(
            session,
            scope,
            memory.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            memory.MEMORY_OPERATION_EVENT_SOURCE,
            memory.memory_operation_intent_payload(**recall_fact_arguments()),
        )

    def outcome(self, session, scope):
        return self.append(
            session,
            scope,
            memory.MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            memory.MEMORY_OPERATION_EVENT_SOURCE,
            memory.memory_operation_outcome_payload(
                **recall_fact_arguments(),
                outcome_state="success",
                outcome_reason=memory.MEMORY_RECALL_SUCCEEDED_REASON,
                recall_item_count=0,
                observe_disposition=None,
            ),
        )

    def relation(
        self,
        session,
        scope,
        *,
        move="fixture.move",
        intent="fixture.intent",
        outcome="fixture.outcome",
    ):
        return session.brane_commands.create_relation_in_current_transaction(
            scope=scope,
            relation_type="core.move.attempted_memory_recall",
            actor_id=None,
            participants=(
                RelationParticipant("move", RelationTargetType.MOVE, move, 1),
                RelationParticipant(
                    "memory_recall_intent_event", RelationTargetType.EVENT, intent, 2
                ),
                RelationParticipant(
                    "memory_recall_outcome_event", RelationTargetType.EVENT, outcome, 3
                ),
            ),
        )

    def assert_reads(self, catalog, authorization, history):
        self.read()
        self.assertEqual(
            self.sql_reads, dict(catalog=catalog, authorization=authorization, history=history)
        )

    def test_embedding_started_and_terminal_preserve_connection_facts_only(self):
        self.assert_reads(1, 1, 1)
        terminal = embedding.model_embedding_terminal_payload(
            **terminal_payload_arguments(
                terminal_state="completed",
                terminal_reason=embedding.MODEL_EMBEDDING_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
        )
        for index, (kind, payload) in enumerate(
            (
                (embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE, expected_started_payload()),
                (embedding.MODEL_EMBEDDING_COMPLETED_EVENT_TYPE, terminal),
            ),
            2,
        ):
            with (
                self.provider.phase_session() as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                self.append(session, scope, kind, embedding.MODEL_EMBEDDING_EVENT_SOURCE, payload)
            self.assert_reads(1, 1, index)

    def test_recall_t1_and_t2_writes_keep_catalog_and_authorization(self):
        self.assert_reads(1, 1, 1)
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            move = session.runtime_commands.create_move_in_current_transaction(
                scope=scope,
                run_id=self.run.id,
                move_type="core.move.memory_recall",
                payload={},
                actor_id=None,
            )
            move = session.runtime_commands.transition_move_in_current_transaction(
                scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id=None
            )
            intent = self.intent(session, scope)
        self.assert_reads(1, 1, 2)
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            outcome = self.outcome(session, scope)
            self.relation(session, scope, move=move.id, intent=intent.id, outcome=outcome.id)
            session.runtime_commands.transition_move_in_current_transaction(
                scope=scope, move_id=move.id, state=MoveState.COMPLETED, actor_id=None
            )
        self.assert_reads(1, 1, 3)

    def test_raw_mutation_is_not_explained_by_following_memory_intent(self):
        self.assert_reads(1, 1, 1)
        with (
            self.assertRaises(TransactionScopeError),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session._connection.execute("UPDATE connections SET display_name='0'")
            self.intent(session, scope)
        self.assertEqual(self.read(), dict(catalog=1, authorization=1, history=1))
        self.assertEqual(self.sql_reads, dict(catalog=2, authorization=2, history=2))

    def test_foreign_write_is_not_explained_by_next_memory_intent(self):
        self.assert_reads(1, 1, 1)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
                "c.execute(\"UPDATE connections SET display_name='0'\"); c.commit(); c.close()",
                str(self.provider.path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.intent(session, scope)
        self.assertEqual(self.read(), dict(catalog=0, authorization=0, history=0))
        self.assertEqual(self.sql_reads, dict(catalog=2, authorization=2, history=2))

    def test_memory_relation_with_brane_anchor_cannot_keep_prompt_facts(self):
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            anchor = session.brane_commands.create_brane_in_current_transaction(
                scope=scope, brane_type="fixture.authority", actor_id=None
            )
        self.assert_reads(1, 1, 1)
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.brane_commands.create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.move.attempted_memory_recall",
                actor_id=None,
                participants=(
                    RelationParticipant("move", RelationTargetType.BRANE, anchor.id, 1),
                    RelationParticipant(
                        "memory_recall_intent_event", RelationTargetType.EVENT, "intent", 2
                    ),
                    RelationParticipant(
                        "memory_recall_outcome_event", RelationTargetType.EVENT, "outcome", 3
                    ),
                ),
            )
        self.assert_reads(2, 2, 2)

    def test_substituted_relation_program_cannot_keep_prompt_facts(self):
        self.assert_reads(1, 1, 1)
        with (
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            service = session.brane_commands._service
            with patch.object(
                service,
                "create_relation_in_current_transaction",
                wraps=service.create_relation_in_current_transaction,
            ):
                self.relation(session, scope)
        self.assert_reads(2, 2, 2)

    def test_rollback_after_memory_fact_retires_all_domains(self):
        self.assert_reads(1, 1, 1)
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.intent(session, scope)
            raise RuntimeError("fixture rollback")
        self.assert_reads(2, 2, 2)

    def test_substituted_embedding_parser_cannot_keep_prompt_facts(self):
        self.assert_reads(1, 1, 1)
        with (
            patch.object(
                embedding,
                "parse_model_embedding_started_payload",
                wraps=embedding.parse_model_embedding_started_payload,
            ),
            self.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            self.append(
                session,
                scope,
                embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                embedding.MODEL_EMBEDDING_EVENT_SOURCE,
                expected_started_payload(),
            )
        self.assert_reads(2, 2, 2)

    def test_malformed_or_foreign_event_does_not_gain_preservation(self):
        payload = expected_started_payload()
        for kind, source, value in (
            (embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE, "foreign.source", payload),
            (
                embedding.MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                embedding.MODEL_EMBEDDING_EVENT_SOURCE,
                dict(payload) | {"authorization_id": "foreign.subject"},
            ),
            (
                embedding.MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
                embedding.MODEL_EMBEDDING_EVENT_SOURCE,
                payload,
            ),
            (
                memory.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                memory.MEMORY_OPERATION_EVENT_SOURCE,
                {},
            ),
        ):
            with self.subTest(kind=kind, source=source):
                self.assertFalse(event_commands._model_event_preserved_domains(kind, source, value))


class SQLiteFixedPromptLoanTests(unittest.TestCase):
    """The exact closed owner may lend provenance, never unknown native writes."""

    setUp = SQLitePromptDomainTests.setUp
    read = SQLitePromptDomainTests.read

    def fresh_read(self, session):
        from branespace.data_layer.transactions.canonical_commands import read_phase_authority

        result = {}
        for domain in self.sql_reads:

            def acquire(domain=domain):
                self.sql_reads[domain] += 1
                return int(
                    session._connection.execute("SELECT display_name FROM connections").fetchone()[
                        0
                    ]
                )

            result[domain] = read_phase_authority(
                session.transactions, session._connection, domain, acquire
            )
        return result

    def fixed(self, *, absent_proof=False):
        from contextlib import contextmanager, nullcontext

        from branespace.data_layer.transactions.canonical_commands import FixedPromptObservation
        from branespace.data_layer.transactions.observations import prompt_domain_command
        from branespace.data_layer.transactions.phase import _ClosedCommandPhase

        @contextmanager
        def owned():
            with (
                self.provider.phase_session() as owner,
                owner.admitted_transaction() as (session, scope, _),
                self.observed.bind_session(session),
            ):
                admitted = session.transactions._storage_phase
                fixed = _ClosedCommandPhase(session, scope, admitted.observation, "sqlite")
                self.program_current = True
                with (
                    patch.object(session, "observe_prompt_reads", return_value=None)
                    if absent_proof
                    else nullcontext()
                ):
                    loan = FixedPromptObservation(
                        admitted,
                        fixed,
                        domains=("catalog", "authorization"),
                        program=lambda: self.program_current,
                    )
                session.transactions._storage_phase = fixed
                try:
                    with (
                        prompt_domain_command(
                            session.transactions, preserved=("catalog", "authorization")
                        ),
                        loan.activate(),
                    ):
                        yield session, scope, loan
                    admitted._accepted = admitted, fixed.witness()
                finally:
                    fixed.close()
                    session.transactions._storage_phase = admitted

        return owned()

    def test_another_writer_start_retires_reuse_during_an_unchanged_native_read(self):
        self.read()
        with self.fixed() as (session, scope, loan):
            phase = loan.phase
            cut = phase.read_checkpoint(scope)
            self.assertIs(cut[1], loan)
            changes = loan.proofs["authorization"].local_owner
            writer = changes.begin()
            try:
                row = session._connection.execute("SELECT display_name FROM connections").fetchone()
                self.assertEqual(row[0], "1")
                self.assertIsNone(loan.proof("authorization"))
                self.assertNotEqual(phase.read_checkpoint(scope), cut)
                phase.require_read_unchanged(scope, cut)
                self.assertEqual(self.fresh_read(session), {"catalog": 1, "authorization": 1})
                self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})
            finally:
                changes.settle(writer, outcome="committed", changed=False)

    def test_retiring_prompt_reuse_cannot_mask_a_native_mutation(self):
        self.read()
        with self.assertRaises(TransactionScopeError), self.fixed() as (session, scope, loan):
            cut = loan.phase.read_checkpoint(scope)
            changes = loan.proofs["authorization"].local_owner
            writer = changes.begin()
            try:
                session._connection.execute("UPDATE connections SET display_name='0'")
                loan.phase.require_read_unchanged(scope, cut)
            finally:
                changes.settle(writer, outcome="committed", changed=False)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})

    def test_loan_survives_exact_owned_bookkeeping_without_repeating_fact_sql(self):
        self.read()
        with self.fixed() as (session, scope, loan):
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
            with loan.owned_fragment():
                session.runtime_commands.create_job_in_current_transaction(
                    scope=scope, job_type="fixture.fixed.loan", payload={}, actor_id=None
                )
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        self.assertEqual(self.sql_reads, {"catalog": 1, "authorization": 1})

    def test_raw_native_write_before_reuse_is_rejected(self):
        self.read()
        with (
            self.assertRaisesRegex(TransactionScopeError, "outside its owned fragment"),
            self.fixed() as (session, _, _),
        ):
            session._connection.execute("UPDATE connections SET display_name='0'")
            self.read(session)
        self.assertEqual(self.read(), {"catalog": 1, "authorization": 1})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_substitution_and_unknown_nested_command_do_not_lend_old_facts(self):
        from branespace.data_layer.transactions.observations import prompt_domain_command

        self.read()
        with self.fixed() as (session, _, loan):
            self.program_current = False
            self.assertIsNone(loan.proof("authorization"))
            self.fresh_read(session)
            self.program_current = True
            with prompt_domain_command(session.transactions, preserved=()):
                session._connection.execute("UPDATE connections SET display_name='0'")
            self.assertIsNone(loan.proof("authorization"))
            self.assertEqual(self.fresh_read(session), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 3, "authorization": 3})

    def test_program_drift_retires_other_prompt_keys_at_commit(self):
        self.read()  # Two independently retained catalog/authorization keys.
        with self.fixed() as (session, _, loan):
            with loan.owned_fragment():
                session._connection.execute("UPDATE connections SET display_name='0'")
                self.program_current = False
            self.assertFalse(loan.interval.safe)
            self.assertFalse(loan.proofs)
        # No later unknown command may mask the invalidation being tested.
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
        self.assertEqual(self.sql_reads, {"catalog": 2, "authorization": 2})

    def test_missing_initial_proof_keeps_ordinary_fresh_acquisition(self):
        from branespace.data_layer.transactions.canonical_commands import read_phase_authority

        self.read()
        with self.fixed(absent_proof=True) as (session, _, loan):
            self.assertFalse(loan.proofs)
            self.assertFalse(loan.active)
            self.assertIsNone(getattr(loan.phase, "_prompt_observation_loan", None))
            with patch.object(
                loan.interval, "_witness", side_effect=AssertionError("no loan guard")
            ):
                self.assertIsNone(loan.proof("authorization"))
                result = read_phase_authority(
                    session.transactions,
                    session._connection,
                    "absent-proof",
                    lambda: tuple(
                        session._connection.execute(
                            "SELECT display_name FROM connections"
                        ).fetchone()
                    ),
                )
            self.assertEqual(result, ("1",))

    def test_lost_oracle_structural_eligibility_retires_loan(self):
        self.read()
        with self.fixed() as (_, _, loan):
            # Exercise the Oracle-specific eligibility branch with a real loan;
            # native namespace/role mechanics remain the native suite's job.
            loan.interval.dialect = "oracle"
            try:
                with patch.object(
                    loan.transactions, "_writer_change_tracking", return_value=False, create=True
                ) as eligibility:
                    self.assertIsNone(loan.proof("authorization"))
                    eligibility.assert_called_once_with()
                    self.assertFalse(loan.interval.safe)
            finally:
                loan.interval.dialect = "sqlite"
            self.assertIsNone(loan.proof("authorization"))

    def test_fixed_authorization_miss_uses_adapter_without_host_callback(self):
        from branespace.data_layer.transactions.canonical_commands import read_prompt_authorization

        self.read()
        with self.fixed() as (session, scope, loan):
            self.assertIsNotNone(loan.proof("authorization"))
            calls = []

            def read_current():
                calls.append(scope)
                return session._connection.execute(
                    "SELECT display_name FROM connections"
                ).fetchone()[0]

            self.assertEqual(
                read_prompt_authorization(session, self.observed, "authorization", read_current), 1
            )
            self.assertEqual(calls, [])
            self.observed.discard_prompt_facts()
            self.assertEqual(
                read_prompt_authorization(
                    session, self.observed, "authorization", read_current, retain=self.fail
                ),
                "1",
            )
            self.assertEqual(calls, [scope])
            self.assertNotIn("authorization", self.observed._prompt_answers)
            with self.assertRaises(TransactionScopeError):
                self.observed.read_in_session(
                    session, "ordinary", self.fail, dependency="authorization"
                )

    def test_command_close_and_suspension_end_the_loan(self):
        from types import SimpleNamespace

        self.read()
        with self.fixed() as (session, _, loan):
            self.assertIsNotNone(loan.proof("authorization"))
            loan.phase._exit_owner = SimpleNamespace(_suspended=True)
            try:
                self.assertIsNone(loan.proof("authorization"))
            finally:
                loan.phase._exit_owner = None
            self.assertEqual(self.fresh_read(session), {"catalog": 1, "authorization": 1})
        self.assertIsNone(loan.proof("authorization"))

    def test_closed_command_does_not_run_a_host_callback_when_loan_is_unavailable(self):
        from unittest.mock import Mock

        self.read()
        with self.fixed() as (session, _, __):
            self.program_current = False
            callback = Mock(return_value="not called")
            with self.assertRaises(TransactionScopeError):
                self.observed.read_in_session(session, "callback", callback, dependency="catalog")
            callback.assert_not_called()

    def test_independent_writer_is_excluded_then_next_phase_reads_its_change(self):
        self.read()
        script = (
            "import sqlite3,sys; c=sqlite3.connect(sys.argv[1],timeout=0); "
            "c.execute(\"UPDATE connections SET display_name='0'\"); c.commit()"
        )
        with self.fixed() as (session, _, _):
            result = subprocess.run(
                [sys.executable, "-c", script, str(self.provider.path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("database is locked", result.stderr)
            self.assertEqual(self.read(session), {"catalog": 1, "authorization": 1})
        generation = self.provider.local_changes.prompt_generation
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.provider.path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.provider.local_changes.prompt_generation, generation)
        self.assertEqual(self.read(), {"catalog": 0, "authorization": 0})
