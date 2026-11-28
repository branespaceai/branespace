"""Read exact local creation evidence after losing the create response."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionOutcomeUnknown
from branespace.data_layer.sqlite.agents.conversation_deletions.store import (
    SQLiteAgentSessionDeletionStore,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.support.agents.runs.session_service import configured_service


class SessionCreationReceiptTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.service, _, _ = configured_service(Path(directory))
        self.addCleanup(self.service.close)
        self.client = self.enterContext(
            TestClient(route_app(AppAgentSessionEndpoint(service=self.service, worker=None)))
        )
        self.receipts = f"{PATH}/creation-receipt"

    def read(self, key):
        response = self.client.get(self.receipts, headers=AUTHORIZATION | {"Idempotency-Key": key})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["session"]

    def create(self, key):
        response = self.client.post(PATH, headers=AUTHORIZATION | {"Idempotency-Key": key}, json={})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["session"]

    def test_concurrent_creators_reconcile_only_their_own_committed_receipts(self):
        self.assertIsNone(self.read("first"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, other = pool.map(self.create, ("first", "other"))
        self.assertNotEqual(first["session_id"], other["session_id"])
        with (
            patch.object(
                self.service, "create_session", side_effect=AssertionError("create called")
            ),
            patch.object(
                SQLiteCommandIdempotencyRegistry,
                "reserve",
                side_effect=AssertionError("command replay"),
            ),
        ):
            self.assertEqual(self.read("first"), first)
            self.assertEqual(self.read("other"), other)
            self.assertIsNone(self.read("missing"))
        self.assertEqual(len(self.service.list_sessions()), 2)

    def test_receipt_is_scoped_by_authority_and_origin_and_expires_without_renewal(self):
        self.create("same-key")
        self.assertIsNone(
            self.service.web_creation_receipt(authority_scope="other", idempotency_key="same-key")
        )
        self.service.create_session(
            command_origin="local.cli",
            authority_scope="test:agent-sessions",
            idempotency_key="cli-only",
        )
        self.assertIsNone(self.read("cli-only"))
        after_expiry = self.service._clock() + timedelta(hours=25)
        with patch.object(self.service, "_clock", return_value=after_expiry):
            self.assertIsNone(self.read("same-key"))
        self.assertEqual(len(self.service.list_sessions()), 2)

    def test_archived_summary_is_current_and_deleted_subject_is_not_disclosed(self):
        created = self.create("subject")
        mutation = dict(
            session_id=created["session_id"],
            command_origin="local.http",
            authority_scope="test:agent-sessions",
        )
        self.service.archive_session(**mutation, idempotency_key="archive")
        archived = self.read("subject")
        self.assertTrue(archived["archived"])
        self.assertEqual(archived["session_id"], created["session_id"])
        self.service.delete_archived_session(**mutation, idempotency_key="delete")
        headers = AUTHORIZATION | {"Idempotency-Key": "subject"}
        deleted = self.client.get(self.receipts, headers=headers)
        self.assertEqual(deleted.status_code, 410, deleted.text)
        self.assertEqual(deleted.json(), {"detail": "conversation_creation_deleted"})
        self.assertEqual(deleted.headers["Cache-Control"], "no-store")
        self.assertIsNone(
            self.service.web_creation_receipt(authority_scope="other", idempotency_key="subject")
        )
        with patch.object(SQLiteAgentSessionDeletionStore, "get_owned", return_value=None):
            self.assertIsNone(self.read("subject"))
        lookup = SQLiteCommandIdempotencyRegistry.get
        with patch.object(
            SQLiteCommandIdempotencyRegistry,
            "get",
            autospec=True,
            side_effect=lambda *args, **kwargs: replace(
                lookup(*args, **kwargs), trace_event_sequence=1234567
            ),
        ):
            self.assertEqual(self.client.get(self.receipts, headers=headers).status_code, 503)
        with patch.object(
            self.service, "_clock", return_value=self.service._clock() + timedelta(days=2)
        ):
            self.assertIsNone(self.read("subject"))

    def test_unverified_digest_or_event_is_an_error_and_receipt_requires_exact_headers(self):
        self.create("proof")
        headers = AUTHORIZATION | {"Idempotency-Key": "proof"}
        lookup = SQLiteCommandIdempotencyRegistry.get
        for changed in (
            {"trace_event_sequence": 1234567},
            {"request_digest": "sha256:" + "0" * 64},
        ):
            with (
                self.subTest(changed=changed),
                patch.object(
                    SQLiteCommandIdempotencyRegistry,
                    "get",
                    autospec=True,
                    side_effect=lambda *a, changes=changed, **kw: replace(
                        lookup(*a, **kw), **changes
                    ),
                ),
            ):
                response = self.client.get(self.receipts, headers=headers)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
        with patch.object(
            self.service,
            "web_creation_receipt",
            side_effect=AgentSessionOutcomeUnknown("private detail"),
        ):
            response = self.client.get(self.receipts, headers=headers)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(
                response.json(), {"detail": "Conversation creation receipt could not be confirmed."}
            )
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        for url, supplied, status in (
            (self.receipts, {}, 401),
            (self.receipts, AUTHORIZATION, 422),
            (self.receipts, [*headers.items(), ("Idempotency-Key", "other")], 422),
            (self.receipts + "?session_id=other", headers, 422),
        ):
            with self.subTest(status=status):
                response = self.client.get(url, headers=supplied)
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
