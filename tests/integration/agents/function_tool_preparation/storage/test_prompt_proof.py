"""Prompt history reuse cannot conceal local or independent-process mutations."""

import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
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
from branespace.data_layer.common.transactions.canonical_commands import event_commands
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.memory import memory_operation_invocations as memory
from branespace.kernel.domain.models import model_embedding_invocations as embedding
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from tests.integration.agents.function_tool_preparation.observations.fixed_prompt_loan import (
    FixedPromptLoanChecks,
)
from tests.integration.agents.function_tool_preparation.observations.history_confirmation import (
    confirm_during_history_read,
)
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


def write_in_other_process(case, path, sql, parameters=()):
    # A fresh process has neither this owner's invalidation channel nor its
    # cached values. Only the protected DB clock can detect the commit.
    script = """
import json, sqlite3, sys
from contextlib import closing

with closing(sqlite3.connect(sys.argv[1])) as database:
    database.execute(sys.argv[2], json.loads(sys.argv[3]))
    database.commit()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(path), sql, json.dumps(parameters)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    case.assertEqual(result.returncode, 0, result.stderr)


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
            write_in_other_process(self, database_path(self.home), sql, parameters)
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

    def test_other_process_content_change_refuses_next_exit(self):
        self.corrupt_content(external=True)

    def test_background_commit_during_history_confirmation_preserves_launch(self):
        confirm_during_history_read(self, self.warm_consent)

    def test_explicit_discard_during_history_confirmation_withholds_launch(self):
        confirm_during_history_read(self, self.warm_consent, discard=True)

    def test_closed_optional_owner_still_refuses_local_content_drift(self):
        self.corrupt_content(external=False, close_observation=True)

    def test_local_graph_change_refuses_next_exit(self):
        self.corrupt_graph(external=False)

    def test_live_history_owner_can_bind_a_run(self):
        consume_with_prompt_history(self, self.warm_consent)


def consume_during_background_commit(case, warm):
    from branespace.data_layer.common.agent_custody.graph_sets import observations as inventories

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


@contextmanager
def _prompt_writer(provider):
    with (
        provider.phase_session() as owner,
        owner.admitted_transaction() as (session, scope, _),
    ):
        yield session, scope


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


class SQLiteMemoryPromptDomainTests(unittest.TestCase):
    read = SQLitePromptDomainTests.read

    def setUp(self):
        SQLitePromptDomainTests.setUp(self)
        self.sql_reads["history"] = 0
        with _prompt_writer(self.provider) as (session, scope):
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
            with _prompt_writer(self.provider) as (session, scope):
                self.append(session, scope, kind, embedding.MODEL_EMBEDDING_EVENT_SOURCE, payload)
            self.assert_reads(1, 1, index)

    def test_foreign_write_is_not_explained_by_next_memory_intent(self):
        self.assert_reads(1, 1, 1)
        write_in_other_process(self, self.provider.path, "UPDATE connections SET display_name='0'")
        with _prompt_writer(self.provider) as (session, scope):
            self.intent(session, scope)
        self.assertEqual(self.read(), dict(catalog=0, authorization=0, history=0))
        self.assertEqual(self.sql_reads, dict(catalog=2, authorization=2, history=2))

    def test_substituted_relation_program_cannot_keep_prompt_facts(self):
        self.assert_reads(1, 1, 1)
        with _prompt_writer(self.provider) as (session, scope):
            service = session.brane_commands._service
            with patch.object(
                service,
                "create_relation_in_current_transaction",
                wraps=service.create_relation_in_current_transaction,
            ):
                self.relation(session, scope)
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


class SQLiteFixedPromptLoanTests(FixedPromptLoanChecks, unittest.TestCase):
    """The exact closed owner may lend provenance, never unknown native writes."""

    setUp = SQLitePromptDomainTests.setUp
    read = SQLitePromptDomainTests.read
