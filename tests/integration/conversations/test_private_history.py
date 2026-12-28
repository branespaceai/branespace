"""Private history over real lifecycle/objects and verified-proof HTTP composition.

OIDC cryptography has separate protocol tests. This fixture supplies an admitted
proof and exercises fresh canonical membership and namespace gates on each read.
"""

import os
import unittest
from dataclasses import replace
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.managed.runtime_contracts import RegisteredManagedContracts
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    preset_snapshot_payload,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)
from tests.integration.agents.runs.lifecycle import test_managed_completion as completion
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission


class PrivateHistoryContract:
    accept = completion.ManagedCompletionContract.accept
    known_result = completion.ManagedCompletionContract.known_result
    finish = completion.ManagedCompletionContract.finish
    finish_in = completion.ManagedCompletionContract.finish_in
    revoke_membership = completion.ManagedCompletionContract.revoke_membership

    def setUp(self):
        admission.ManagedTurnAdmissionContract.setUp(self)
        self.accepted = self.accept()
        self.completed = self.finish(self.accepted, self.known_result(self.accepted))
        self.objects = LocalObjectStore(root=self.home / "objects")
        self.subject = "alice"

        def verify(_authorization):
            return SimpleNamespace(
                context_id=self.key.context_id,
                issuer=self.key.issuer,
                subject=self.subject,
                issued_at=admission.NOW.timestamp() - 1,
                expires_at=admission.NOW.timestamp() + 60,
            )

        self.endpoint = ManagedConversationApplication(
            storage=self.provider,
            namespace=self.handle,
            objects=self.objects,
            authentication=SimpleNamespace(verify=verify),
            clock=admission.NOW.timestamp,
        )
        self.client = TestClient(
            create_managed_asgi_app(
                endpoint=self.endpoint,
                public_origin="http://127.0.0.1",
                allow_insecure_loopback=True,
            ),
            base_url="http://127.0.0.1",
        )
        self.addCleanup(self.client.close)

    def get(self, query="", **headers):
        return self.client.get(
            "/api/managed/v1/conversations/" + self.conversation + "/history" + query,
            headers={
                "Authorization": "Bearer verified-proof-fixture",
                "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                "Branespace-Store": self.handle.stamp.store_id,
                "Branespace-History": self.handle.stamp.history_id,
                **headers,
            },
        )

    def mutate(self, method, suffix="", *, key="delete"):
        return self.client.request(
            method,
            "/api/managed/v1/conversations/" + self.conversation + suffix,
            headers={
                "Authorization": "Bearer verified-proof-fixture",
                "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                "Branespace-Store": self.handle.stamp.store_id,
                "Branespace-History": self.handle.stamp.history_id,
                "Idempotency-Key": key,
            },
            json={},
        )

    def bind_catalog(self):
        # Inert admitted-contract fixture; actual Engine registration has its
        # separate selected-runtime tests. Currentness uses the real event head.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            cursor = session.preparation_changes.read().cursor
        self.endpoint._contracts = RegisteredManagedContracts(
            self.registered,
            RuntimePublicationMetadata(cursor, self.home, self.provider, (), (), (), (), (), ()),
        )

    def catalog(self, query=""):
        return self.client.get(
            "/api/managed/v1/conversation-presets" + query,
            headers={
                "Authorization": "Bearer verified-proof-fixture",
                "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                "Branespace-Store": self.handle.stamp.store_id,
                "Branespace-History": self.handle.stamp.history_id,
            },
        )

    def create_catalog_preset(self, preset_id, document):
        with self.provider.session() as session:
            return (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id=preset_id,
                    document=document,
                    timestamp=admission.STAMP,
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                .record
            )

    def test_catalog_canonical_labels_bounded_filter_and_empty_continuation(self):
        self.bind_catalog()
        first = self.catalog()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(
            first.json(),
            {
                "presets": [
                    {
                        "preset_id": self.preset.preset_id,
                        "revision": self.preset.revision,
                        "display_name": self.preset.document.display_name,
                    }
                ],
                "next_after_preset_id": None,
            },
        )
        incompatible_id = "preset_" + "0" * 32
        self.create_catalog_preset(incompatible_id, replace(self.preset.document, model_id="other"))
        empty = self.catalog("?limit=1")
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(empty.json(), {"presets": [], "next_after_preset_id": incompatible_id})
        next_page = self.catalog("?limit=1&after_preset_id=" + incompatible_id)
        self.assertEqual(next_page.json()["presets"][0]["preset_id"], self.preset.preset_id)
        for query in (
            "?limit=0",
            "?limit=101",
            "?limit=1&limit=2",
            "?after_preset_id=foreign",
            "?principal=other",
        ):
            self.assertEqual(self.catalog(query).status_code, 422)

    def test_catalog_latest_canonical_replace_delete_and_wrong_source(self):
        self.bind_catalog()
        changed = replace(self.preset.document, display_name="Current canonical label")
        with self.provider.session() as session:
            service = AgentRunCompositionPresetService(
                presets=session.presets, events=session.events, transactions=session.transactions
            )
            record = service.replace(
                preset_id=self.preset.preset_id,
                expected_revision=self.preset.revision,
                document=changed,
                timestamp=admission.STAMP,
                command_origin="local.cli",
                actor_id="local.node.operator",
            ).record
        self.assertEqual(self.catalog().json()["presets"][0]["display_name"], changed.display_name)
        with self.provider.session() as session, session.transaction():
            self.assertEqual(
                session.presets.latest_event(record.preset_id).event_type,
                AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            )
            session.events.append(
                event_type=AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                source="foreign-source",
                actor_id="local.node.operator",
                payload=preset_snapshot_payload(record, command_origin="local.cli"),
            )
        self.assertEqual(self.catalog().status_code, 503)
        with self.provider.session() as session:
            AgentRunCompositionPresetService(
                presets=session.presets, events=session.events, transactions=session.transactions
            ).delete(
                preset_id=record.preset_id,
                expected_revision=record.revision,
                timestamp=admission.STAMP,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
        self.assertEqual(self.catalog().json()["presets"], [])

    def test_catalog_requires_membership_namespace_and_current_contracts(self):
        self.assertEqual(self.catalog().status_code, 503)
        self.bind_catalog()
        self.subject = "not-enrolled"
        self.assertEqual(self.catalog().status_code, 403)
        self.subject = "alice"
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"plugin_id": "ai.fixture.plugin"},
            )
        self.assertEqual(self.catalog().status_code, 503)
        self.bind_catalog()
        self.assertEqual(self.catalog().status_code, 200)
        self.namespace.drain()
        self.assertEqual(self.catalog().status_code, 503)

    def test_http_archived_deletion_receipt_and_resumable_service_object_cleanup(self):
        self.assertEqual(self.mutate("DELETE").status_code, 409)
        archived = self.mutate("POST", "/archive", key="archive")
        self.assertEqual(archived.status_code, 200, archived.text)
        headers = dict(archived.request.headers)
        normal = self.client.get("/api/managed/v1/conversations", headers=headers)
        self.assertEqual(normal.json()["conversations"], [])
        archived_list = self.client.get(
            "/api/managed/v1/conversations?include_archived=true", headers=headers
        )
        self.assertEqual(archived_list.status_code, 200, archived_list.text)
        self.assertEqual(
            archived_list.json()["conversations"][0]["conversation_id"], self.conversation
        )
        self.assertTrue(archived_list.json()["conversations"][0]["archived"])
        self.assertEqual(
            self.client.get(
                "/api/managed/v1/conversations?include_archived=1", headers=headers
            ).status_code,
            422,
        )
        with patch.object(
            self.objects, "delete", side_effect=OSError("synthetic cleanup interruption")
        ):
            deleted = self.mutate("DELETE")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(deleted.json()["content_cleanup_pending"])
        self.assertFalse(deleted.json()["duplicate"])
        self.assertEqual(self.get().status_code, 404)
        cleaned = self.mutate("POST", "/cleanup")
        self.assertEqual(cleaned.status_code, 200, cleaned.text)
        self.assertFalse(cleaned.json()["content_cleanup_pending"])
        duplicate = self.mutate("DELETE")
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(self.mutate("DELETE", key="another-delete").status_code, 404)
        self.subject = "not-enrolled"
        with patch.object(self.objects, "delete", side_effect=AssertionError("unadmitted cleanup")):
            self.assertEqual(self.mutate("POST", "/cleanup").status_code, 403)

    def test_completed_text_has_scoped_canonical_read_and_bounded_cursor(self):
        response = self.get()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        value = response.json()
        self.assertFalse(value["truncated"])
        self.assertEqual(
            value["turns"],
            [
                {
                    "turn_id": self.completed.turn_id,
                    "accepted_event_sequence": self.completed.accepted_event_sequence,
                    "state": "completed",
                    "submitted_message_id": self.completed.submitted_message_id,
                    "submitted_text_blocks": ["Synthetic private text"],
                    "output_message_id": self.completed.output_message_id,
                    "output_text_blocks": ["Private completed output"],
                }
            ],
        )
        next_page = self.get("?before_sequence=" + str(value["next_before_sequence"]))
        self.assertEqual(next_page.status_code, 200, next_page.text)
        self.assertEqual(next_page.json()["turns"], [])
        for query in (
            "?before_sequence=0",
            "?before_sequence=-1",
            "?object_id=any",
            "?before_sequence=1&before_sequence=2",
        ):
            self.assertEqual(self.get(query).status_code, 422)

    def test_history_survives_effect_grant_revocation(self):
        # History is private data display, not permission to repeat model egress.
        with self.provider.session() as session, session.transaction():
            session._connection.execute("DELETE FROM scoped_permission_grants")
        self.assertEqual(self.get().status_code, 200)

    def test_changed_object_metadata_rejects_materialized_content(self):
        with self.provider.session(readonly=True) as session:
            content = import_module(type(session.structured_content).__module__)
        read_result = content.structured_content_read_result

        def changed_metadata(request, **facts):
            facts["size_bytes"] += 1
            return read_result(request, **facts)

        # The set reader fetches metadata and bytes together; corrupt that
        # native result before its unchanged integrity validator consumes it.
        with patch.object(
            content, "structured_content_read_result", side_effect=changed_metadata
        ) as read:
            self.assertEqual(self.get().status_code, 503)
        read.assert_called()

    def test_projection_output_substitution_rejected_before_objects(self):
        placeholder = "%s" if hasattr(self.provider, "destination") else "?"
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET output_content_object_id = "
                + placeholder
                + " WHERE turn_id = "
                + placeholder,
                (self.completed.submitted_content_object_id, self.completed.turn_id),
            )
        with patch.object(
            MessageContentReader, "inspect_metadata", side_effect=AssertionError("unproven object")
        ):
            self.assertEqual(self.get().status_code, 503)


class SQLitePrivateHistoryTests(PrivateHistoryContract, unittest.TestCase):
    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPrivateHistoryTests(PrivateHistoryContract, unittest.TestCase):
    prepare_storage = admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


class ContextualPrivateHistoryContract:
    def test_completed_contextual_text_is_readable_without_disclosing_attachment_bytes(self):
        from branespace.app.services.agents.sessions.projections.private_history import (
            read_private_history_in_transaction,
        )

        execution = self.execution_fixture()
        self.addCleanup(execution.doCleanups)
        execution.setUp()
        accepted = execution.accept_contextual()
        result = execution.execute_contextual(accepted)
        self.assertEqual(execution.client.complete(result)["state"], "completed")
        inspect = MessageContentReader.inspect_metadata

        def inspect_message(reader, object_id):
            self.assertNotEqual(str(object_id), execution.attachment.content_object_id)
            return inspect(reader, object_id)

        with (
            execution.provider.session() as session,
            execution.handle.admission(session),
            session.transactions.transaction() as scope,
            patch.object(MessageContentReader, "inspect_metadata", inspect_message),
        ):
            page = read_private_history_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=execution.authority.principal_scope,
                conversation_id=execution.conversation,
                store_id=execution.handle.stamp.store_id,
                history_id=execution.handle.stamp.history_id,
            )
        self.assertEqual(len(page.turns), 1)
        self.assertEqual(page.turns[0].state, "completed")
        self.assertEqual(page.turns[0].submitted_text_blocks, ("Read the selected measurement.",))
        self.assertTrue(page.turns[0].output_text_blocks)
        self.assertFalse(page.truncated)
        self.assertEqual(len(execution.calls.read_text().splitlines()), 1)


class SQLiteContextualPrivateHistoryTests(ContextualPrivateHistoryContract, unittest.TestCase):
    @staticmethod
    def execution_fixture():
        from tests.integration.agents.runs.lifecycle.test_managed_execution_http import (
            SQLiteManagedContextualHttpTests,
        )

        return SQLiteManagedContextualHttpTests()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextualPrivateHistoryTests(ContextualPrivateHistoryContract, unittest.TestCase):
    @staticmethod
    def execution_fixture():
        from tests.integration.agents.runs.lifecycle.test_managed_execution_http import (
            PostgreSQLManagedContextualHttpTests,
        )

        return PostgreSQLManagedContextualHttpTests()
