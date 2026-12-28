"""Exact selected-store dispatch/evidence custody, before real origin execution."""

import os
import unittest
from dataclasses import replace

from branespace.app.services.agents.runs.managed.model import (
    begin_model_in_transaction,
    finish_model_in_transaction,
)
from branespace.app.services.agents.runs.managed.operation import read_managed_operation
from branespace.app.services.agents.runs.managed.turns import ManagedTurnUnavailable
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialProof,
)
from branespace.kernel.domain.governance.managed_identity import EnrolledNodeDenied
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission_fixture
from tests.integration.agents.runs.lifecycle.test_storage_phases import child_context, child_result


class ManagedModelEvidenceContract:
    def setUp(self):
        admission_fixture.ManagedTurnAdmissionContract.setUp(self)
        self.accepted = admission_fixture.ManagedTurnAdmissionContract.accept(self)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.operation = read_managed_operation(
                session,
                scope,
                job_id=self.accepted.lifecycle.job_id,
            )
        self.result = child_result(child_context(self.accepted.facts))
        self.node_proof = NodeCredentialProof(self.credential, self.digest)
        self.evidence_proof = NodeCredentialProof(
            self.registration.credential_id,
            self.registration.verifier_digest,
        )

    def begin(self, **changes):
        with admission_fixture.admitted_transaction(self) as (session, scope):
            return begin_model_in_transaction(
                **{
                    "session": session,
                    "scope": scope,
                    "namespace": self.handle,
                    "job_id": self.accepted.lifecycle.job_id,
                    "request": self.result.request_envelope,
                    "registered_current": self.registered,
                    "node_revision": self.node.revision,
                    "node_proof": self.node_proof,
                    "evidence_proof": self.evidence_proof,
                    "retained_authority_id": self.accepted.retained_authority_id,
                    "retained_authority_revision": self.accepted.retained_authority_revision,
                    **changes,
                }
            )

    def finish(self, dispatch, **changes):
        with admission_fixture.admitted_transaction(self) as (session, scope):
            return finish_model_in_transaction(
                **{
                    "session": session,
                    "scope": scope,
                    "namespace": self.handle,
                    "job_id": self.accepted.lifecycle.job_id,
                    "dispatch": dispatch,
                    "result": self.result,
                    "evidence_proof": self.evidence_proof,
                    **changes,
                }
            )

    def test_changed_request_and_foreign_attempt_authority_cannot_close(self):
        dispatch = self.begin()
        changed_request = replace(
            self.result.request_envelope,
            payload={
                **self.result.request_envelope.payload,
                "input": [{"type": "text", "text": "changed request"}],
            },
        )
        with self.assertRaises(ManagedTurnUnavailable):
            self.finish(dispatch, result=replace(self.result, request_envelope=changed_request))
        with self.assertRaises(EnrolledNodeDenied):
            self.finish(
                dispatch,
                evidence_proof=NodeCredentialProof(admission_fixture.identity(), "b" * 64),
            )
        self.assertEqual(self.finish(dispatch).attempt_state, "succeeded")


class SQLiteManagedModelEvidenceTests(ManagedModelEvidenceContract, unittest.TestCase):
    prepare_storage = admission_fixture.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedModelEvidenceTests(ManagedModelEvidenceContract, unittest.TestCase):
    prepare_storage = admission_fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage


class ManagedContextualModelBindingTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace

        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnAttachment,
        )
        from tests.integration.agents.runs.lifecycle.test_origin_executor import (
            ManagedContextualOriginTests,
        )

        ManagedContextualOriginTests.setUp(self)
        selected = AgentSessionTurnAttachment(
            position=1,
            **{
                key: value
                for key, value in self.material.items()
                if key not in {"type", "encoding", "data"}
            },
        )
        self.operation = SimpleNamespace(
            facts=self.facts, turn=SimpleNamespace(attachments=(selected,))
        )
        original = child_result(child_context(self.facts)).request_envelope
        self.envelope = replace(
            original,
            payload={
                **original.payload,
                "input": [{"type": "text", "text": "Read the selected file."}, self.material],
            },
        )
