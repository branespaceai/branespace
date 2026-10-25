from __future__ import annotations

import asyncio
import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.app.runtime.storage_setup.profiles import PersonalSetupProfile
from branespace.app.server.application.storage_setup import (
    _ShellProxyTransport,
    create_storage_setup_app,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    generate_local_http_command_authority_token,
)
from branespace.bootstrap.storage.files import read_bindings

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

    def test_proxy_tuple_is_exact_and_rejected_before_handoff_body_consumption(self):
        private_host = "127.0.0.1:39282"
        app = _ShellProxyTransport(self.app, listener_host=private_host, shell_host=HOST)
        valid = [
            ("host", private_host),
            ("origin", ORIGIN),
            ("branespace-shell-host", HOST),
            ("content-type", "application/json"),
        ]
        body = json.dumps({"handoff_code": self.grant()}).encode()
        invalid = (
            [item for item in valid if item[0] != "branespace-shell-host"],
            valid + [("branespace-shell-host", HOST)],
            valid + [("host", private_host)],
            valid + [("origin", ORIGIN)],
            [(name, "127.0.0.1:1" if name == "host" else value) for name, value in valid],
            [
                (name, "127.0.0.1:1" if name == "branespace-shell-host" else value)
                for name, value in valid
            ],
            [
                (name, "https://untrusted.invalid" if name == "origin" else value)
                for name, value in valid
            ],
        )
        for headers in invalid:
            with self.subTest(headers=headers):
                messages, receives = asyncio.run(
                    _request(app, PREFIX + "/authority-handoff", headers, body)
                )
                self.assertEqual(messages[0]["status"], 401)
                self.assertEqual(receives, 0)
                self.assertEqual(self.owner.inspections, 0)
                self.assertIn((b"cache-control", b"no-store"), messages[0]["headers"])
        messages, receives = asyncio.run(_request(app, PREFIX + "/authority-handoff", valid, body))
        self.assertEqual(messages[0]["status"], 200)
        self.assertEqual(receives, 1)
        messages, _ = asyncio.run(_request(app, PREFIX + "/authority-handoff", valid, body))
        self.assertEqual(messages[0]["status"], 401)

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

    def test_handoff_origin_replay_expiry_and_closed_body(self):
        grant = self.grant()
        for body in ({"handoff_code": grant, "home": "/other"}, {"handoff_code": 1}):
            reply = self.client.post(
                PREFIX + "/authority-handoff", headers={"Origin": ORIGIN}, json=body
            )
            self.assertEqual(reply.status_code, 400)
        denied = self.client.post(
            PREFIX + "/authority-handoff",
            headers={"Origin": "http://localhost:39281"},
            json={"handoff_code": grant},
        )
        self.assertEqual(denied.status_code, 401)
        self.exchange()
        replay = self.client.post(
            PREFIX + "/authority-handoff", headers={"Origin": ORIGIN}, json={"handoff_code": grant}
        )
        self.assertEqual(replay.status_code, 401)
        self.now = 900
        self.assertEqual(
            self.client.post(PREFIX + "/inspect", headers=self.headers(), json={}).status_code,
            401,
        )
        self.assertEqual(self.owner.inspections, 0)

    def test_authentication_precedes_any_body_receive_and_owner_access(self):
        self.exchange()
        normal_token = generate_local_http_command_authority_token()
        normal = LocalHttpCommandAuthorityVerifier(
            expected_token=normal_token, authority_scope="local-shell"
        )
        self.assertFalse(normal.verify(authorization_header=f"Bearer {self.token}").allowed)
        variants = [
            [("host", HOST), ("origin", ORIGIN)],
            [("host", HOST), ("origin", ORIGIN), ("authorization", f"Bearer {normal_token}")],
            self.raw_headers() + [("origin", ORIGIN)],
            self.raw_headers() + [("host", HOST)],
            self.raw_headers() + [("authorization", f"Bearer {self.token}")],
            [
                (key, "http://localhost:39281" if key == "origin" else value)
                for key, value in self.raw_headers()
            ],
            [
                (key, "localhost:39281" if key == "host" else value)
                for key, value in self.raw_headers()
            ],
        ]
        for headers in variants:
            for operation in (
                "inspect",
                "prepare",
                "test-connection",
                "create",
                "reconcile",
                "cleanup",
                "abandon",
                "maintain",
                "continue",
            ):
                messages, count = asyncio.run(_request(self.app, PREFIX + "/" + operation, headers))
                self.assertEqual(messages[0]["status"], 401)
                self.assertEqual(count, 0)
        messages, count = asyncio.run(
            _request(self.app, PREFIX + "/authority-handoff", [("host", HOST), ("origin", "null")])
        )
        self.assertEqual(messages[0]["status"], 401)
        self.assertEqual(count, 0)
        self.assertEqual(self.owner.inspections, 0)
        self.assertEqual(self.owner.calls, [])

    def renewal_headers(self):
        return {"Origin": ORIGIN, "Authorization": f"Bearer {self.renewal_token}"}

    def raw_renewal_headers(self):
        return [
            ("host", HOST),
            ("origin", ORIGIN),
            ("authorization", f"Bearer {self.renewal_token}"),
            ("content-type", "application/json"),
        ]

    def test_renewal_after_expiry_rotates_authority_without_owner_work(self):
        original = self.exchange().json()
        self.now = 900
        reply = self.client.post(
            PREFIX + "/authority-renew", headers=self.renewal_headers(), json={}
        )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["cache-control"], "no-store")
        renewed = reply.json()
        self.assertEqual(renewed["schema"], "branespace.storage_setup.authority.v2")
        self.assertEqual(renewed["generation_id"], original["generation_id"])
        self.assertEqual(renewed["renewal_expires_at"], original["renewal_expires_at"])
        self.assertEqual(self.owner.inspections, 0)
        self.assertEqual(self.owner.calls, [])
        replay = self.client.post(
            PREFIX + "/authority-renew", headers=self.renewal_headers(), json={}
        )
        self.assertEqual(replay.status_code, 401)
        self.assertEqual(
            self.client.post(PREFIX + "/inspect", headers=self.headers(), json={}).status_code, 401
        )
        self.token = renewed["authority_token"]
        self.assertEqual(
            self.client.post(PREFIX + "/inspect", headers=self.headers(), json={}).status_code, 200
        )
        self.assertEqual(self.owner.inspections, 1)

    def test_renewal_proof_precedes_body_and_cannot_dispatch_ordinary_setup(self):
        self.exchange()
        valid = self.raw_renewal_headers()
        variants = [
            [("host", HOST), ("origin", ORIGIN)],
            self.raw_headers(),
            valid + [("authorization", f"Bearer {self.renewal_token}")],
            valid + [("origin", ORIGIN)],
            valid + [("host", HOST)],
            [(key, "http://localhost:39281" if key == "origin" else value) for key, value in valid],
            [(key, "localhost:39281" if key == "host" else value) for key, value in valid],
        ]
        for headers in variants:
            messages, count = asyncio.run(_request(self.app, PREFIX + "/authority-renew", headers))
            self.assertEqual(messages[0]["status"], 401)
            self.assertEqual(count, 0)
        for operation in (
            "inspect",
            "prepare",
            "test-connection",
            "create",
            "reconcile",
            "cleanup",
            "abandon",
            "maintain",
            "continue",
        ):
            messages, count = asyncio.run(_request(self.app, PREFIX + "/" + operation, valid))
            self.assertEqual(messages[0]["status"], 401)
            self.assertEqual(count, 0)
        self.assertEqual(self.owner.inspections, 0)
        self.assertEqual(self.owner.calls, [])

    def test_renewal_closed_body_does_not_consume_and_slow_upload_cannot_extend_limit(self):
        self.exchange()
        for body in (b'{"home":"/other"}', b'{"password":"synthetic-private"}', b"null", b"{"):
            messages, count = asyncio.run(
                _request(self.app, PREFIX + "/authority-renew", self.raw_renewal_headers(), body)
            )
            self.assertEqual(messages[0]["status"], 400)
            self.assertEqual(count, 1)
            self.assertNotIn(b"synthetic-private", messages[-1]["body"])
        messages, _ = asyncio.run(
            _request(self.app, PREFIX + "/authority-renew", self.raw_renewal_headers(), b"x" * 4097)
        )
        self.assertEqual(messages[0]["status"], 413)
        self.assertTrue(
            self.authority.authorize_renewal([f"Bearer {self.renewal_token}"], [ORIGIN], [HOST])
        )
        messages, count = asyncio.run(
            _request(
                self.app,
                PREFIX + "/authority-renew",
                self.raw_renewal_headers(),
                before_receive=lambda: setattr(self, "now", 14_400),
            )
        )
        self.assertEqual(count, 1)
        self.assertEqual(messages[0]["status"], 401)
        self.assertEqual(self.owner.inspections, 0)
        self.assertEqual(self.owner.calls, [])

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

    def test_closed_native_owner_refuses_renewal_before_body(self):
        self.exchange()
        self.authority.close()
        messages, count = asyncio.run(
            _request(self.app, PREFIX + "/authority-renew", self.raw_renewal_headers())
        )
        self.assertEqual(messages[0]["status"], 401)
        self.assertEqual(count, 0)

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

    def test_slow_body_cannot_extend_authority_or_dispatch_after_close(self):
        self.exchange()
        messages, count = asyncio.run(
            _request(
                self.app,
                PREFIX + "/inspect",
                self.raw_headers(),
                before_receive=lambda: setattr(self, "now", 900),
            )
        )
        self.assertEqual(count, 1)
        self.assertEqual(messages[0]["status"], 401)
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

    def test_standalone_surface_has_no_normal_routes_registry_or_openapi(self):
        self.exchange()
        for path in (
            "/api/v1/branes",
            "/api/v1/shell/authority-handoff",
            "/api/v1/shell/browser-bindings",
            "/docs",
            "/openapi.json",
        ):
            reply = self.client.post(path, headers=self.headers(), json={})
            self.assertEqual(reply.status_code, 404)
            self.assertEqual(reply.headers["cache-control"], "no-store")
        self.assertFalse(self.home.exists())

    def test_composition_rejects_different_home_or_generation_before_mounting(self):
        for owner in (
            _Owner(self.home / "other", self.authority.generation_id),
            _Owner(self.home, str(uuid4())),
        ):
            with self.assertRaises(ValueError):
                create_storage_setup_app(owner=owner, authority=self.authority)
            self.assertEqual(owner.inspections, 0)
            self.assertEqual(owner.calls, [])

    def test_module_router_keeps_each_apps_owner_and_authority_separate(self):
        self.exchange()
        other_authority = StorageSetupAuthority(self.home / "other", ORIGIN, HOST)
        other_owner = _Owner(other_authority.home, other_authority.generation_id)
        other_app = create_storage_setup_app(owner=other_owner, authority=other_authority)
        with TestClient(other_app, base_url=ORIGIN) as other_client:
            denied = other_client.post(PREFIX + "/inspect", headers=self.headers(), json={})
            self.assertEqual(denied.status_code, 401)
            grant = other_authority.launch_url().split("=", 1)[1]
            reply = other_client.post(
                PREFIX + "/authority-handoff",
                headers={"Origin": ORIGIN},
                json={"handoff_code": grant},
            )
            other_headers = {
                "Origin": ORIGIN,
                "Authorization": "Bearer " + reply.json()["authority_token"],
            }
            reply = other_client.post(PREFIX + "/inspect", headers=other_headers, json={})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.json()["generation_id"], other_authority.generation_id)
            self.assertEqual(self.owner.inspections, 0)
        reply = self.client.post(PREFIX + "/inspect", headers=self.headers(), json={})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()["generation_id"], self.authority.generation_id)
        self.assertEqual(self.owner.inspections, 1)

    def test_continue_only_retires_authority_after_response_body_finishes(self):
        self.exchange()
        target = {"intent_id": str(uuid4()), "expected_revision": 1}
        with self.assertRaises(ConnectionResetError):
            asyncio.run(
                _request(
                    self.app,
                    PREFIX + "/continue",
                    self.raw_headers(),
                    json.dumps(target).encode(),
                    fail_send=True,
                )
            )
        self.assertEqual(self.continued, [])
        self.assertTrue(self.authority.check_transport([ORIGIN], [HOST]))
        reply = self.client.post(
            PREFIX + "/continue", headers=self.headers(), json={"expected_binding_digest": "a" * 64}
        )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(set(reply.json()), {"schema", "generation_id", "state"})
        self.assertEqual(self.continued, [True])
        self.assertEqual(
            self.client.post(
                PREFIX + "/authority-renew", headers=self.renewal_headers(), json={}
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(PREFIX + "/inspect", headers=self.headers(), json={}).status_code, 401
        )


class RealStorageSetupHTTPTests(unittest.TestCase):
    def test_sqlite_dispatch_survives_disconnect_then_reaches_verified_continue(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            authority = StorageSetupAuthority(home, ORIGIN, HOST)
            owner = StorageSetupOwner(home, generation_id=authority.generation_id)
            continued = []
            app = create_storage_setup_app(
                owner=owner, authority=authority, on_continue=lambda: continued.append(True)
            )
            with TestClient(app, base_url=ORIGIN) as client:
                grant = authority.launch_url().split("=", 1)[1]
                reply = client.post(
                    PREFIX + "/authority-handoff",
                    headers={"Origin": ORIGIN},
                    json={"handoff_code": grant},
                )
                self.assertEqual(reply.status_code, 200)
                headers = {
                    "Origin": ORIGIN,
                    "Authorization": "Bearer " + reply.json()["authority_token"],
                }

                def settled():
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        reply = client.post(PREFIX + "/inspect", headers=headers, json={})
                        self.assertEqual(reply.status_code, 200)
                        value = reply.json()
                        if value["operation"]["state"] != "running":
                            return value
                        time.sleep(0.01)
                    self.fail("setup worker did not settle")

                choice = settled()["profiles"][0]
                self.assertEqual(
                    client.post(
                        PREFIX + "/prepare",
                        headers=headers,
                        json={
                            "profile": "personal-core.v1",
                            "provider_id": choice["provider_id"],
                            "artifact_digest": choice["artifact_digest"],
                            "destination": None,
                        },
                    ).status_code,
                    200,
                )
                intent = settled()["intent"]
                entered, release = threading.Event(), threading.Event()
                original = PersonalSetupProfile.initialize

                def delayed(profile, *args, **kwargs):
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("synthetic native worker timeout")
                    return original(profile, *args, **kwargs)

                with patch.object(PersonalSetupProfile, "initialize", delayed):
                    raw_headers = [
                        ("host", HOST),
                        ("origin", ORIGIN),
                        ("authorization", headers["Authorization"]),
                        ("content-type", "application/json"),
                    ]
                    try:
                        with self.assertRaises(ConnectionResetError):
                            asyncio.run(
                                _request(
                                    app,
                                    PREFIX + "/create",
                                    raw_headers,
                                    json.dumps(
                                        {
                                            "intent_id": intent["intent_id"],
                                            "expected_revision": intent["revision"],
                                            "passwords": {},
                                        }
                                    ).encode(),
                                    fail_send=True,
                                )
                            )
                        self.assertTrue(entered.wait(2))
                        running = client.post(PREFIX + "/inspect", headers=headers, json={}).json()
                        self.assertEqual(running["operation"]["state"], "running")
                    finally:
                        release.set()
                    ready = settled()
                self.assertEqual(ready["state"], "personal_ready")
                self.assertEqual(ready["intent"]["state"], "published")
                self.assertIsNotNone(read_bindings(home)[1])
                self.assertTrue((home / "data" / "branespace.sqlite3").is_file())
                target = {
                    "intent_id": ready["intent"]["intent_id"],
                    "expected_revision": ready["intent"]["revision"],
                }
                with self.assertRaises(ConnectionResetError):
                    asyncio.run(
                        _request(
                            app,
                            PREFIX + "/continue",
                            raw_headers,
                            json.dumps(target).encode(),
                            fail_send=True,
                        )
                    )
                self.assertEqual(continued, [])
                self.assertTrue(authority.check_transport([ORIGIN], [HOST]))
                wrong_target = client.post(
                    PREFIX + "/continue",
                    headers=headers,
                    json={**target, "expected_revision": target["expected_revision"] + 1},
                )
                self.assertEqual(wrong_target.status_code, 503)
                self.assertEqual(continued, [])
                # Only a new explicit request for the identical ready target can
                # finish the lost reply; no native operation is replayed.
                reply = client.post(PREFIX + "/continue", headers=headers, json=target)
                self.assertEqual(reply.status_code, 200)
                self.assertEqual(continued, [True])
                self.assertFalse(authority.check_transport([ORIGIN], [HOST]))
