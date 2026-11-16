"""Prompt history reuse cannot conceal local or independent-process mutations."""

import subprocess
import sys
import unittest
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
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_consent,
    test_context,
    test_profile,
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
        source = replace(source, context_owner=replace(
            source.context_owner, prompt_observations=self.observed,
        ))
        self.consent = replace(self.consent, conversation_source=source)
        self.reads = self.enterContext(patch.object(
            context, "materialize_turn_history", wraps=context.materialize_turn_history,
        ))
        self.history_read()
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)
        capture_function_tool_initial_authority(self.consent)
        self.assertEqual(self.reads.call_count, 1)

    def history_read(self, session=None):
        if session is not None:
            return context._history(None, self.home, self.turn, storage=session,
                                    observations=self.observed)
        with (self.observed.provider.phase_session(readonly=True,
                expected_history=self.observed.history) as owner,
                owner.admitted_read() as (session, _)):
            return self.history_read(session)

    def mutate(self, sql, parameters, *, external):
        if external:
            # A fresh process has neither this owner's invalidation channel nor
            # any of its cached values. Only the protected DB clock can detect it.
            import json
            result = subprocess.run([sys.executable, "-c",
                "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                str(database_path(self.home)), sql, json.dumps(parameters)],
                capture_output=True, text=True, timeout=10)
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
        self.mutate("INSERT OR REPLACE INTO structured_content_objects(object_id,size_bytes,payload_text) "
                    "SELECT object_id,size_bytes+1,payload_text||' ' FROM structured_content_objects "
                    "WHERE object_id=?", (identity,), external=external)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertGreater(self.reads.call_count, before)
        self.assertFalse(self.source.requests())

    def corrupt_graph(self, *, external):
        self.warm_consent()
        identity = self.consent.conversation_source.messages[0].message_id
        self.mutate("UPDATE relation_participants SET target_id=? "
                    "WHERE target_id=? AND role='message'",
                    (self.turn.submitted_message_id, identity), external=external)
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
        grant = next(item for item in self.grant_owner.inspect().requirements if item.role == "agent_use")
        with self.reopen().session() as session:
            ScopedPermissionGrantService(grants=session.scoped_permissions, events=session.events,
                transactions=session).revoke(**asdict(grant.grant), actor_id="fixture-operator")
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_other_process_grant_change_refuses_next_exit(self):
        self.warm_consent()
        grant = next(item for item in self.grant_owner.inspect().requirements if item.role == "agent_use")
        self.mutate("UPDATE scoped_permission_grants SET status='revoked', revoked_at=granted_at "
                    "WHERE caller_plugin_id=? AND capability_name=?",
                    (grant.grant.caller_plugin_id, grant.grant.capability_name), external=True)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_exact_runtime_bookkeeping_preserves_history_across_commit(self):
        self.warm_consent()
        with (self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
                owner.transaction() as (session, scope)):
            self.history_read(session)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.prompt.proof", payload={}, actor_id=None,
            )
            self.history_read(session)
        self.history_read()
        self.assertEqual(self.reads.call_count, 1)

    def test_live_history_owner_can_bind_a_run(self):
        consume_with_prompt_history(self, self.warm_consent)

    def test_rollback_and_human_wait_retire_checked_history(self):
        self.warm_consent()
        with (self.assertRaisesRegex(RuntimeError, "rollback"),
              self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
              owner.transaction() as (session, scope)):
            self.history_read(session)
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.prompt.proof", payload={}, actor_id=None,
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
        with (self.observed.provider.phase_session(expected_history=self.observed.history) as owner,
                owner.transaction() as (session, scope)):
            self.history_read(session)
            session._connection.execute(
                "INSERT OR REPLACE INTO structured_content_objects(object_id,size_bytes,payload_text) "
                "SELECT object_id,size_bytes+1,payload_text||' ' FROM structured_content_objects "
                "WHERE object_id=?", (identity,))
            session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="fixture.prompt.proof", payload={}, actor_id=None,
            )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())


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
        consent=case.consent, challenge=result.consumed_challenge,
        storage_provider=case.reopen(), expected_history=captured.history,
    )
    case.assertEqual((bound.job_id, bound.run_id), (claim.job.id, claim.run.id))
    case.assertFalse(case.source.requests())
