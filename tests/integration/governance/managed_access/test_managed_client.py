from __future__ import annotations

import asyncio
import json
import socket
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx2

from branespace.app.runtime.managed import issuer_transport
from branespace.app.runtime.managed.client import (
    MANAGED_CONVERSATION_CONTRACT,
    MAX_RESPONSE_BYTES,
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.app.services.governance.managed_access.identity import (
    CompletedOidcLogin,
    VerifiedLoginIdentity,
)
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT as SERVER_CONTRACT,
)

from .issuer_fixture import ProtocolIssuer
from .test_native_tls import _certificate


class ManagedMetadataClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="managed-client-proof-")
        self.addCleanup(self.temporary.cleanup)
        self.certificate, key = _certificate(Path(self.temporary.name))
        self.store, self.history = str(uuid4()), str(uuid4())
        self.principal, self.space = str(uuid4()), str(uuid4())
        self.conversation = {
            "conversation_id": str(uuid4()),
            "created_at": "2026-10-05T12:00:00+00:00",
            "updated_at": "2026-10-05T12:00:00+00:00",
            "title": None,
            "archived": False,
            "revision": 1,
        }
        self.descriptor = {
            "store_id": self.store,
            "history_id": self.history,
            "supported_contracts": [SERVER_CONTRACT],
        }
        self.profile = {
            "store_id": self.store,
            "history_id": self.history,
            "principal_id": self.principal,
            "private_space_id": self.space,
        }
        self.requests = []
        self.post_count = 0
        self.fault = None
        self.reply_override = None
        self.inspection_override = {}
        self.bodies = []
        self.history_page = {
            "conversation_id": self.conversation["conversation_id"],
            "turns": [],
            "truncated": False,
            "next_before_sequence": None,
        }
        self.preset_page = {"presets": [], "next_after_preset_id": None}
        self.response_sent = threading.Event()
        self.mutation_received = threading.Event()
        self.mutation_release = threading.Event()
        self.preflight_received = threading.Event()
        self.preflight_release = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                owner.requests.append(("GET", self.path, dict(self.headers)))
                if self.path.endswith("/deployment"):
                    if owner.fault == "preflight_gate":
                        owner.preflight_received.set()
                        owner.preflight_release.wait(timeout=3)
                    self.reply(owner.descriptor)
                elif self.path.endswith("/profile"):
                    self.reply(owner.profile)
                elif "/conversations?" in self.path:
                    self.reply({"conversations": [owner.conversation]})
                elif "/conversation-presets?" in self.path:
                    self.reply(owner.preset_page)
                elif "/history" in self.path:
                    self.reply(owner.history_page)
                else:
                    self.reply(owner.conversation)

            def do_POST(self):
                owner.requests.append(("POST", self.path, dict(self.headers)))
                owner.post_count += 1
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.bodies.append(body)
                owner.mutation_received.set()
                if owner.fault == "gate":
                    owner.mutation_release.wait(timeout=3)
                if "/metadata-operations/" in self.path:
                    if owner.fault == "inspection_disconnect":
                        self.connection.shutdown(socket.SHUT_RDWR)
                        self.connection.close()
                        return
                    self.reply(
                        {
                            **owner.profile,
                            "contract": SERVER_CONTRACT,
                            "operation_id": self.path.split("/")[-2],
                            "action": body["action"],
                            "conversation_id": body["conversation_id"]
                            or owner.conversation["conversation_id"],
                            "state": "confirmed",
                            **owner.inspection_override,
                        }
                    )
                    return
                if self.path.endswith("/cleanup"):
                    self.reply(
                        {
                            "conversation_id": owner.conversation["conversation_id"],
                            "duplicate": False,
                            "content_cleanup_pending": False,
                        }
                    )
                else:
                    self.reply(
                        {"conversation": owner.conversation, "duplicate": False},
                        status=201 if self.path.endswith("/conversations") else 200,
                    )

            def do_DELETE(self):
                owner.requests.append(("DELETE", self.path, dict(self.headers)))
                owner.post_count += 1
                owner.bodies.append(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                self.reply(
                    {
                        "conversation_id": owner.conversation["conversation_id"],
                        "duplicate": False,
                        "content_cleanup_pending": True,
                    }
                )

            def reply(self, payload, *, status=200):
                protected = not self.path.endswith("/deployment")
                if protected and owner.fault == "disconnect":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                body = json.dumps(payload).encode()
                if protected and owner.reply_override is not None:
                    body = owner.reply_override
                if protected and owner.fault == "redirect":
                    status = 307
                if protected and owner.fault == "workspace_changed":
                    status, body = 409, b'{"detail":"workspace_changed"}'
                if protected and owner.fault == "unavailable":
                    status, body = 503, b'{"detail":"unavailable"}'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if protected and owner.fault == "redirect":
                    self.send_header("Location", "/must-not-follow")
                self.end_headers()
                try:
                    if protected and owner.fault == "drip":
                        for byte in body:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(0.03)
                    else:
                        self.wfile.write(body)
                except OSError, ssl.SSLError:
                    pass
                finally:
                    owner.response_sent.set()

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_args):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        trust.load_cert_chain(str(self.certificate), str(key))
        self.server.socket = trust.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.origin = f"https://127.0.0.1:{self.server.server_port}"
        self.oidc = OidcClientConfiguration(
            context_id="chosen-company",
            issuer="https://id.example.invalid",
            discovery_url="https://id.example.invalid/.well-known/openid-configuration",
            client_id="chosen-native-client",
            redirect_uri="http://127.0.0.1:31337/oidc/callback",
            signing_algorithm="ES256",
            resource="https://workspace.example.invalid",
        )
        self.config = ManagedServiceConfiguration(
            self.origin, self.store, self.history, self.oidc, tls_ca_file=str(self.certificate)
        )
        current = int(time.time())
        self.login = CompletedOidcLogin(
            VerifiedLoginIdentity(
                self.oidc.context_id,
                self.oidc.issuer,
                "case-sensitive-subject",
                current,
                current,
                current + 300,
            ),
            "synthetic-memory-only-access-token",
            current + 300,
        )
        self.client = ManagedMetadataClient(self.config, self.login)

    async def test_material_contract_must_be_advertised_before_authenticated_transmission(self):
        for call in (
            lambda: self.client.import_artifact(
                operation_id=str(uuid4()),
                content=b"private",
                display_name="private.bin",
                media_type=None,
            ),
            lambda: self.client.inspect_artifact_import(operation_id=str(uuid4())),
            lambda: self.client.artifact_content(artifact_id=str(uuid4()), version_id=str(uuid4())),
        ):
            self.requests.clear()
            with self.assertRaises(ManagedClientError) as rejected:
                await call()
            self.assertEqual(rejected.exception.code, "upgrade_required")
            self.assertEqual(len(self.requests), 1)
            self.assertTrue(self.requests[0][1].endswith("/deployment"))
            self.assertNotIn("Authorization", self.requests[0][2])

    async def test_execution_json_budget_remains_independent_of_binary_error_budget(self):
        from pydantic import BaseModel

        class Document(BaseModel):
            value: str

        self.reply_override = json.dumps({"value": "x" * 200_000}).encode()
        result = await self.client._request(
            "GET", "/profile", Document, profile="execution", response_limit=262_144
        )
        self.assertEqual(result.value, "x" * 200_000)
        with self.assertRaises(ManagedClientError) as rejected:
            await self.client._request("GET", "/profile", Document)
        self.assertEqual(rejected.exception.code, "unavailable")

    async def test_invalid_material_never_starts_transport(self):
        for values in (
            {
                "operation_id": "not-a-uuid",
                "content": b"private",
                "display_name": "file",
                "media_type": None,
            },
            {
                "operation_id": str(uuid4()),
                "content": b"x" * (16 * 1024 * 1024 + 1),
                "display_name": "file",
                "media_type": None,
            },
            {
                "operation_id": str(uuid4()),
                "content": b"private",
                "display_name": "../private",
                "media_type": None,
            },
        ):
            with self.assertRaises(ManagedClientError) as rejected:
                await self.client.import_artifact(**values)
            self.assertEqual(rejected.exception.code, "invalid_request")
            self.assertEqual(self.requests, [])

    async def test_metadata_inspection_exact_envelope_and_no_replay(self):
        operation_id = str(uuid4())
        result = await self.client.inspect_metadata_operation(
            operation_id=operation_id,
            action="create",
            conversation_id=None,
        )
        self.assertEqual(
            result.model_dump(),
            {
                "operation_id": operation_id,
                "action": "create",
                "conversation_id": self.conversation["conversation_id"],
                "state": "confirmed",
            },
        )
        self.assertEqual(self.post_count, 1)
        self.assertEqual(self.bodies[-1], {"action": "create", "conversation_id": None})
        self.assertNotIn("Idempotency-Key", self.requests[-1][2])
        self.inspection_override = {"state": "unresolved", "conversation_id": None}
        result = await self.client.inspect_metadata_operation(
            operation_id=operation_id,
            action="create",
            conversation_id=None,
        )
        self.assertEqual(result.state, "unresolved")

    async def test_metadata_inspection_rejects_every_rebound_response_coordinate(self):
        operation_id = str(uuid4())
        for field, value in (
            ("operation_id", str(uuid4())),
            ("action", "delete"),
            ("conversation_id", str(uuid4())),
            ("store_id", str(uuid4())),
            ("history_id", str(uuid4())),
            ("principal_id", str(uuid4())),
            ("private_space_id", str(uuid4())),
            ("contract", "unadmitted.v0"),
            ("state", "not_executed"),
            ("unexpected", True),
        ):
            self.inspection_override = {field: value}
            with self.subTest(field=field), self.assertRaises(ManagedClientError) as raised:
                await self.client.inspect_metadata_operation(
                    operation_id=operation_id,
                    action="rename",
                    conversation_id=self.conversation["conversation_id"],
                )
            self.assertIn(raised.exception.code, {"unavailable", "workspace_changed"})

    async def test_metadata_inspection_disconnect_is_read_failure_without_retry(self):
        self.fault = "inspection_disconnect"
        with self.assertRaises(ManagedClientError) as raised:
            await self.client.inspect_metadata_operation(
                operation_id=str(uuid4()),
                action="create",
                conversation_id=None,
            )
        self.assertEqual(raised.exception.code, "unavailable")
        self.assertEqual(self.post_count, 1)

    async def test_native_metadata_and_deletion_methods_preserve_body_and_target(self):
        conversation = self.conversation["conversation_id"]
        renamed = await self.client.rename_conversation(
            conversation, title="Private", idempotency_key="rename"
        )
        self.assertEqual(renamed.conversation.conversation_id, conversation)
        self.assertEqual(self.bodies[-1], {"title": "Private"})
        await self.client.archive_conversation(conversation, idempotency_key="archive")
        await self.client.restore_conversation(conversation, idempotency_key="restore")
        deleted = await self.client.delete_conversation(conversation, idempotency_key="delete")
        self.assertTrue(deleted.content_cleanup_pending)
        self.assertEqual(self.requests[-1][0], "DELETE")
        self.assertEqual(self.bodies[-1], {})
        cleaned = await self.client.cleanup_conversation(conversation)
        self.assertFalse(cleaned.content_cleanup_pending)
        self.assertNotIn("Idempotency-Key", self.requests[-1][2])

    async def test_archived_list_is_explicit_strict_boolean(self):
        await self.client.list_conversations(include_archived=True)
        self.assertTrue(self.requests[-1][1].endswith("include_archived=true"))
        count = len(self.requests)
        with self.assertRaises(ManagedClientError):
            await self.client.list_conversations(include_archived=1)
        self.assertEqual(len(self.requests), count)

    async def test_native_preset_catalog_bounds_and_empty_continuation(self):
        first = "preset_" + "0" * 32
        second = "preset_" + "1" * 32
        self.preset_page["next_after_preset_id"] = second
        value = await self.client.list_conversation_presets(limit=1, after_preset_id=first)
        self.assertEqual(value.presets, [])
        self.assertEqual(value.next_after_preset_id, second)
        self.assertTrue(self.requests[-1][1].endswith("?limit=1&after_preset_id=" + first))
        self.preset_page["next_after_preset_id"] = first
        with self.assertRaises(ManagedClientError):
            await self.client.list_conversation_presets(after_preset_id=first)
        self.preset_page = {
            "presets": [
                {"preset_id": second, "revision": "rev_" + "2" * 32, "display_name": "Compatible"}
            ],
            "next_after_preset_id": None,
        }
        self.assertEqual(
            (await self.client.list_conversation_presets()).presets[0].display_name, "Compatible"
        )
        self.preset_page["presets"][0]["connection"] = "unexpected-private-field"
        with self.assertRaises(ManagedClientError):
            await self.client.list_conversation_presets()
        count = len(self.requests)
        for kwargs in ({"limit": 101}, {"limit": True}, {"after_preset_id": "foreign"}):
            with self.assertRaises(ManagedClientError):
                await self.client.list_conversation_presets(**kwargs)
        self.assertEqual(len(self.requests), count)

    async def test_native_history_validates_closed_bounds_and_exact_requested_conversation(self):
        conversation = self.conversation["conversation_id"]
        value = await self.client.conversation_history(conversation, before_sequence=50)
        self.assertEqual(value.turns, [])
        self.assertTrue(self.requests[-1][1].endswith("/history?before_sequence=50"))
        self.history_page["conversation_id"] = str(uuid4())
        with self.assertRaises(ManagedClientError) as caught:
            await self.client.conversation_history(conversation)
        self.assertEqual(caught.exception.code, "unavailable")
        self.history_page["conversation_id"] = conversation
        self.history_page["turns"] = [
            {
                "turn_id": str(uuid4()),
                "accepted_event_sequence": 60,
                "state": "completed",
                "submitted_message_id": str(uuid4()),
                "submitted_text_blocks": ["input"],
                "output_message_id": str(uuid4()),
                "output_text_blocks": ["output"],
            }
        ]
        self.history_page["next_before_sequence"] = 60
        with self.assertRaises(ManagedClientError):
            await self.client.conversation_history(conversation, before_sequence=50)
        self.history_page["turns"][0]["output_text_blocks"] = ["x" * 12_001]
        with self.assertRaises(ManagedClientError):
            await self.client.conversation_history(conversation)

    async def test_delete_disconnect_and_wrong_mutation_target_remain_unknown(self):
        conversation = self.conversation["conversation_id"]
        self.fault = "disconnect"
        with self.assertRaises(ManagedClientError) as caught:
            await self.client.delete_conversation(conversation, idempotency_key="delete")
        self.assertEqual(caught.exception.code, "outcome_unknown")
        self.assertEqual(self.post_count, 1)
        self.fault = None
        self.conversation["conversation_id"] = str(uuid4())
        with self.assertRaises(ManagedClientError) as caught:
            await self.client.archive_conversation(conversation, idempotency_key="archive")
        self.assertEqual(caught.exception.code, "outcome_unknown")

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())

    async def test_real_tls_metadata_requests_pin_context_and_keep_discovery_public(self):
        self.assertEqual(MANAGED_CONVERSATION_CONTRACT, SERVER_CONTRACT)
        profile = await self.client.profile()
        self.assertEqual(profile.private_space_id, self.space)
        created = await self.client.create_conversation(idempotency_key="client-proof-operation-1")
        self.assertFalse(created.duplicate)
        self.assertEqual(created.conversation.conversation_id, self.conversation["conversation_id"])
        self.assertEqual(len(await self.client.list_conversations(limit=1)), 1)
        self.assertEqual(
            (await self.client.get_conversation(self.conversation["conversation_id"])).revision, 1
        )
        self.assertEqual(self.post_count, 1)
        for method, path, headers in self.requests:
            if path.endswith("/deployment"):
                self.assertNotIn("Authorization", headers)
            else:
                self.assertEqual(headers["Authorization"], "Bearer " + self.login.access_token)
                self.assertEqual(headers["Branespace-Store"], self.store)
                self.assertEqual(headers["Branespace-History"], self.history)
                self.assertEqual(headers["Branespace-Contract"], SERVER_CONTRACT)
            if method == "POST":
                self.assertEqual(headers["Idempotency-Key"], "client-proof-operation-1")
        self.client.sign_out()
        with self.assertRaises(ManagedClientError) as failure:
            await self.client.profile()
        self.assertEqual(failure.exception.code, "authentication_required")
        self.assertNotIn(self.login.access_token, repr(self.client))

    async def test_wrong_ca_and_hostname_fail_before_bearer_release(self):
        for config in (
            replace(self.config, tls_ca_file=None),
            replace(self.config, service_origin=self.origin.replace("127.0.0.1", "localhost")),
        ):
            with self.subTest(config=config), self.assertRaises(ManagedClientError) as failure:
                await ManagedMetadataClient(config, self.login).profile()
            self.assertEqual(failure.exception.code, "unavailable")
        self.assertEqual(self.requests, [])

    async def test_descriptor_mismatch_or_version_never_adopts_workspace_or_releases_bearer(self):
        for field, value, code in (
            ("store_id", str(uuid4()), "workspace_changed"),
            ("history_id", str(uuid4()), "workspace_changed"),
            ("supported_contracts", ["future-only.v9"], "upgrade_required"),
        ):
            original = self.descriptor[field]
            self.descriptor[field] = value
            with self.subTest(field=field), self.assertRaises(ManagedClientError) as failure:
                await self.client.create_conversation(idempotency_key="client-proof-operation-2")
            self.assertEqual(failure.exception.code, code)
            self.descriptor[field] = original
        self.assertEqual(self.post_count, 0)
        self.assertTrue(all(path.endswith("/deployment") for _, path, _ in self.requests))
        self.assertEqual(self.client.configuration.store_id, self.store)
        self.assertEqual(self.client.configuration.history_id, self.history)

    async def test_changed_workspace_after_preflight_and_mismatched_profile_fail_closed(self):
        self.fault = "workspace_changed"
        with self.assertRaises(ManagedClientError) as failure:
            await self.client.create_conversation(idempotency_key="client-proof-operation-3")
        self.assertEqual(failure.exception.code, "workspace_changed")
        self.fault = None
        self.profile["history_id"] = str(uuid4())
        with self.assertRaises(ManagedClientError) as failure:
            await self.client.profile()
        self.assertEqual(failure.exception.code, "workspace_changed")

    async def test_identity_context_issuer_expiry_and_header_injection_fail_without_network(self):
        for login in (
            replace(
                self.login, identity=replace(self.login.identity, issuer="https://other.invalid")
            ),
            replace(self.login, identity=replace(self.login.identity, context_id="other-company")),
            replace(self.login, access_token_expires_at=0),
            replace(self.login, access_token="x\r\nInjected: header"),
        ):
            with self.subTest(login=login), self.assertRaises(ManagedClientError) as failure:
                ManagedMetadataClient(self.config, login)
            self.assertEqual(failure.exception.code, "authentication_required")
        self.assertEqual(self.requests, [])

    async def test_strict_response_rejects_duplicate_members_coercion_private_details_and_size(
        self,
    ):
        samples = (
            b'{"principal_id":"private-sentinel","principal_id":"again"}',
            json.dumps({**self.profile, "unexpected": "private-sentinel"}).encode(),
            json.dumps({**self.profile, "principal_id": 1}).encode(),
            b"x" * (MAX_RESPONSE_BYTES + 1),
        )
        for sample in samples:
            self.reply_override = sample
            with self.subTest(size=len(sample)), self.assertRaises(ManagedClientError) as failure:
                await self.client.profile()
            self.assertEqual(str(failure.exception), "unavailable")
            self.assertNotIn("private-sentinel", str(failure.exception))
        self.reply_override = None
        self.conversation["archived"] = "false"
        with self.assertRaises(ManagedClientError):
            await self.client.list_conversations()

    async def test_redirect_disconnect_and_server_failure_never_retry_mutation(self):
        for fault in ("redirect", "disconnect", "unavailable"):
            self.fault = fault
            previous = self.post_count
            with self.subTest(fault=fault), self.assertRaises(ManagedClientError) as failure:
                await self.client.create_conversation(idempotency_key="client-proof-no-retry")
            self.assertEqual(failure.exception.code, "outcome_unknown")
            self.assertEqual(self.post_count, previous + 1)
        self.assertFalse(any("must-not-follow" in path for _, path, _ in self.requests))

    async def test_total_deadline_stops_active_body_drip_without_retry(self):
        # Include two real interpreter/TLS starts while leaving enough budget
        # to reach the response drip; a 200ms budget can expire before POST.
        client = ManagedMetadataClient(
            replace(self.config, request_timeout_seconds=0.8), self.login
        )
        self.fault = "drip"
        started = time.monotonic()
        with self.assertRaises(ManagedClientError) as failure:
            await client.create_conversation(idempotency_key="client-proof-deadline")
        self.assertEqual(failure.exception.code, "outcome_unknown")
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(self.post_count, 1)

    async def test_cancellation_after_dispatch_preserves_unknown_outcome_without_retry(self):
        self.fault = "gate"
        operation = asyncio.create_task(
            self.client.create_conversation(idempotency_key="client-proof-cancellation")
        )
        try:
            self.assertTrue(await asyncio.to_thread(self.mutation_received.wait, 2))
            operation.cancel()
            with self.assertRaises(ManagedClientError) as failure:
                await asyncio.wait_for(operation, timeout=1)
            self.assertEqual(failure.exception.code, "outcome_unknown")
            self.assertEqual(self.post_count, 1)
        finally:
            self.mutation_release.set()
        self.assertTrue(await asyncio.to_thread(self.response_sent.wait, 2))
        self.assertEqual(self.post_count, 1)

    async def test_cancellation_before_dispatch_sends_no_mutation_or_bearer(self):
        self.fault = "preflight_gate"
        operation = asyncio.create_task(
            self.client.create_conversation(idempotency_key="client-proof-cancel-preflight")
        )
        try:
            self.assertTrue(await asyncio.to_thread(self.preflight_received.wait, 2))
            operation.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await operation
            self.assertEqual(self.post_count, 0)
            self.assertTrue(all("Authorization" not in headers for _, _, headers in self.requests))
        finally:
            self.preflight_release.set()

    async def test_cancel_during_tls_handshake_closes_socket_and_reaps_worker(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        self.addCleanup(listener.close)
        entered, closed = threading.Event(), threading.Event()

        def hold_handshake():
            peer, _address = listener.accept()
            with peer:
                peer.settimeout(3)
                while peer.recv(8192):
                    entered.set()
                closed.set()

        thread = threading.Thread(target=hold_handshake, daemon=True)
        thread.start()
        children = []
        original = issuer_transport.subprocess.Popen

        def spawn(*args, **kwargs):
            process = original(*args, **kwargs)
            children.append(process)
            return process

        config = replace(
            self.config, service_origin=f"https://127.0.0.1:{listener.getsockname()[1]}"
        )
        with patch.object(issuer_transport.subprocess, "Popen", side_effect=spawn):
            request = asyncio.create_task(ManagedMetadataClient(config).deployment())
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            request.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(request, 2)
        self.assertTrue(await asyncio.to_thread(closed.wait, 1))
        await asyncio.to_thread(thread.join, 1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())
        self.assertTrue(children[0].stdin.closed and children[0].stdout.closed)

    async def test_repeated_cancel_retains_worker_cleanup_and_mutation_unknown(self):
        self.fault = "gate"
        entered, release = threading.Event(), threading.Event()
        children, errors = [], []
        original_close, original_spawn = (
            issuer_transport.BoundedHttpsTransport.close,
            issuer_transport.subprocess.Popen,
        )
        loop = asyncio.get_running_loop()
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, context: errors.append(context))

        def spawn(*args, **kwargs):
            process = original_spawn(*args, **kwargs)
            children.append(process)
            return process

        def close(transport):
            original_close(transport)
            if self.mutation_received.is_set():
                entered.set()
                if not release.wait(3):
                    raise AssertionError("Request cleanup gate was not released.")

        try:
            with (
                patch.object(issuer_transport.subprocess, "Popen", side_effect=spawn),
                patch.object(issuer_transport.BoundedHttpsTransport, "close", close),
            ):
                request = asyncio.create_task(
                    self.client.create_conversation(idempotency_key="cancel-twice")
                )
                try:
                    self.assertTrue(await asyncio.to_thread(self.mutation_received.wait, 2))
                    request.cancel()
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    request.cancel()
                    await asyncio.sleep(0.02)
                    self.assertFalse(request.done())
                finally:
                    release.set()
                    self.mutation_release.set()
                with self.assertRaises(ManagedClientError) as failure:
                    await request
                self.assertEqual(failure.exception.code, "outcome_unknown")
            self.assertEqual(self.post_count, 1)
            self.assertEqual(len(children), 2)
            self.assertTrue(all(child.poll() is not None for child in children))
            self.assertTrue(all(child.stdin.closed and child.stdout.closed for child in children))
            self.assertEqual(errors, [], "Owned worker must not leak shielded-future diagnostics.")
        finally:
            loop.set_exception_handler(previous_handler)

    async def test_saturation_is_unavailable_before_dispatch_and_starts_no_worker(self):
        slots = issuer_transport._REQUEST_SLOTS
        count = issuer_transport.MAX_CONCURRENT_ISSUER_REQUESTS
        for _ in range(count):
            self.assertTrue(slots.acquire(blocking=False))
        try:
            with patch.object(issuer_transport.subprocess, "Popen") as spawn:
                with self.assertRaises(ManagedClientError) as failure:
                    await self.client.create_conversation(idempotency_key="capacity")
                self.assertEqual(failure.exception.code, "unavailable")
                spawn.assert_not_called()
        finally:
            for _ in range(count):
                slots.release()

    async def test_cancelled_queued_mutation_never_dispatches_when_executor_resumes(self):
        await self._queued_mutation_interruption(expires=False)

    async def test_owner_deadline_includes_executor_queue_and_prevents_late_dispatch(self):
        await self._queued_mutation_interruption(expires=True)

    async def _queued_mutation_interruption(self, *, expires):
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1)
        loop.set_default_executor(executor)
        entered, release = threading.Event(), threading.Event()
        occupier = None

        def occupy():
            entered.set()
            release.wait(3)

        class QueuedClient(ManagedMetadataClient):
            async def deployment(inner):
                nonlocal occupier
                result = await super().deployment()
                occupier = loop.run_in_executor(None, occupy)
                while not entered.is_set():
                    await asyncio.sleep(0)
                return result

        client = QueuedClient(replace(self.config, request_timeout_seconds=0.8), self.login)
        operation = asyncio.create_task(client.create_conversation(idempotency_key="queued"))
        try:
            deadline = time.monotonic() + 2
            while not entered.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            self.assertTrue(entered.is_set())
            await asyncio.sleep(0.03)
            self.assertEqual(self.post_count, 0)
            started = time.monotonic()
            if expires:
                with self.assertRaises(ManagedClientError) as failure:
                    await asyncio.wait_for(operation, 1.5)
                self.assertEqual(failure.exception.code, "unavailable")
            else:
                operation.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(operation, 1)
            self.assertLess(time.monotonic() - started, 1.3)
            self.assertFalse(release.is_set())
        finally:
            release.set()
            await asyncio.gather(operation, return_exceptions=True)
            if occupier is not None:
                await occupier
        await loop.run_in_executor(None, lambda: None)
        self.assertEqual(self.post_count, 0)
        self.assertTrue(all("Authorization" not in headers for _, _, headers in self.requests))

    async def test_native_authentication_reuses_existing_listener_and_protocol(self):
        issuer = ProtocolIssuer()
        self.addCleanup(issuer.close)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        oidc = replace(
            self.oidc,
            issuer=issuer.url,
            discovery_url=issuer.url + "/.well-known/openid-configuration",
            client_id=issuer.client_id,
            redirect_uri=f"http://127.0.0.1:{port}/oidc/callback",
            resource=issuer.resource,
            allow_insecure_loopback=True,
        )
        client = ManagedMetadataClient(replace(self.config, oidc=oidc))

        def opener(authorization):
            callback = issuer.callback(authorization)
            with httpx2.Client(trust_env=False, timeout=2) as transport:
                self.assertEqual(transport.get(callback).status_code, 200)
            return True

        await asyncio.to_thread(client.authenticate, opener)
        self.assertEqual((await client.profile()).principal_id, self.principal)
        self.assertEqual(issuer.token_requests, 1)

    async def test_bad_configuration_and_input_are_rejected_before_network(self):
        for values in (
            {"service_origin": "http://127.0.0.1"},
            {"service_origin": "https://u:p@example.invalid"},
            {"service_origin": "https://example.invalid/path"},
            {"service_origin": "https://example.invalid?issuer=untrusted"},
            {"store_id": self.store.upper()},
            {"history_id": "not-a-uuid"},
            {"request_timeout_seconds": float("inf")},
            {"request_timeout_seconds": True},
            {"oidc": replace(self.oidc, resource=None)},
        ):
            with self.subTest(values=values), self.assertRaises(ManagedClientError):
                replace(self.config, **values)
        with self.assertRaises(ManagedClientError):
            await self.client.list_conversations(limit=True)
        with self.assertRaises(ManagedClientError):
            await self.client.get_conversation("../profile")
        with self.assertRaises(ManagedClientError):
            await self.client.create_conversation(idempotency_key="x\nInjected: value")
        self.assertEqual(self.requests, [])
