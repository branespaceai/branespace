"""Captain native restore retains completed text through current authenticated access.

Execution uses the existing deterministic result fixture and real canonical
acceptance/completion owners. Actual Engine execution is covered by separate R&D tests.
Native utilities use explicit disposable Docker transport, not host-tool proof.
"""

import os
import time
import unittest
from datetime import UTC, datetime
from uuid import uuid4

from branespace.app.runtime.managed_service.configuration import load_service_configuration
from branespace.app.services.agents.runs.managed.operation import (
    MANAGED_MODEL_EVIDENCE_CONTRACT,
    read_managed_operation,
)
from branespace.app.services.agents.runs.managed.turns import node_registry
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialRegistration,
    NodeCredentialTarget,
)
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.lifecycle import test_managed_completion as completion
from tests.integration.substrate.restore.custody import test_application as fixture
from tests.support.agents.runs.bindings import prepared_binding


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"),
    "requires explicit disposable TLS PostgreSQL and its native-utility container",
)
class ManagedRestoreHistoryApplicationTests(unittest.TestCase):
    setUp = fixture.ManagedRestoreApplicationTests.setUp
    initialize = fixture.ManagedRestoreApplicationTests.initialize
    drop_sentinel = fixture.ManagedRestoreApplicationTests.drop_sentinel
    command = fixture.ManagedRestoreApplicationTests.command
    selected = fixture.ManagedRestoreApplicationTests.selected
    writer = fixture.ManagedRestoreApplicationTests.writer
    prepare = fixture.ManagedRestoreApplicationTests.prepare
    apply = fixture.ManagedRestoreApplicationTests.apply
    mount = fixture.ManagedRestoreApplicationTests.mount
    read_private = fixture.ManagedRestoreApplicationTests.read_private
    accept = completion.ManagedCompletionContract.accept
    known_result = completion.ManagedCompletionContract.known_result
    finish = completion.ManagedCompletionContract.finish
    finish_in = completion.ManagedCompletionContract.finish_in

    def complete_turn(self):
        registered = prepared_binding().facts
        preset = self.command(
            "preset",
            "create",
            "--display-name",
            "Retained completed text",
            "--agent-provider-id",
            registered.agent_provider_id,
            "--agent-provider-plugin-id",
            registered.agent_provider_plugin_id,
            "--model-provider-id",
            registered.model_provider_id,
            "--model-provider-plugin-id",
            registered.model_provider_plugin_id,
            "--model-id",
            registered.selected_model_id,
        )
        selected = self.selected()
        configuration = load_service_configuration(self.configuration)
        authority = NodeAuthorityScope(
            selected.identity.store_id,
            selected.identity.history_id,
            configuration.issuer.oidc().context_id,
            self.scope,
        )
        credential, digest = str(uuid4()), "8" * 64
        with self.writer() as (session, scope):
            pending = session.pending_inputs.get(
                self.conversation_id, self.pending.input_id, scope=scope
            )
            session.pending_inputs.update(
                pending.record.advance(state="removed"), previous=pending, scope=scope
            )
            node = node_registry(session).enroll(
                authority,
                credential_id=credential,
                verifier_digest=digest,
                actor_id="local.node.operator",
                scope=scope,
            )
            model = registered.model_authority_scope
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant_in_current_transaction(
                caller_plugin_id=registered.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model.schema_id,
                authority_scope=model.payload,
                authority_scope_digest=model.digest,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.provider = selected.runtime_storage()
        self.handle = selected.operator_namespace().start_service()
        self.addCleanup(self.handle.close)
        operation, attempt, generation = (str(uuid4()) for _ in range(3))
        self.registration = NodeCredentialRegistration(
            str(uuid4()),
            "a" * 64,
            NodeCredentialTarget(
                configuration.public_origin,
                authority,
                "prior_attempt_evidence",
                PriorAttemptBinding(
                    authority,
                    node.node_id,
                    operation,
                    attempt,
                    generation,
                    MANAGED_MODEL_EVIDENCE_CONTRACT,
                ),
            ),
        )
        self.arguments = dict(
            runtime=self.handle,
            app_home=self.home,
            registered=registered,
            authority=authority,
            node_id=node.node_id,
            node_revision=node.revision,
            credential_id=credential,
            credential_digest=digest,
            origin_generation_id=generation,
            operation_id=operation,
            attempt_id=attempt,
            conversation_id=self.conversation_id,
            preset_id=preset["preset"]["preset_id"],
            preset_revision=preset["preset"]["revision"],
            text_blocks=("Synthetic retained prompt",),
            idempotency_key=operation,
            now=datetime.now(UTC),
            evidence_registration=self.registration,
            service_origin=configuration.public_origin,
        )
        self.accepted = self.accept()
        self.completed = self.finish(
            self.accepted, self.known_result(self.accepted), now=datetime.now(UTC)
        )
        self.original_history = authority.history_id
        self.handle.close()

    def test_captain_restore_reconfirmed_owner_reads_completed_turn_http(self):
        self.complete_turn()
        self.command("drain")
        backup = self.command(
            "backup",
            "create",
            "--directory",
            str(self.root / "backup"),
            "--admission-directory",
            str(self.root / "anchor"),
            "--native-tool-directory",
            "/unused-test-transport",
        )
        self.assertEqual(backup["object_count"], 0)
        self.command("resume")
        self.command("identity", "revoke", "--subject", "alice", "--expected-revision", "1")
        self.command("drain")
        record = self.prepare()
        for object_id in (
            self.accepted.turn.submitted_content_object_id,
            self.completed.output_content_object_id,
        ):
            self.assertFalse(self.objects.exists(ObjectId(object_id)))
        self.assertEqual(self.apply(record)["phase"], "settled")
        self.mount()
        cutoff = record["cutover_iat"]
        while int(time.time()) <= cutoff:
            time.sleep(0.02)
        headers = dict(self.read_private(cutoff + 1).request.headers)
        path = "/api/managed/v1/conversations/" + self.conversation_id + "/history"
        denied = self.client.get(path, headers=headers)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.command("identity", "revoke", "--subject", "alice", "--expected-revision", "1")
        self.command("identity", "activate", "--subject", "alice", "--expected-revision", "2")
        response = self.client.get(path, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        turns = response.json()["turns"]
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["turn_id"], self.accepted.turn.turn_id)
        self.assertEqual(turns[0]["submitted_text_blocks"], ["Synthetic retained prompt"])
        self.assertEqual(turns[0]["output_text_blocks"], ["Private completed output"])
        with self.selected().runtime_storage().session() as session, session.transaction() as scope:
            operation = read_managed_operation(
                session, scope, job_id=self.accepted.lifecycle.job_id
            )
            self.assertEqual(operation.origin.history_id, self.original_history)
            self.assertEqual(operation.turn.state, "completed")
            self.assertIsNone(session.turns.active_for_conversation(self.conversation_id))
