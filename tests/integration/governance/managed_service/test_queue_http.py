"""Real issuer proof + native queue stores through the closed HTTP surface.

Only runtime publication discovery is substituted with a fixed model contract;
full registered Engine dispatch belongs to the separate execution rehearsal.
"""

import hashlib
import os
import secrets
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.services.agents.runs.managed.contracts import managed_input_operation_id
from branespace.app.services.agents.runs.managed.queue import promote_managed_input_in_transaction
from branespace.app.services.agents.sessions.inputs.managed import ManagedInputApplication
from branespace.app.services.governance.identity.enrolled_nodes import registry_for_session
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.governance.managed_identity import NodeAuthorityScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.governance.managed_access import MANAGED_INPUT_CONTRACT
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from tests.integration.governance.managed_access import test_managed_http as base
from tests.support.agents.runs.bindings import prepared_binding


class QueueHttpContract:
    command = base.ManagedHttpTests.command
    mount = base.ManagedHttpTests.mount
    headers = base.ManagedHttpTests.headers
    create = base.ManagedHttpTests.create

    def setUp(self):
        base.ManagedHttpTests.setUp(self)
        self.facts = prepared_binding().facts
        fixed = patch(
            "branespace.app.services.agents.sessions.inputs.managed.require_managed_runtime_contracts_current",
            return_value=self.facts,
        )
        fixed.start()
        self.addCleanup(fixed.stop)
        promotion = patch(
            "branespace.app.services.agents.runs.managed.queue.require_managed_runtime_contracts_current",
            return_value=self.facts,
        )
        promotion.start()
        self.addCleanup(promotion.stop)
        self.queue = ManagedInputApplication(
            home=self.home,
            storage=self.provider,
            namespace=self.handle,
            authentication=ManagedAccessTokenVerifier(self.configuration),
            contracts=None,
            service_origin="https://service.example.test",
            promote=promote_managed_input_in_transaction,
        )
        app = create_managed_asgi_app(
            endpoint=self.application,
            queue_endpoint=self.queue,
            public_origin="http://127.0.0.1",
            allow_insecure_loopback=True,
        )
        self.client = TestClient(app, base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)
        self.conversation = self.create("alice").json()["conversation"]["conversation_id"]
        self.path = base.PREFIX + "/conversations/" + self.conversation + "/inputs"
        credential, raw = str(uuid4()), secrets.token_urlsafe(32)
        self.node_header = f"Bearer bn1.{credential}.{raw}"
        with (
            self.operator_provider.session() as session,
            session.transactions.transaction() as scope,
        ):
            self.node = registry_for_session(session).enroll(
                NodeAuthorityScope(
                    self.handle.stamp.store_id,
                    self.handle.stamp.history_id,
                    "company",
                    self.memberships["alice"].principal_scope,
                ),
                credential_id=credential,
                verifier_digest=hashlib.sha256(raw.encode()).hexdigest(),
                actor_id=self.operator.principal_id,
                scope=scope,
            )
        with self.operator_provider.session() as session:
            self.preset = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id="preset_" + uuid4().hex,
                    document=AgentRunCompositionPresetDocument(
                        "Managed queue fixture",
                        self.facts.agent_provider_id,
                        self.facts.agent_provider_plugin_id,
                        self.facts.model_provider_id,
                        self.facts.model_provider_plugin_id,
                        self.facts.selected_model_id,
                    ),
                    timestamp=datetime.now(UTC)
                    .isoformat(timespec="milliseconds")
                    .replace("+00:00", "Z"),
                    command_origin="local.cli",
                    actor_id=self.operator.principal_id,
                )
                .record
            )
            model = self.facts.model_authority_scope
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                caller_plugin_id=self.facts.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model.schema_id,
                authority_scope=model.payload,
                authority_scope_digest=model.digest,
                actor_id=self.operator.principal_id,
            )

    def auth(self, subject="alice", *, node=False):
        value = {**self.headers(subject), "Branespace-Contract": MANAGED_INPUT_CONTRACT}
        if node:
            value["Branespace-Node-Authorization"] = self.node_header
        return value

    def enqueue(self, *, input_id=None, text="private queued text", subject="alice"):
        body = {
            "input_id": input_id or str(uuid4()),
            "node_id": self.node.node_id,
            "node_revision": self.node.revision,
            "preset_id": self.preset.preset_id,
            "preset_revision": self.preset.revision,
            "text_blocks": [text],
        }
        response = self.client.post(self.path, headers=self.auth(subject, node=True), json=body)
        return response, body

    def test_command_body_is_database_owned_at_http_boundary(self):
        with patch.object(LocalObjectStore, "put", side_effect=AssertionError("file write")):
            response, body = self.enqueue()
            self.assertEqual(response.status_code, 200, response.text)
            path = self.path + "/" + body["input_id"]
            edit = self.client.post(
                path + "/edit",
                headers=self.auth(),
                json={"expected_revision": 1, "text_blocks": ["Edited database command"]},
            )
            self.assertEqual(edit.status_code, 200, edit.text)
            detail = self.client.get(path, headers=self.auth())
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()["command"]["text_blocks"], ["Edited database command"])

    def test_failed_command_body_publication_does_not_accept_input(self):
        with self.operator_provider.session() as session:
            content_type = type(session.managed_input_content)
        publish = content_type.publish

        def fail(store, **values):
            publish(store, **values)
            raise RuntimeError("Synthetic failure after database body insertion")

        with patch.object(content_type, "publish", fail):
            response, body = self.enqueue()
        self.assertEqual(response.status_code, 503)
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["inputs"], [])
        retry, _ = self.enqueue(input_id=body["input_id"])
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertFalse(retry.json()["duplicate"])

    def test_nul_text_is_rejected_before_native_storage(self):
        rejected, _ = self.enqueue(text="Not portable\0text")
        self.assertEqual(rejected.status_code, 422, rejected.text)
        created, body = self.enqueue()
        self.assertEqual(created.status_code, 200, created.text)
        edited = self.client.post(
            self.path + "/" + body["input_id"] + "/edit",
            headers=self.auth(),
            json={"expected_revision": 1, "text_blocks": ["Also\0invalid"]},
        )
        self.assertEqual(edited.status_code, 422, edited.text)
        detail = self.client.get(self.path + "/" + body["input_id"], headers=self.auth())
        self.assertEqual(detail.json()["command"]["text_blocks"], body["text_blocks"])

    def control(self, revision=0, *, paused=False):
        body = {"expected_revision": revision, "paused": paused}
        if not paused:
            body.update(node_id=self.node.node_id, node_revision=self.node.revision)
        return self.client.post(
            self.path + "/control", headers=self.auth(node=not paused), json=body
        )

    def promotion(self, input_id, *, control_revision, input_revision=1):
        return {
            "expected_revision": input_revision,
            "expected_control_revision": control_revision,
            "node_id": self.node.node_id,
            "node_revision": self.node.revision,
            "origin_generation_id": str(uuid4()),
            "operation_id": managed_input_operation_id(input_id),
            "attempt_id": str(uuid4()),
            "evidence_credential_id": str(uuid4()),
            "evidence_verifier_digest": hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        }

    def promote(self, input_id, *, control_revision):
        return self.client.post(
            self.path + "/" + input_id + "/promote",
            headers=self.auth(node=True),
            json=self.promotion(input_id, control_revision=control_revision),
        )

    def terminal(self, turn_id, state, *, assignment=None):
        """Publish only the real turn-owner boundary needed by queue reconciliation."""
        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_TURN_EVENT_SOURCE,
            AgentSessionTurnState,
            turn_event_payload,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            current = session.turns.get(turn_id)
            output = {"output_message_id": None, "output_content_object_id": None}
            if state == "completed":
                stored = prepare_text_blocks_content(("Synthetic queue fixture output",))
                message = record_message_graph_in_current_transaction(
                    registry=BraneRegistryService(
                        branes=session.branes,
                        relations=session.relations,
                        events=session.events,
                        transactions=session.transactions,
                    ),
                    scope=scope,
                    conversation_id=self.conversation,
                    content=stored,
                    content_store=session.structured_content,
                    actor_id=self.memberships["alice"].principal_scope.principal_id,
                )
                output = {
                    "output_message_id": message.message_id,
                    "output_content_object_id": stored.object_id.value,
                }
            identities = {
                key: getattr(current, key)
                for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id")
            }
            if assignment is not None:
                accepted = session.events.get_event(current.accepted_event_id)
                identities = {
                    "agent_run_invocation_id": accepted.payload["managed"]["operation_id"],
                    **{key: assignment[key] for key in ("job_id", "run_id", "move_id")},
                }
            event = session.events.append(
                event_type="kernel.conversation.turn." + state,
                actor_id=current.selection.agent_provider_plugin_id,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                payload=turn_event_payload(
                    {
                        "turn_id": turn_id,
                        "conversation_id": self.conversation,
                        "previous_revision": current.revision,
                        **identities,
                        **output,
                    }
                ),
            )
            session.turns.mark_terminal(
                turn_id=turn_id,
                expected_revision=current.revision,
                state=AgentSessionTurnState(state),
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code=state,
                reason="Synthetic native turn owner fixture.",
                timestamp=datetime.now(UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z"),
                **identities,
                **output,
            )

    def test_queue_is_private_bounded_metadata_and_exact_detail(self):
        first, body = self.enqueue()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()["duplicate"])
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertTrue(listing.json()["control"]["paused"])
        self.assertNotIn("private queued text", listing.text)
        detail = self.client.get(self.path + "/" + body["input_id"], headers=self.auth())
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["command"]["text_blocks"], body["text_blocks"])
        self.assertEqual(detail.headers["Cache-Control"], "no-store")
        for route in (self.path, self.path + "/" + body["input_id"]):
            foreign = self.client.get(route, headers=self.auth("bob"))
            self.assertEqual(foreign.status_code, 404, foreign.text)
        denied, _ = self.enqueue(subject="bob")
        self.assertEqual(denied.status_code, 404, denied.text)

    def test_enqueue_duplicate_list_and_detail_preserve_one_exact_input(self):
        with self.operator_provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.local_identity.read(), self.operator)
        first, body = self.enqueue()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()["duplicate"])
        duplicate = self.client.post(self.path, headers=self.auth(node=True), json=body)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(duplicate.json()["input"], first.json()["input"])
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual([item["input_id"] for item in listing.json()["inputs"]], [body["input_id"]])
        self.assertNotIn(body["text_blocks"][0], listing.text)
        detail = self.client.get(self.path + "/" + body["input_id"], headers=self.auth())
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["command"]["text_blocks"], body["text_blocks"])

    def test_listing_reconciles_completed_input_and_keeps_actual_surviving_facts(self):
        first, completed = self.enqueue()
        second, surviving = self.enqueue(text="surviving private command")
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(self.control().status_code, 200)
        accepted = self.promote(completed["input_id"], control_revision=1)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        receipt = accepted.json()["accepted"]
        self.terminal(receipt["turn_id"], "completed", assignment=receipt["assignment"])
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertIsNone(listing.json()["active_turn_id"])
        self.assertEqual(
            [(row["input_id"], row["state"], row["revision"]) for row in listing.json()["inputs"]],
            [(surviving["input_id"], "pending", 1)],
        )
        detail = self.client.get(self.path + "/" + completed["input_id"], headers=self.auth())
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["input"]["state"], "completed")
        self.assertEqual(
            detail.json()["input"]["revision"], accepted.json()["input"]["revision"] + 1
        )

    def test_listing_keeps_the_exact_updated_held_revision_after_unknown_turn(self):
        _, body = self.enqueue()
        self.assertEqual(self.control().status_code, 200)
        accepted = self.promote(body["input_id"], control_revision=1)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        receipt = accepted.json()["accepted"]
        self.terminal(receipt["turn_id"], "outcome_unknown", assignment=receipt["assignment"])
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertTrue(listing.json()["control"]["paused"])
        self.assertEqual(
            [(row["input_id"], row["state"], row["revision"]) for row in listing.json()["inputs"]],
            [(body["input_id"], "held", accepted.json()["input"]["revision"] + 1)],
        )

    def test_edit_reorder_idempotent_enqueue_and_exact_revisions(self):
        first, body = self.enqueue()
        second, other = self.enqueue(text="second")
        self.assertEqual(second.status_code, 200, second.text)
        path = self.path + "/" + body["input_id"]
        edited = self.client.post(
            path + "/edit",
            headers=self.auth(),
            json={"expected_revision": 1, "text_blocks": ["edited"]},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        duplicate = self.client.post(self.path, headers=self.auth(node=True), json=body)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(duplicate.json()["input"]["revision"], 2)
        stale = self.client.post(
            path + "/remove", headers=self.auth(), json={"expected_revision": 1}
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        moved = self.client.post(
            path + "/reorder",
            headers=self.auth(),
            json={"expected_revision": 2, "direction": "later"},
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        listing = self.client.get(self.path, headers=self.auth()).json()
        self.assertEqual(
            [item["input_id"] for item in listing["inputs"]], [other["input_id"], body["input_id"]]
        )

    def test_resume_requires_current_node_and_reports_authenticated_enrollment(self):
        self.assertEqual(self.enqueue()[0].status_code, 200)
        missing = self.client.post(
            self.path + "/control",
            headers=self.auth(),
            json={
                "expected_revision": 0,
                "paused": False,
                "node_id": self.node.node_id,
                "node_revision": self.node.revision,
            },
        )
        self.assertEqual(missing.status_code, 401, missing.text)
        resumed = self.control()
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(
            resumed.json()["node"]["enrollment_event_id"], self.node.enrollment_event_id
        )
        self.assertEqual(self.control().status_code, 409)
        self.assertEqual(self.control(1, paused=True).status_code, 200)

    def test_promotion_links_same_native_transaction_and_duplicate_has_no_assignment(self):
        _, body = self.enqueue()
        self.assertEqual(self.control().status_code, 200)
        operation = managed_input_operation_id(body["input_id"])
        promotion = {
            "expected_revision": 1,
            "expected_control_revision": 1,
            "node_id": self.node.node_id,
            "node_revision": self.node.revision,
            "origin_generation_id": str(uuid4()),
            "operation_id": operation,
            "attempt_id": str(uuid4()),
            "evidence_credential_id": str(uuid4()),
            "evidence_verifier_digest": "7" * 64,
        }
        path = self.path + "/" + body["input_id"]
        accepted = self.client.post(path + "/promote", headers=self.auth(node=True), json=promotion)
        self.assertEqual(accepted.status_code, 200, accepted.text)

        self.assertIsNotNone(accepted.json()["accepted"]["assignment"])
        self.assertEqual(accepted.json()["input"]["state"], "running")
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["active_turn_id"], accepted.json()["accepted"]["turn_id"])
        duplicate = self.client.post(
            path + "/promote", headers=self.auth(node=True), json=promotion
        )
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["accepted"]["duplicate"])
        self.assertIsNone(duplicate.json()["accepted"]["assignment"])
        hold = self.client.post(
            path + "/hold",
            headers=self.auth(node=True),
            json={
                "expected_revision": 1,
                "reason": "acceptance_unknown",
                "node_id": self.node.node_id,
                "node_revision": self.node.revision,
            },
        )
        self.assertEqual(hold.status_code, 409, hold.text)

    def test_prepared_hold_pauses_and_can_only_be_removed(self):
        _, body = self.enqueue()
        self.assertEqual(self.control().status_code, 200)
        path = self.path + "/" + body["input_id"]
        held = self.client.post(
            path + "/hold",
            headers=self.auth(node=True),
            json={
                "expected_revision": 1,
                "reason": "prepared_refused",
                "node_id": self.node.node_id,
                "node_revision": self.node.revision,
            },
        )
        self.assertEqual(held.status_code, 200, held.text)
        self.assertTrue(self.client.get(self.path, headers=self.auth()).json()["control"]["paused"])
        self.assertEqual(self.control(2).status_code, 409)
        edit = self.client.post(
            path + "/edit",
            headers=self.auth(),
            json={"expected_revision": 2, "text_blocks": ["retry"]},
        )
        self.assertEqual(edit.status_code, 409, edit.text)
        remove = self.client.post(
            path + "/remove", headers=self.auth(), json={"expected_revision": 2}
        )
        self.assertEqual(remove.status_code, 200, remove.text)

    def test_maximum_content_and_capability_advertisement(self):
        self.assertEqual(self.enqueue(text="x" * 16_384)[0].status_code, 200)
        self.assertEqual(self.enqueue(text="x" * 16_385)[0].status_code, 422)
        deployment = self.client.get(base.PREFIX + "/deployment").json()
        self.assertIn(MANAGED_INPUT_CONTRACT, deployment["supported_contracts"])

    def test_revoked_membership_and_node_never_mutate_captured_intent(self):
        _, body = self.enqueue()
        with (
            self.operator_provider.session() as session,
            session.transactions.transaction() as scope,
        ):
            registry_for_session(session).revoke(
                self.node.node_id,
                expected_revision=self.node.revision,
                actor_id=self.operator.principal_id,
                scope=scope,
            )
        rejected = self.control()
        self.assertEqual(rejected.status_code, 401, rejected.text)
        pending = self.client.get(self.path, headers=self.auth())
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertEqual(pending.json()["control"]["revision"], 0)
        self.command("revoke", "alice", self.memberships["alice"].revision)
        for path in (self.path, self.path + "/" + body["input_id"]):
            denied = self.client.get(path, headers=self.auth())
            self.assertEqual(denied.status_code, 403, denied.text)

    def test_node_header_duplicates_and_foreign_body_fields_are_rejected(self):
        headers = list(self.auth(node=True).items()) + [
            ("Branespace-Node-Authorization", self.node_header)
        ]
        duplicate = self.client.post(self.path, headers=headers, json={})
        self.assertEqual(duplicate.status_code, 401, duplicate.text)
        bad = self.client.post(
            self.path + "/control",
            headers=self.auth(),
            json={"expected_revision": 0, "paused": True, "principal_id": str(uuid4())},
        )
        self.assertEqual(bad.status_code, 422, bad.text)

    def accept_direct(self):
        from branespace.app.services.agents.runs.managed.operation import (
            MANAGED_MODEL_EVIDENCE_CONTRACT,
        )
        from branespace.app.services.agents.runs.managed.turns import (
            accept_managed_turn_in_transaction,
        )
        from branespace.app.services.governance.managed_access.node_credentials import (
            NodeCredentialRegistration,
            NodeCredentialTarget,
            parse_node_bearer,
        )
        from branespace.kernel.domain.governance.managed_identity import PriorAttemptBinding

        operation, attempt, generation = (str(uuid4()) for _ in range(3))
        node_proof = parse_node_bearer((self.node_header,))
        binding = PriorAttemptBinding(
            self.node.authority_scope,
            self.node.node_id,
            operation,
            attempt,
            generation,
            MANAGED_MODEL_EVIDENCE_CONTRACT,
        )
        evidence = NodeCredentialRegistration(
            str(uuid4()),
            "a" * 64,
            NodeCredentialTarget(
                self.queue.service_origin,
                self.node.authority_scope,
                "prior_attempt_evidence",
                binding,
            ),
        )
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            accepted = accept_managed_turn_in_transaction(
                session=session,
                scope=scope,
                runtime=self.handle,
                app_home=self.home,
                registered=self.facts,
                authority=self.node.authority_scope,
                node_id=self.node.node_id,
                node_revision=self.node.revision,
                credential_id=node_proof.credential_id,
                credential_digest=node_proof.presented_digest,
                origin_generation_id=generation,
                operation_id=operation,
                attempt_id=attempt,
                evidence_registration=evidence,
                service_origin=self.queue.service_origin,
                conversation_id=self.conversation,
                preset_id=self.preset.preset_id,
                preset_revision=self.preset.revision,
                text_blocks=("Already accepted direct text",),
                idempotency_key=operation,
                now=datetime.now(UTC),
            )
        return accepted.turn.turn_id

    def test_queue_wait_hint_includes_an_existing_direct_managed_turn(self):
        turn_id = self.accept_direct()
        enqueued, _ = self.enqueue()
        self.assertEqual(enqueued.status_code, 200, enqueued.text)
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["active_turn_id"], turn_id)
        self.assertEqual(listing.json()["inputs"][0]["state"], "pending")

    def _assert_direct_failure_pauses(self, state):
        turn_id = self.accept_direct()
        enqueued, body = self.enqueue()
        self.assertEqual(enqueued.status_code, 200, enqueued.text)
        self.assertEqual(self.control().status_code, 200)
        self.terminal(turn_id, state)
        # No list/reconciliation call may be required to protect actual acceptance.
        denied = self.promote(body["input_id"], control_revision=1)
        self.assertEqual(denied.status_code, 409, denied.text)
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        control = listing.json()["control"]
        self.assertTrue(control["paused"])
        self.assertEqual(listing.json()["inputs"][0]["state"], "pending")
        resumed = self.control(control["revision"])
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["control"]["reviewed_turn_id"], turn_id)
        accepted = self.promote(
            body["input_id"], control_revision=resumed.json()["control"]["revision"]
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        # A later successful turn must not retain an acknowledgement of the old
        # failed turn in a new control event.
        self.terminal(
            accepted.json()["accepted"]["turn_id"],
            "completed",
            assignment=accepted.json()["accepted"]["assignment"],
        )
        paused = self.control(resumed.json()["control"]["revision"], paused=True)
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertIsNone(paused.json()["control"]["reviewed_turn_id"])

    def test_direct_failure_requires_explicit_review_before_next_promotion(self):
        self._assert_direct_failure_pauses("failed")

    def test_direct_unknown_requires_explicit_review_before_next_promotion(self):
        self._assert_direct_failure_pauses("outcome_unknown")

    def test_mixed_origin_tail_does_not_prevent_resuming_exact_head(self):
        first, a = self.enqueue()
        self.assertEqual(first.status_code, 200, first.text)
        node_a, header_a = self.node, self.node_header
        credential, raw = str(uuid4()), secrets.token_urlsafe(32)
        with (
            self.operator_provider.session() as session,
            session.transactions.transaction() as scope,
        ):
            self.node = registry_for_session(session).enroll(
                node_a.authority_scope,
                credential_id=credential,
                verifier_digest=hashlib.sha256(raw.encode()).hexdigest(),
                actor_id=self.operator.principal_id,
                scope=scope,
            )
        self.node_header = f"Bearer bn1.{credential}.{raw}"
        node_b, header_b = self.node, self.node_header
        second, b = self.enqueue(text="Node B's later input")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(self.control().status_code, 409)
        self.node, self.node_header = node_a, header_a
        resumed = self.control()
        self.assertEqual(resumed.status_code, 200, resumed.text)
        accepted = self.promote(a["input_id"], control_revision=1)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.terminal(
            accepted.json()["accepted"]["turn_id"],
            "completed",
            assignment=accepted.json()["accepted"]["assignment"],
        )
        listing = self.client.get(self.path, headers=self.auth())
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual([item["input_id"] for item in listing.json()["inputs"]], [b["input_id"]])
        self.assertEqual(self.promote(b["input_id"], control_revision=1).status_code, 409)
        self.assertEqual(self.control(1).status_code, 409)
        self.node, self.node_header = node_b, header_b
        resumed = self.control(1)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        accepted = self.promote(b["input_id"], control_revision=2)
        self.assertEqual(accepted.status_code, 200, accepted.text)


class SQLiteQueueHttpTests(QueueHttpContract, unittest.TestCase):
    prepare_storage = base.ManagedHttpTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLQueueHttpTests(QueueHttpContract, unittest.TestCase):
    prepare_storage = base.ManagedPostgreSQLHttpTests.prepare_storage
