"""Canonical completion on actual managed sessions and retained credentials."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.runs.core.context import BoundModelControllerSnapshot
from branespace.app.services.agents.runs.core.model_child import (
    append_model_intent_in_current_transaction,
    append_model_started_in_current_transaction,
    append_model_terminal_and_trace_in_current_transaction,
    bound_provider_result,
    incomplete_attempt,
)
from branespace.app.services.agents.runs.managed.completion import (
    complete_managed_engine_in_transaction,
)
from branespace.app.services.agents.runs.managed.contracts import OriginEngineResult
from branespace.app.services.agents.runs.managed.turns import ManagedTurnUnavailable
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.app.services.governance.managed_access.node_credentials import NodeCredentialProof
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.governance.managed_identity import EnrolledNodeDenied
from branespace.kernel.services.agent_runs import validate_agent_run_facts
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission_fixture
from tests.integration.agents.runs.lifecycle.test_storage_phases import (
    child_context,
    child_intent,
    child_result,
    completed_child,
)


class ManagedCompletionContract:
    setUp = admission_fixture.ManagedTurnAdmissionContract.setUp
    accept = admission_fixture.ManagedTurnAdmissionContract.accept

    def known_result(self, accepted):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            attempt = completed_child(
                session, scope, accepted.facts, accepted.lifecycle, self.arguments["operation_id"]
            )
        return OriginEngineResult(
            AgentRunProviderResult.from_payload(
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "Private completed output"}],
                }
            ),
            False,
            BoundModelControllerSnapshot(1, False, attempt),
        )

    def finish(self, accepted, result, **changes):
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            return self.finish_in(session, scope, accepted, result, **changes)

    def finish_in(self, session, scope, accepted, result, **changes):
        return complete_managed_engine_in_transaction(
            **(
                dict(
                    session=session,
                    scope=scope,
                    namespace=self.handle,
                    app_home=self.home,
                    job_id=accepted.lifecycle.job_id,
                    retained_authority_id=accepted.retained_authority_id,
                    retained_authority_revision=accepted.retained_authority_revision,
                    evidence_proof=NodeCredentialProof(
                        self.registration.credential_id, self.registration.verifier_digest
                    ),
                    result=result,
                    now=admission_fixture.NOW,
                )
                | changes
            )
        )

    def revoke_membership(self):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )

    def test_success_after_membership_revocation_publishes_graph_and_settles_custody(self):
        accepted = self.accept()
        result = self.known_result(accepted)
        self.revoke_membership()
        turn = self.finish(accepted, result)
        self.assertEqual(turn.state, "completed")
        self.assertIsNotNone(turn.output_message_id)
        self.assertTrue((self.home / "objects").is_dir())
        with self.provider.session() as session, session.transactions.transaction() as scope:
            facts = validate_agent_run_facts(
                runtime=session.runtime,
                events=session.events,
                relations=session.relations,
                job_id=accepted.lifecycle.job_id,
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    accepted.retained_authority_id, scope=scope
                ).custody_state,
                "settled",
            )
            self.assertIsNotNone(session.branes.get_brane(turn.output_message_id))
            self.assertNotIn("Private completed output", repr(session.events.list_events()))

    def test_engine_failure_before_model_can_settle_after_membership_revocation(self):
        accepted = self.accept()
        self.revoke_membership()
        turn = self.finish(
            accepted, OriginEngineResult(None, True, BoundModelControllerSnapshot(0, False, None))
        )
        self.assertEqual(turn.state, "failed")
        self.assertEqual(turn.reason_code, "agent_provider_failed")
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(session.runtime.get_job(accepted.lifecycle.job_id).state, "failed")
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    accepted.retained_authority_id, scope=scope
                ).custody_state,
                "settled",
            )

    def test_unknown_turn_and_custody_remain_after_later_definitive_child_evidence(self):
        accepted = self.accept()
        context = child_context(accepted.facts)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            intent = append_model_intent_in_current_transaction(
                session=session,
                scope=scope,
                context=context,
                intent_payload=child_intent(
                    accepted.facts, accepted.lifecycle, self.arguments["operation_id"], context
                ),
            )
            started = append_model_started_in_current_transaction(
                session=session, scope=scope, context=context
            )
        attempt = incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=context.invocation_id,
            intent_event=intent,
            started_event=started,
        )
        unknown = OriginEngineResult(None, True, BoundModelControllerSnapshot(1, False, attempt))
        turn = self.finish(accepted, unknown)
        self.assertEqual(turn.state, "outcome_unknown")
        with self.provider.session() as session, session.transactions.transaction() as scope:
            normalized, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
                session=session, scope=scope, context=context, result=child_result(context)
            )
        late = replace(
            attempt,
            attempt_state="succeeded",
            provider_result=bound_provider_result(normalized, trace=trace),
            terminal_event=terminal,
            trace_event=trace,
        )
        later = OriginEngineResult(
            AgentRunProviderResult.from_payload(
                {"schema_version": 1, "output": [{"type": "text", "text": "late"}]}
            ),
            False,
            BoundModelControllerSnapshot(1, False, late),
        )
        self.assertEqual(self.finish(accepted, later), turn)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(session.runtime.get_job(accepted.lifecycle.job_id).state, "running")
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    accepted.retained_authority_id, scope=scope
                ).custody_state,
                "unresolved",
            )
            self.assertIsNone(session.turns.get(turn.turn_id).output_message_id)

    def test_wrong_credential_or_invented_child_evidence_cannot_close(self):
        accepted = self.accept()
        result = self.known_result(accepted)
        with self.assertRaises(EnrolledNodeDenied):
            self.finish(
                accepted,
                result,
                evidence_proof=NodeCredentialProof(self.registration.credential_id, "b" * 64),
            )
        original = result.snapshot.attempt
        invalid = replace(
            original, terminal_event=replace(original.terminal_event, payload={"forged": True})
        )
        with self.assertRaises(ManagedTurnUnavailable):
            self.finish(
                accepted, replace(result, snapshot=replace(result.snapshot, attempt=invalid))
            )
        invalid = replace(original, attempt_state="failed")
        with self.assertRaises(ManagedTurnUnavailable):
            self.finish(
                accepted, replace(result, snapshot=replace(result.snapshot, attempt=invalid))
            )
        with self.provider.session() as session:
            self.assertEqual(session.turns.get(accepted.turn.turn_id), accepted.turn)
            self.assertEqual(session.runtime.get_job(accepted.lifecycle.job_id).state, "running")

    def test_late_projection_failure_rolls_back_lifecycle_graph_and_settlement(self):
        accepted = self.accept()
        result = self.known_result(accepted)
        with self.provider.session() as session:
            before = session.events.list_events()
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
            patch.object(session.turns, "mark_terminal", side_effect=LookupError("injected")),
        ):
            self.finish_in(session, scope, accepted, result)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(session.events.list_events(), before)
            self.assertEqual(session.runtime.get_job(accepted.lifecycle.job_id).state, "running")
            self.assertEqual(session.turns.get(accepted.turn.turn_id), accepted.turn)
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    accepted.retained_authority_id, scope=scope
                ).custody_state,
                "unresolved",
            )


class SQLiteManagedCompletionTests(ManagedCompletionContract, unittest.TestCase):
    prepare_storage = admission_fixture.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedCompletionTests(ManagedCompletionContract, unittest.TestCase):
    prepare_storage = admission_fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage
