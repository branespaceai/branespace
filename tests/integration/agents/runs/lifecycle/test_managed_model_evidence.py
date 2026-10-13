"""Exact selected-store dispatch/evidence custody, before real origin execution."""

import os
import unittest
from dataclasses import replace

from branespace.app.services.agents.runs.managed.model import (
    begin_model_in_transaction,
    finish_model_in_transaction,
)
from branespace.app.services.agents.runs.managed.operation import read_managed_operation
from branespace.app.services.agents.runs.managed.turns import ManagedTurnUnavailable, node_registry
from branespace.app.services.governance.identity.managed import registry_for_session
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
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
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
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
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

    def test_one_dispatch_and_evidence_survive_membership_revoke_without_new_work(self):
        dispatch = self.begin()
        with self.assertRaises(ManagedTurnUnavailable):
            self.begin()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.begin()
        attempt = self.finish(dispatch)
        self.assertEqual(attempt.attempt_state, "succeeded")
        self.assertGreater(attempt.terminal_event.sequence, dispatch.started_event.sequence)
        with self.assertRaises(ManagedTurnUnavailable):
            self.finish(dispatch)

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

    def test_unknown_observation_remains_when_later_definitive_evidence_arrives(self):
        dispatch = self.begin()
        unknown = self.finish(
            dispatch,
            result=replace(
                self.result,
                invocation_state="outcome_unknown",
                response_envelope=None,
            ),
        )
        self.assertEqual(unknown.attempt_state, "outcome_unknown")
        self.assertIsNone(unknown.terminal_event)
        later = self.finish(dispatch)
        self.assertEqual(later.attempt_state, "succeeded")
        with self.provider.session() as session, session.transactions.transaction() as scope:
            observed = session.events.list_events_by_type(
                event_types=("kernel.agent_run.managed_model_observed",),
            )
            self.assertEqual(len(observed), 1)
            self.assertEqual(observed[0].payload["state"], "outcome_unknown")
            custody = session.enrolled_nodes.get_attempt(
                dispatch.retained_authority_id, scope=scope
            )
            self.assertEqual(custody.custody_state, "unresolved")
            self.assertEqual(session.turns.get(self.accepted.turn.turn_id).state, "running")

    def test_compromise_revokes_intake_but_preserves_attempt_custody(self):
        dispatch = self.begin()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            node_registry(session).revoke_evidence(
                dispatch.retained_authority_id,
                expected_revision=dispatch.retained_authority_revision,
                actor_id="local.node.operator",
                scope=scope,
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.finish(dispatch)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            custody = session.enrolled_nodes.get_attempt(
                dispatch.retained_authority_id, scope=scope
            )
            self.assertEqual(custody.custody_state, "unresolved")
            self.assertEqual(custody.intake_state, "revoked")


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

    def test_service_requires_the_exact_accepted_material_before_model_dispatch(self):
        from branespace.app.services.agents.runs.managed.model import model_context
        from branespace.kernel.domain.models.model_inference_contextual import (
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        )

        self.assertEqual(
            model_context(self.operation, self.envelope).request_schema_id,
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
        )
        for change in (
            {"artifact_id": admission_fixture.identity()},
            {"artifact_version_id": admission_fixture.identity()},
            {"display_name": "unaccepted.txt"},
            {"media_type": "application/octet-stream"},
        ):
            altered = replace(
                self.envelope,
                payload={
                    **self.envelope.payload,
                    "input": [{"type": "text", "text": "Read the file."}, self.material | change],
                },
            )
            with self.subTest(field=next(iter(change))), self.assertRaises(ManagedTurnUnavailable):
                model_context(self.operation, altered)

    def test_contextual_wire_is_explicit_and_rejects_material_byte_substitution(self):
        from branespace.app.services.agents.runs.managed.wire import (
            ManagedWireError,
            decode_request,
            encode_request,
        )

        encoded = encode_request(self.envelope, contextual=True)
        self.assertEqual(decode_request(encoded, contextual=True), self.envelope)
        with self.assertRaises(ManagedWireError):
            decode_request(encoded)
        encoded["payload"]["input"][1]["data"] = "eA=="
        with self.assertRaises(ManagedWireError):
            decode_request(encoded, contextual=True)
