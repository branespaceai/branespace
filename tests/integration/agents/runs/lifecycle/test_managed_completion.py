"""Canonical completion on actual managed sessions and retained credentials."""

import os
import unittest
from dataclasses import replace as replace
from unittest.mock import patch

from branespace.app.services.agents.runs.core.context import BoundModelControllerSnapshot
from branespace.app.services.agents.runs.managed.completion import (
    complete_managed_engine_in_transaction,
)
from branespace.app.services.agents.runs.managed.contracts import OriginEngineResult
from branespace.app.services.governance.managed_access.node_credentials import NodeCredentialProof
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission_fixture
from tests.integration.agents.runs.lifecycle.test_storage_phases import (
    completed_child,
)


class ManagedCompletionContract:
    setUp = admission_fixture.ManagedTurnAdmissionContract.setUp
    accept = admission_fixture.ManagedTurnAdmissionContract.accept
    revoke_membership = admission_fixture.ManagedTurnAdmissionContract.revoke_membership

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
        with admission_fixture.admitted_transaction(self) as (session, scope):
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

    def _assert_custody(self, session, scope, accepted, expected):
        attempt = session.enrolled_nodes.get_attempt(accepted.retained_authority_id, scope=scope)
        self.assertEqual(attempt.custody_state, expected)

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
            self._assert_custody(session, scope, accepted, "settled")

    def test_late_projection_failure_rolls_back_lifecycle_graph_and_settlement(self):
        accepted = self.accept()
        result = self.known_result(accepted)
        with self.provider.session() as session:
            before = session.events.list_events()
        with (
            self.assertRaises(LookupError),
            admission_fixture.admitted_transaction(self) as (session, scope),
            patch.object(session.turns, "mark_terminal", side_effect=LookupError("injected")),
        ):
            self.finish_in(session, scope, accepted, result)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(session.events.list_events(), before)
            self.assertEqual(session.runtime.get_job(accepted.lifecycle.job_id).state, "running")
            self.assertEqual(session.turns.get(accepted.turn.turn_id), accepted.turn)
            self._assert_custody(session, scope, accepted, "unresolved")


class SQLiteManagedCompletionTests(ManagedCompletionContract, unittest.TestCase):
    prepare_storage = admission_fixture.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedCompletionTests(ManagedCompletionContract, unittest.TestCase):
    prepare_storage = admission_fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage
