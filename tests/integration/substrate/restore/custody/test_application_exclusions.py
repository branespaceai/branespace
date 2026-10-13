"""Actual captain restore retains permanent deletion through TLS/API/object composition.

Native utilities use the fixture's explicit disposable Docker transport; this
does not qualify production host tools or the Better Auth service.
"""

import os
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.managed_service.configuration import load_service_configuration
from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.agents.runs.managed.turns import node_registry
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.governance.managed_identity import NodeAuthorityScope
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)
from tests.integration.substrate.restore.custody import test_application as fixture


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_CONTAINER"),
    "requires explicit disposable TLS PostgreSQL and its native-utility container",
)
class ManagedRestoreExclusionApplicationTests(unittest.TestCase):
    setUp = fixture.ManagedRestoreApplicationTests.setUp
    initialize = fixture.ManagedRestoreApplicationTests.initialize
    drop_sentinel = fixture.ManagedRestoreApplicationTests.drop_sentinel
    command = fixture.ManagedRestoreApplicationTests.command
    selected = fixture.ManagedRestoreApplicationTests.selected
    writer = fixture.ManagedRestoreApplicationTests.writer
    prepare = fixture.ManagedRestoreApplicationTests.prepare
    apply = fixture.ManagedRestoreApplicationTests.apply

    def create_doomed_input(self):
        self.doomed_content = b"synthetic permanently deleted queued command"
        self.doomed_body = self.objects.put(self.doomed_content)
        selected = self.selected()
        with self.writer() as (session, scope):
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.scope,
                clock=lambda: datetime.now(UTC),
                authority_scope="restore-deletion-rehearsal",
                idempotency_key=str(uuid4()),
            )
            self.doomed = conversation.conversation_id
            authority = NodeAuthorityScope(
                selected.identity.store_id,
                selected.identity.history_id,
                load_service_configuration(self.configuration).issuer.oidc().context_id,
                self.scope,
            )
            node = node_registry(session).enroll(
                authority,
                credential_id=str(uuid4()),
                verifier_digest="a" * 64,
                actor_id="local.node.operator",
                scope=scope,
            )
            record = PendingInput(
                str(uuid4()),
                self.doomed,
                "queue",
                1,
                "pending",
                1,
                self.doomed_body.object_id.value,
                "b" * 64,
            )
            self.input = session.pending_inputs.create(
                record,
                ManagedPendingInputCapture(
                    record.input_id,
                    self.doomed,
                    authority,
                    node.node_id,
                    node.enrollment_event_id,
                ),
                scope=scope,
            )

    @contextmanager
    def api(self):
        selected = self.selected()
        handle = selected.operator_namespace().start_service()
        configuration = load_service_configuration(self.configuration)
        try:
            app = create_managed_asgi_app(
                endpoint=ManagedConversationApplication(
                    storage=selected.runtime_storage(),
                    namespace=handle,
                    authentication=ManagedAccessTokenVerifier(configuration.issuer.oidc()),
                    objects=self.objects,
                ),
                public_origin=configuration.public_origin,
            )
            with TestClient(app, base_url=configuration.public_origin) as client:
                issued = int(time.time())
                headers = {
                    "Authorization": "Bearer "
                    + self.issuer.access_token(
                        changes={"sub": "alice", "iat": issued, "exp": issued + 300}
                    ),
                    "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                    "Branespace-Store": selected.identity.store_id,
                    "Branespace-History": selected.history_binding.admission.history_id,
                }
                yield client, headers
        finally:
            handle.close()

    def test_native_restore_does_not_resurrect_deleted_conversation_or_sole_body(self):
        self.create_doomed_input()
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
        self.assertEqual(backup["object_count"], 2)
        archived_objects = LocalObjectStore(root=self.root / "backup" / "objects")
        self.assertEqual(archived_objects.get(self.doomed_body.object_id), self.doomed_content)
        self.command("resume")
        with self.writer() as (session, scope):
            session.pending_inputs.update(
                replace(self.input.record, revision=2, state="removed"),
                previous=self.input,
                scope=scope,
            )
        path = "/api/managed/v1/conversations/" + self.doomed
        with self.api() as (client, headers):
            archived = client.post(
                path + "/archive",
                headers={**headers, "Idempotency-Key": "archive-doomed"},
                json={},
            )
            self.assertEqual(archived.status_code, 200, archived.text)
            deleted = client.request(
                "DELETE", path, headers={**headers, "Idempotency-Key": "delete-doomed"}, json={}
            )
            self.assertEqual(deleted.status_code, 200, deleted.text)
            self.assertFalse(deleted.json()["content_cleanup_pending"])
            cleanup = client.post(path + "/cleanup", headers=headers, json={})
            self.assertEqual(cleanup.status_code, 200, cleanup.text)
            self.assertFalse(cleanup.json()["content_cleanup_pending"])
        self.assertFalse(self.objects.exists(self.doomed_body.object_id))
        self.command("drain")
        record = self.prepare()
        review = self.command("restore", "inspect", "--intent", record["restore_id"])
        exclusions = [item for item in review["entries"] if item["kind"] == "permanent_deletion"]
        self.assertEqual(len(exclusions), 1)
        self.assertEqual(exclusions[0]["fact"]["deletion"]["conversation_id"], self.doomed)
        # Simulate local loss only after the complete safety archive exists.
        self.assertTrue(self.objects.delete(self.body.object_id))
        self.assertFalse(self.objects.exists(self.body.object_id))
        self.assertEqual(self.apply(record)["phase"], "settled")
        self.assertEqual(self.objects.get(self.body.object_id), self.content)
        self.assertFalse(self.objects.exists(self.doomed_body.object_id))

        self.command("identity", "revoke", "--subject", "alice", "--expected-revision", "1")
        self.command("identity", "activate", "--subject", "alice", "--expected-revision", "2")
        with self.writer() as (session, _scope):
            # The original snapshot graph remains canonical historical data;
            # the new exclusion prevents disclosure without fabricating deletion.
            self.assertIsNotNone(session.branes.get_brane(self.doomed))
            self.assertIsNotNone(session.branes.get_brane(self.input.record.input_id))
        while int(time.time()) <= record["cutover_iat"]:
            time.sleep(0.02)
        with (
            self.api() as (client, headers),
            patch.object(self.objects, "get", side_effect=AssertionError("unexpected object read")),
            patch.object(
                self.objects,
                "inspect_metadata",
                side_effect=AssertionError("unexpected object read"),
            ),
            patch.object(
                self.objects, "get_bounded", side_effect=AssertionError("unexpected object read")
            ),
            patch.object(
                self.objects,
                "inspect_metadata",
                side_effect=AssertionError("unexpected object observation"),
            ),
            patch.object(self.objects, "delete", side_effect=AssertionError("unexpected cleanup")),
        ):
            kept = client.get(
                "/api/managed/v1/conversations/" + self.conversation_id, headers=headers
            )
            self.assertEqual(kept.status_code, 200, kept.text)
            listed = client.get(
                "/api/managed/v1/conversations?include_archived=true", headers=headers
            )
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(
                [item["conversation_id"] for item in listed.json()["conversations"]],
                [self.conversation_id],
            )
            for method, suffix in (
                ("GET", ""),
                ("GET", "/history"),
                ("DELETE", ""),
                ("POST", "/cleanup"),
            ):
                with self.subTest(method=method, suffix=suffix):
                    result = client.request(
                        method,
                        path + suffix,
                        headers={**headers, "Idempotency-Key": "delete-doomed"},
                        **({} if method == "GET" else {"json": {}}),
                    )
                    self.assertEqual(result.status_code, 404, result.text)
                    self.assertEqual(result.json(), {"detail": "not_found"})
        self.assertFalse(self.objects.exists(self.doomed_body.object_id))
        self.assertEqual(self.objects.get(self.body.object_id), self.content)
