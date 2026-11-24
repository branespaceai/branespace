"""Actual connection HTTP mutations and receipts through a required storage port."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.connections.composition import (
    AppConnectionCommand,
    AppConnectionReader,
)
from branespace.app.services.governance.connections import ConnectionCommandOutcomeUnknown
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyOutcomeUnknown,
)
from branespace.app.services.governance.local_access.http_connections import commands
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.substrate.persistence import test_conversation_storage as persistence
from tests.integration.substrate.persistence import test_runtime_storage as runtime
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer synthetic-local-authority"}
BODY = {
    "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
    "display_name": "Local contract proof",
    "settings": {},
    "secret_refs": {"api_key": "env:CONNECTION_CONTRACT_SYNTHETIC"},
}


class SelectedConnectionHttpContract:
    activate = runtime.RuntimeStorageContract.activate

    def arrange(self):
        self.assertTrue(self.activate(OPENAI_PLUGIN_ID, PLUGIN_SOURCE_ROOTS).activated)
        values = dict(
            app_home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.provider,
        )
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=True),
            connection_command=AppConnectionCommand(**values),
            connection_reader=AppConnectionReader(**values),
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def request(self, method, path, key, body=None, client=None):
        return (self.client if client is None else client).request(
            method,
            path,
            headers=AUTHORIZATION | {"Idempotency-Key": key},
            **({"json": body} if body is not None else {}),
        )

    def create(self, key="create", body=None, client=None):
        return self.request(
            "POST", "/api/v1/connections", key, BODY if body is None else body, client
        )

    def records(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.connections.list_records()

    def test_create_update_default_disable_delete_and_reopen(self):
        created = self.create()
        self.assertEqual(created.status_code, 201, created.text)
        connection_id = created.json()["connection"]["connection_id"]
        path = f"/api/v1/connections/{connection_id}"
        body = {key: value for key, value in BODY.items() if key != "connection_type_id"}
        updated = self.request("PUT", path, "update", body | {"display_name": "Updated proof"})
        self.assertEqual(updated.status_code, 200, updated.text)
        default = self.request(
            "PUT",
            "/api/v1/connection-defaults/global",
            "default",
            {
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "connection_id": connection_id,
            },
        )
        self.assertEqual(default.status_code, 200, default.text)
        listed = self.client.get("/api/v1/connections", headers=AUTHORIZATION)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["connections"][0]["display_name"], "Updated proof")
        self.assertTrue(listed.json()["defaults"][0]["available"])
        for method, target, key in (
            ("POST", path + "/disable", "disable"),
            ("DELETE", path, "delete"),
        ):
            response = self.request(method, target, key)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["result_state"], "completed")
        (record,) = self.records()
        self.assertEqual(record.connection_id, connection_id)
        self.assertEqual(record.status.value, "deleted")
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = tuple(
                e
                for e in session.events.list_events()
                if e.event_type.startswith("kernel.connection.")
            )
        self.assertEqual(len(events), 5)

    def test_duplicate_and_changed_shape_do_not_repeat_mutation(self):
        self.assertEqual(self.create().status_code, 201)
        replay = self.create()
        self.assertEqual(replay.json()["result_state"], "duplicate_completed")
        conflict = self.create(body=BODY | {"display_name": "Changed"})
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(len(self.records()), 1)

    def test_concurrent_duplicate_creates_one_record(self):
        def create(_):
            with TestClient(create_asgi_app(services=self.services)) as client:
                return self.create(client=client).json()["result_state"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(create, range(2)))
        self.assertEqual(states.count("completed"), 1)
        self.assertTrue(
            set(states) <= {"completed", "duplicate_completed", "duplicate_in_progress"}
        )
        self.assertEqual(len(self.records()), 1)

    def test_lost_acknowledgement_never_repeats_effect(self):
        for operation, expected_records in (
            ("reserve_command_idempotency", 0),
            ("complete_command_idempotency", 1),
        ):
            original = getattr(commands, operation)

            def lost(_original=original, **kwargs):
                _original(**kwargs)
                raise CommandIdempotencyOutcomeUnknown("synthetic lost acknowledgement")

            with patch.object(commands, operation, side_effect=lost) as injected:
                uncertain = self.create(key=operation)
            self.assertEqual(injected.call_count, 1)
            self.assertEqual(uncertain.status_code, 503, uncertain.text)
            self.assertNotIn("synthetic lost acknowledgement", uncertain.text)
            retry = self.create(key=operation)
            self.assertIn(
                retry.json()["result_state"], ("duplicate_in_progress", "duplicate_completed")
            )
            self.assertEqual(len(self.records()), expected_records)

    def test_unconfirmed_update_stays_pending_even_when_the_settings_were_saved(self):
        created = self.create()
        self.assertEqual(created.status_code, 201)
        path = "/api/v1/connections/" + created.json()["connection"]["connection_id"]
        body = {
            "display_name": "Reviewed account",
            "settings": {},
            "secret_refs": BODY["secret_refs"],
        }
        update = commands.update_connection

        def lose_acknowledgement(**kwargs):
            update(**kwargs)
            raise ConnectionCommandOutcomeUnknown("synthetic lost acknowledgement")

        with patch.object(
            commands, "update_connection", side_effect=lose_acknowledgement
        ) as issued:
            uncertain = self.request("PUT", path, "review", body)
            self.assertEqual(uncertain.status_code, 503)
            self.assertNotIn("synthetic lost acknowledgement", uncertain.text)
            duplicate = self.request("PUT", path, "review", body)
            self.assertEqual(duplicate.json()["result_state"], "duplicate_in_progress")
            issued.assert_called_once()
        self.assertEqual(self.records()[0].display_name, "Reviewed account")

    def test_unauthorized_or_secret_bearing_input_cannot_mutate(self):
        services = replace(
            self.services,
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=False),
        )
        with TestClient(create_asgi_app(services=services)) as client:
            denied = client.post(
                "/api/v1/connections", headers=AUTHORIZATION, content='{"private-sentinel":'
            )
        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertNotIn("private-sentinel", denied.text)
        rejected = self.create(body=BODY | {"settings": {"api_key": "synthetic-raw-secret"}})
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertNotIn("synthetic-raw-secret", rejected.text)
        self.assertEqual(self.records(), ())


class SQLiteSelectedConnectionHttpTests(SelectedConnectionHttpContract, unittest.TestCase):
    def setUp(self):
        runtime.SQLiteRuntimeStorageTests.setUp(self)
        self.arrange()

    reopen = persistence.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedConnectionHttpTests(SelectedConnectionHttpContract, unittest.TestCase):
    def setUp(self):
        persistence.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()

    reopen = persistence.PostgreSQLConversationStorageTests.reopen
