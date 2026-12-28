from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
from branespace.app.server.application.storage_setup import (
    create_storage_setup_app,
)

ORIGIN = "http://127.0.0.1:39281"
HOST = "127.0.0.1:39281"
PREFIX = "/api/v1/storage-setup"


class _Owner:
    def __init__(self, home, generation_id):
        self.home = home
        self.generation_id = generation_id
        self.inspections = 0
        self.calls = []
        self.closed = False
        self.value = {
            "schema": "branespace.storage_setup.snapshot.v1",
            "generation_id": generation_id,
            "state": "blank",
            "profiles": [
                {
                    "id": "personal-core.v1",
                    "provider_id": "fixture.sqlite",
                    "artifact_digest": "a" * 64,
                    "label": "Personal Core",
                    "engine": "sqlite",
                    "destination_kind": "local-path",
                    "fields": [],
                    "available": True,
                    "unavailable_reason": None,
                    "is_default": True,
                }
            ],
            "intent": None,
            "retained_intents": [],
            "recovery": None,
            "operation": {"state": "idle", "error_code": None},
        }

    def inspect(self):
        self.inspections += 1
        return copy.deepcopy(self.value)

    def dispatch(self, operation, payload):
        self.calls.append(operation)
        return copy.deepcopy(self.value)

    def request_continue(self, payload):
        self.calls.append("continue")
        return {
            "schema": "branespace.storage_setup.continue.v1",
            "generation_id": self.value["generation_id"],
            "state": "personal_handoff_requested",
        }

    def close(self):
        self.closed = True


async def _request(app, path, headers, body=b"{}", *, before_receive=None, fail_send=False):
    messages = []
    receives = 0

    async def receive():
        nonlocal receives
        receives += 1
        if before_receive is not None:
            before_receive()
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.body" and fail_send:
            raise ConnectionResetError("synthetic disconnected browser")
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(key.encode(), value.encode()) for key, value in headers],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 39281),
        },
        receive,
        send,
    )
    return messages, receives


class StorageSetupHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name) / "home"
        self.now = 0.0
        self.authority = StorageSetupAuthority(self.home, ORIGIN, HOST, clock=lambda: self.now)
        self.owner = _Owner(self.home, self.authority.generation_id)
        self.continued = []
        self.app = create_storage_setup_app(
            owner=self.owner,
            authority=self.authority,
            on_continue=lambda: self.continued.append(True),
        )
        self.client = TestClient(self.app, base_url=ORIGIN)

    def grant(self):
        return self.authority.launch_url().split("=", 1)[1]

    def exchange(self):
        response = self.client.post(
            PREFIX + "/authority-handoff",
            headers={"Origin": ORIGIN},
            json={"handoff_code": self.grant()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.token = response.json()["authority_token"]
        self.renewal_token = response.json()["renewal_token"]
        return response

    def headers(self):
        return {"Origin": ORIGIN, "Authorization": f"Bearer {self.token}"}

    def raw_headers(self):
        return [
            ("host", HOST),
            ("origin", ORIGIN),
            ("authorization", f"Bearer {self.token}"),
            ("content-type", "application/json"),
        ]

    def renewal_headers(self):
        return {"Origin": ORIGIN, "Authorization": f"Bearer {self.renewal_token}"}

    def raw_renewal_headers(self):
        return [
            ("host", HOST),
            ("origin", ORIGIN),
            ("authorization", f"Bearer {self.renewal_token}"),
            ("content-type", "application/json"),
        ]

    def test_lost_renewal_reply_retires_both_old_proofs_without_replay(self):
        self.exchange()
        with self.assertRaises(ConnectionResetError):
            asyncio.run(
                _request(
                    self.app,
                    PREFIX + "/authority-renew",
                    self.raw_renewal_headers(),
                    fail_send=True,
                )
            )
        replay = self.client.post(
            PREFIX + "/authority-renew", headers=self.renewal_headers(), json={}
        )
        self.assertEqual(replay.status_code, 401)
        self.assertEqual(
            self.client.post(PREFIX + "/inspect", headers=self.headers(), json={}).status_code, 401
        )
        self.assertEqual(self.owner.inspections, 0)
        self.assertEqual(self.owner.calls, [])

    def test_connection_test_has_closed_credentials_and_no_secret_response(self):
        self.exchange()
        payload = {
            "profile": "personal-core.v1",
            "provider_id": "fixture.remote",
            "artifact_digest": "a" * 64,
            "destination": {"host": "db.test"},
            "passwords": {"runtime": "synthetic-runtime", "operator": "synthetic-operator"},
            "test_id": str(uuid4()),
        }
        for change in (
            {"passwords": {"runtime": "synthetic-runtime"}},
            {"passwords": {"runtime": "x" * 4097, "operator": "synthetic"}},
            {"destination": None},
            {"test_id": "invalid"},
            {"home": "/other"},
        ):
            reply = self.client.post(
                PREFIX + "/test-connection", headers=self.headers(), json={**payload, **change}
            )
            self.assertEqual(reply.status_code, 400)
            self.assertNotIn("synthetic-runtime", reply.text)
        self.assertEqual(self.owner.calls, [])
        reply = self.client.post(PREFIX + "/test-connection", headers=self.headers(), json=payload)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-store")
        self.assertNotIn("synthetic-runtime", reply.text)
        self.assertEqual(self.owner.calls, ["test-connection"])

    def test_expired_grant_and_bounded_handoff_do_not_mint_authority(self):
        grant = self.grant()
        reply = self.client.post(
            PREFIX + "/authority-handoff",
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
            content=b"x" * 4097,
        )
        self.assertEqual(reply.status_code, 413)
        self.now = 60
        reply = self.client.post(
            PREFIX + "/authority-handoff",
            headers={"Origin": ORIGIN},
            json={"handoff_code": grant},
        )
        self.assertEqual(reply.status_code, 401)
        self.assertEqual(self.owner.inspections, 0)

    def test_closed_bounded_requests_and_no_secret_error_or_response_projection(self):
        self.exchange()
        payload = {
            "profile": "personal-core.v1",
            "provider_id": "fixture.sqlite",
            "artifact_digest": "a" * 64,
            "destination": None,
        }
        invalid = [
            b'{"profile":"personal-core.v1",' + json.dumps(payload).encode()[1:],
            json.dumps({**payload, "password": "synthetic-private"}).encode(),
            json.dumps({**payload, "home": "/other"}).encode(),
            b'{"password":"synthetic-private',
            b"\xffsynthetic-private",
        ]
        for raw in invalid:
            reply = self.client.post(
                PREFIX + "/prepare",
                headers={**self.headers(), "Content-Type": "application/json"},
                content=raw,
            )
            self.assertEqual(reply.status_code, 400)
            self.assertNotIn("synthetic-private", reply.text)
            self.assertEqual(reply.headers["cache-control"], "no-store")
        for passwords in (
            {"runtime": "x" * 4097},
            {"runtime": "ž" * 2049},
            {"runtime": "\ud800"},
            {"other": "synthetic"},
        ):
            reply = self.client.post(
                PREFIX + "/create",
                headers={**self.headers(), "Content-Type": "application/json"},
                content=json.dumps(
                    {"intent_id": str(uuid4()), "expected_revision": 1, "passwords": passwords}
                ),
            )
            self.assertEqual(reply.status_code, 400)
        messages, _ = asyncio.run(
            _request(self.app, PREFIX + "/prepare", self.raw_headers(), b"x" * 49_153)
        )
        self.assertEqual(messages[0]["status"], 413)
        self.owner.value["password"] = "synthetic-private"
        reply = self.client.post(PREFIX + "/inspect", headers=self.headers(), json={})
        self.assertEqual(reply.status_code, 503)
        self.assertNotIn("synthetic-private", reply.text)
        self.assertEqual(self.owner.calls, [])

    def test_valid_password_mapping_transfers_to_owner_and_closed_targets_are_strict(self):
        self.exchange()
        target = {"intent_id": str(uuid4()), "expected_revision": 1}
        captured = []

        def dispatch(operation, payload):
            captured.append(payload)
            return self.owner.value

        with patch.object(self.owner, "dispatch", dispatch):
            reply = self.client.post(
                PREFIX + "/create",
                headers=self.headers(),
                json={**target, "passwords": {"runtime": "ž" * 2048}},
            )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(captured[0]["passwords"], {"runtime": "ž" * 2048})
        captured[0].clear()
        for operation, body in (
            ("inspect", {"home": "/other"}),
            ("create", {**target, "expected_revision": True, "passwords": {}}),
            ("reconcile", {**target, "module": "arbitrary"}),
            ("cleanup", {**target, "secret_ref": "os:other"}),
            ("abandon", {**target, "expected_revision": "1"}),
            ("maintain", {"expected_binding_digest": "a" * 64, "sql": "arbitrary"}),
            ("continue", {**target, "expected_binding_digest": "a" * 64}),
        ):
            reply = self.client.post(PREFIX + "/" + operation, headers=self.headers(), json=body)
            self.assertEqual(reply.status_code, 400)
        self.assertEqual(self.owner.calls, [])
