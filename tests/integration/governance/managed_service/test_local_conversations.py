"""Actual protected ASGI boundary with synthetic memory leases and a held sender.

OIDC, remote storage, vault custody and real Engine behavior are exercised by
their separate integration slices. These tests isolate local request ownership.
"""

import asyncio
import threading
import unittest
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx2
from fastapi import FastAPI

from branespace.app.server.features.governance.local_access.conversations import (
    AppManagedConversationEndpoint,
)
from branespace.app.services.agents.runs.managed.custody import LocalOriginCustodyUnavailable
from branespace.app.services.governance.identity.human_sessions import ManagedHumanSessionError
from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialCustodyUnknown,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.managed_conversations.artifact_routes import (
    router as artifact_router,
)
from branespace.surfaces.http.features.governance.managed_conversations.routes import router

_ENDPOINT = "branespace.app.server.features.governance.local_access.conversations"
_SENDER = "branespace.app.services.agents.runs.managed.local_send.send_managed_turn"
_PRIVATE = "private-response-sentinel"


@dataclass(frozen=True)
class _Context:
    context_id: str
    revision: int = 1


@dataclass(frozen=True)
class _Projection:
    value: str

    def model_dump(self, *, mode):
        assert mode == "json"
        return {"value": self.value}


class _MemoryClient:
    def __init__(self):
        self.calls = []
        self.after_work = lambda: None

    async def _answer(self, name, values):
        self.calls.append((name, values))
        self.after_work()
        result = _Projection(_PRIVATE)
        return (result,) if name == "list_conversations" else result

    async def list_conversations(self, **values):
        return await self._answer("list_conversations", values)

    async def create_conversation(self, **values):
        return await self._answer("create_conversation", values)

    async def get_conversation(self, **values):
        return await self._answer("get_conversation", values)

    async def conversation_history(self, **values):
        return await self._answer("conversation_history", values)

    async def rename_conversation(self, **values):
        return await self._answer("rename_conversation", values)

    async def archive_conversation(self, **values):
        return await self._answer("archive_conversation", values)

    async def restore_conversation(self, **values):
        return await self._answer("restore_conversation", values)

    async def delete_conversation(self, **values):
        return await self._answer("delete_conversation", values)

    async def list_conversation_presets(self, **values):
        return await self._answer("list_conversation_presets", values)

    async def inspect_metadata_operation(self, **values):
        return await self._answer("inspect_metadata_operation", values)

    async def import_artifact(self, **values):
        return await self._answer("import_artifact", values)

    async def inspect_artifact_import(self, **values):
        return await self._answer("inspect_artifact_import", values)

    async def artifact_content(self, **values):
        await self._answer("artifact_content", values)
        return _PRIVATE.encode()


class _MemorySessions:
    def __init__(self, context):
        self.context = context
        self.client = _MemoryClient()
        self.lookups = []
        self.revoked = False

    @asynccontextmanager
    async def lease(self, context_id):
        self.lookups.append(context_id)
        if self.revoked or context_id != self.context.context_id:
            raise ManagedHumanSessionError
        captured = self.context
        yield SimpleNamespace(context=captured, client=self.client)
        # Match the real lease's admission and successful-exit checks. Failed
        # operations retain their own unknown/cancellation classification.
        if self.revoked or self.context != captured:
            raise ManagedHumanSessionError


class LocalManagedConversationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.context = _Context(str(uuid4()))
        self.conversation_id, self.operation_id = str(uuid4()), str(uuid4())
        self.sessions = _MemorySessions(self.context)
        self.home = Path("/synthetic-local-boundary")
        self.vault, self.mounted, self.node, self.storage = object(), object(), object(), object()
        self.endpoint = AppManagedConversationEndpoint(
            home=self.home,
            storage_provider=self.storage,
            shell_origin="http://127.0.0.1:5173",
            sessions=self.sessions,
            mounted_runtime=self.mounted,
            plugin_source_roots=(Path("/synthetic-plugins"),),
            vault=self.vault,
        )
        app = FastAPI()
        self.services = HttpServices(
            status_service=None,
            managed_conversation_endpoint=self.endpoint,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="synthetic-local-authority",
                authority_scope="synthetic-test-home",
            ),
        )
        app.state.services = self.services
        app.include_router(router)
        app.include_router(artifact_router)
        self.http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
        )
        self.headers = {
            "Authorization": "Bearer synthetic-local-authority",
            "Origin": "http://127.0.0.1:5173",
        }
        self.base = f"/api/v1/managed/contexts/{self.context.context_id}/conversations"
        self.releases = []
        self.node_reader = patch(
            _ENDPOINT + ".read_active_local_node_binding", return_value=self.node
        )
        self.read_node = self.node_reader.start()
        self.addCleanup(self.node_reader.stop)

    async def asyncTearDown(self):
        for release in self.releases:
            release.set()
        await asyncio.wait_for(self.endpoint.close(), timeout=5)
        await self.http.aclose()

    async def request(self, suffix, body=None, **values):
        response = await self.http.post(
            self.base + suffix,
            json={} if body is None else body,
            headers=self.headers,
            **values,
        )
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        return response

    async def test_private_material_upload_inspection_and_content_use_the_human_lease(self):
        from branespace.app.runtime.managed.material import CONTENT_TYPE, import_envelope

        path = self.base.removesuffix("conversations") + "artifacts"
        upload = await self.http.post(
            path + f"/imports/{self.operation_id}",
            content=import_envelope(b"selected bytes", "selected.bin", None),
            headers={**self.headers, "Content-Type": CONTENT_TYPE},
        )
        self.assertEqual(upload.status_code, 200, upload.text)
        self.assertEqual(
            self.sessions.client.calls[-1],
            (
                "import_artifact",
                {
                    "operation_id": self.operation_id,
                    "content": b"selected bytes",
                    "display_name": "selected.bin",
                    "media_type": "application/octet-stream",
                },
            ),
        )
        inspect = await self.http.post(
            path + f"/imports/{self.operation_id}/inspect", json={}, headers=self.headers
        )
        self.assertEqual(inspect.status_code, 200)
        download = await self.http.post(
            path + f"/{self.conversation_id}/versions/{self.operation_id}/content",
            json={},
            headers=self.headers,
        )
        self.assertEqual((download.status_code, download.content), (200, _PRIVATE.encode()))
        self.assertEqual(download.headers["cache-control"], "no-store")
        self.assertEqual(download.headers["content-type"], "application/octet-stream")
        self.assertEqual(
            [name for name, _ in self.sessions.client.calls],
            ["import_artifact", "inspect_artifact_import", "artifact_content"],
        )

    async def test_private_upload_checks_signin_before_body_and_again_before_forwarding(self):
        from branespace.app.runtime.managed.material import CONTENT_TYPE, import_envelope

        path = self.base.removesuffix("conversations") + f"artifacts/imports/{self.operation_id}"
        self.sessions.revoked = True
        with patch(
            "branespace.surfaces.http.features.governance.managed_conversations.artifact_routes.parse_artifact_import_envelope",
            side_effect=AssertionError("read before authority"),
        ):
            response = await self.http.post(path, content=b"not parsed", headers=self.headers)
        self.assertEqual(response.status_code, 401)
        self.sessions.revoked = False

        async def body():
            self.sessions.revoked = True
            yield import_envelope(b"private", "private.bin", None)

        response = await self.http.post(
            path, content=body(), headers={**self.headers, "Content-Type": CONTENT_TYPE}
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.sessions.client.calls, [])

    async def test_private_content_requires_shell_origin_and_discards_revoked_lease_result(self):
        path = (
            self.base.removesuffix("conversations")
            + f"artifacts/{self.conversation_id}/versions/{self.operation_id}/content"
        )
        for headers in (
            {},
            {"Authorization": self.headers["Authorization"]},
            {**self.headers, "Origin": "https://foreign.invalid"},
            {**self.headers, "Range": "bytes=0-1"},
        ):
            response = await self.http.post(path, json={}, headers=headers)
            self.assertIn(response.status_code, (401, 422))
        self.assertEqual(self.sessions.client.calls, [])
        self.sessions.client.after_work = lambda: setattr(self.sessions, "revoked", True)
        response = await self.http.post(
            path, json={}, headers={**self.headers, "If-None-Match": "cached"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(_PRIVATE, response.text)

    async def test_uncertain_private_upload_never_retries_when_inspected(self):
        from unittest.mock import AsyncMock

        from branespace.app.runtime.managed.client import ManagedClientError
        from branespace.app.runtime.managed.material import CONTENT_TYPE, import_envelope

        path = self.base.removesuffix("conversations") + f"artifacts/imports/{self.operation_id}"
        with patch.object(
            self.sessions.client,
            "import_artifact",
            new_callable=AsyncMock,
            side_effect=ManagedClientError("outcome_unknown"),
        ) as mutation:
            response = await self.http.post(
                path,
                content=import_envelope(b"private", "private.bin", None),
                headers={**self.headers, "Content-Type": CONTENT_TYPE},
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json(), {"detail": "managed_conversation.outcome_unknown"})
            inspected = await self.http.post(path + "/inspect", json={}, headers=self.headers)
            self.assertEqual(inspected.status_code, 200)
            self.assertEqual(mutation.await_count, 1)

    def send_body(self):
        return {
            "operation_id": self.operation_id,
            "preset_id": "preset_" + "a" * 32,
            "preset_revision": "rev_" + "b" * 32,
            "text_blocks": ["A bounded synthetic prompt."],
        }

    def held_sender(self):
        entered, release = threading.Event(), threading.Event()
        self.releases.append(release)
        calls, settled = [], []

        def sender(**values):
            calls.append(values)
            entered.set()
            if not release.wait(timeout=5):
                raise RuntimeError("Synthetic sender was not released.")
            settled.append(values["operation_id"])
            return (
                {"turn_id": self.operation_id, "state": "completed", "value": _PRIVATE},
                SimpleNamespace(custody_id="synthetic-custody", custody_state="settled"),
            )

        return sender, entered, release, calls, settled

    async def test_authority_and_origin_precede_body_and_context_lookup(self):
        headers = list(self.headers.items())
        invalid = (
            [],
            [("Origin", self.headers["Origin"])],
            [("Authorization", self.headers["Authorization"])],
            [("Authorization", "Bearer wrong"), headers[1]],
            [headers[0], ("Origin", "http://127.0.0.1:6666")],
            [headers[0], ("Origin", "https://untrusted.example")],
            [*headers, headers[0]],
            [*headers, headers[1]],
        )
        for selected in invalid:
            with self.subTest(headers=selected):
                consumed = []

                async def body(consumed=consumed):
                    consumed.append(True)
                    yield b"private-invalid-json"

                response = await self.http.post(
                    self.base + "/query",
                    content=body(),
                    headers=[*selected, ("Content-Type", "application/json")],
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers.get("cache-control"), "no-store")
                self.assertEqual(consumed, [])
                self.assertNotIn("private-invalid-json", response.text)
        self.assertEqual(self.sessions.lookups, [])
        self.read_node.assert_not_called()

    async def test_closed_shapes_duplicate_keys_and_byte_bounds_precede_lookup(self):
        invalid = (
            ("/query", {"limit": True}),
            ("/query", {"limit": 0}),
            ("/query", {"limit": 101}),
            ("/query", {"authority": _PRIVATE}),
            ("/create", {"operation_id": "not-a-uuid"}),
            (f"/{self.conversation_id}/inspect", {"extra": _PRIVATE}),
            (f"/{self.conversation_id}/history", {"before_sequence": True}),
            (
                f"/{self.conversation_id}/rename",
                {"operation_id": self.operation_id, "title": "x" * 256},
            ),
            ("/presets/query", {"after_preset_id": "x" * 256}),
        )
        for suffix, value in invalid:
            with self.subTest(suffix=suffix, value=value):
                response = await self.request(suffix, value)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(_PRIVATE, response.text)
        for changed in (
            {"preset_revision": True},
            {"preset_revision": 1},
            {"preset_revision": "1"},
            {"text_blocks": []},
            {"text_blocks": ["x"] * 17},
            {"text_blocks": [" "]},
            {"text_blocks": ["é" * 16385]},
            {"user_id": _PRIVATE},
            {"provider_id": _PRIVATE},
        ):
            with self.subTest(changed=list(changed)):
                response = await self.request(
                    f"/{self.conversation_id}/turns", {**self.send_body(), **changed}
                )
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(_PRIVATE, response.text)
        for content, expected in (
            (b'{"limit":1,"limit":2}', 400),
            (b"{" + b" " * 65536, 413),
        ):
            response = await self.http.post(
                self.base + "/query",
                content=content,
                headers={**self.headers, "Content-Type": "application/json"},
            )
            self.assertEqual(response.status_code, expected)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(self.sessions.lookups, [])

    async def test_extra_selectors_content_type_and_noncanonical_paths_are_denied(self):
        requests = (
            (self.base + "/query?context=another", self.headers),
            (self.base + "/query", {**self.headers, "Idempotency-Key": self.operation_id}),
            (self.base + "/query", {**self.headers, "Content-Type": "text/plain"}),
            (
                self.base.replace(self.context.context_id, self.context.context_id.upper())
                + "/query",
                self.headers,
            ),
            (self.base + "/not-a-uuid/inspect", self.headers),
        )
        for url, headers in requests:
            with self.subTest(url=url, headers=headers):
                response = await self.http.post(url, json={}, headers=headers)
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.sessions.lookups, [])

    async def test_metadata_uses_only_the_explicit_context_and_exact_domain_arguments(self):
        operation = {"operation_id": self.operation_id}
        conversation = {"conversation_id": self.conversation_id}
        cases = (
            (
                "/query",
                {"limit": 3},
                "list_conversations",
                {"limit": 3, "include_archived": False},
            ),
            ("/create", operation, "create_conversation", {"idempotency_key": self.operation_id}),
            (f"/{self.conversation_id}/inspect", {}, "get_conversation", conversation),
            (
                f"/{self.conversation_id}/history",
                {"before_sequence": 20},
                "conversation_history",
                {**conversation, "before_sequence": 20},
            ),
            (
                f"/{self.conversation_id}/rename",
                {**operation, "title": "New title"},
                "rename_conversation",
                {**conversation, "title": "New title", "idempotency_key": self.operation_id},
            ),
            (
                "/presets/query",
                {"limit": 2, "after_preset_id": "previous"},
                "list_conversation_presets",
                {"limit": 2, "after_preset_id": "previous"},
            ),
        )
        for suffix, body, method, expected in cases:
            with self.subTest(method=method):
                response = await self.request(suffix, body)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
                self.assertEqual(self.sessions.client.calls[-1], (method, expected))
        for action in ("archive", "restore", "delete"):
            response = await self.request(f"/{self.conversation_id}/{action}", operation)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                self.sessions.client.calls[-1],
                (action + "_conversation", {**conversation, "idempotency_key": self.operation_id}),
            )
        self.assertEqual(set(self.sessions.lookups), {self.context.context_id})
        before = len(self.sessions.client.calls)
        response = await self.http.post(
            self.base.replace(self.context.context_id, str(uuid4())) + "/query",
            json={},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(len(self.sessions.client.calls), before)
        self.assertNotIn(_PRIVATE, response.text)
        self.read_node.assert_not_called()

    async def test_metadata_receipt_inspection_is_protected_separate_and_revalidates_lease(self):
        path = f"/metadata-operations/{self.operation_id}/inspect"
        body = {"action": "create", "conversation_id": None}
        response = await self.request(path, body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            self.sessions.client.calls[-1],
            (
                "inspect_metadata_operation",
                {"operation_id": self.operation_id, **body},
            ),
        )
        for invalid in (
            {"action": "send", "conversation_id": self.conversation_id},
            {"action": "rename", "conversation_id": None},
            {"action": "create", "conversation_id": self.conversation_id},
            {**body, "principal_id": str(uuid4())},
        ):
            response = await self.request(path, invalid)
            self.assertEqual(response.status_code, 422)
        self.sessions.client.after_work = lambda: setattr(self.sessions, "revoked", True)
        response = await self.request(path, body)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(_PRIVATE, response.text)
        self.read_node.assert_not_called()

    async def test_metadata_inspection_authority_precedes_body_consumption(self):
        consumed = []

        async def body():
            consumed.append(True)
            yield b"invalid private body"

        response = await self.http.post(
            self.base + f"/metadata-operations/{self.operation_id}/inspect",
            content=body(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(consumed, [])
        self.assertEqual(self.sessions.lookups, [])

    async def test_revocation_or_context_revision_change_after_metadata_prevents_disclosure(self):
        for mutation in ("revoked", "revision"):
            with self.subTest(mutation=mutation):
                self.sessions.revoked = False
                self.sessions.context = self.context

                def after_work(mutation=mutation):
                    if mutation == "revoked":
                        self.sessions.revoked = True
                    else:
                        self.sessions.context = replace(self.context, revision=2)

                self.sessions.client.after_work = after_work
                response = await self.request("/query")
                self.assertEqual(response.status_code, 401)
                self.assertNotIn(_PRIVATE, response.text)

    async def test_cancelled_browser_waiter_leaves_owned_sender_running_and_settled(self):
        sender, entered, release, calls, settled = self.held_sender()
        with patch(_SENDER, side_effect=sender):
            pending = asyncio.create_task(
                self.request(f"/{self.conversation_id}/turns", self.send_body())
            )
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertEqual(settled, [])
            busy = await self.request(f"/{self.conversation_id}/turns", self.send_body())
            self.assertEqual(busy.status_code, 409)
            self.assertEqual(busy.json()["detail"], "managed_conversation.busy")
            release.set()
            await asyncio.wait_for(self.endpoint.close(), timeout=3)
        self.assertEqual(settled, [self.operation_id])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["command_origin"], "local.http")
        self.assertEqual(calls[0]["text_blocks"], tuple(self.send_body()["text_blocks"]))
        self.assertIs(calls[0]["context"], self.context)
        self.assertIs(calls[0]["node_binding"], self.node)
        self.assertEqual(calls[0]["idempotency_key"], self.operation_id)
        self.assertEqual(calls[0]["conversation_id"], self.conversation_id)
        self.read_node.assert_called_once_with(
            home=self.home, context=self.context, storage_provider=self.storage
        )
        self.assertEqual(self.endpoint._tasks, set())

    async def test_direct_material_requires_exact_consent_before_scheduling_and_retains_it(self):
        from dataclasses import asdict

        material = {
            "position": 1,
            "artifact_id": str(uuid4()),
            "artifact_version_id": str(uuid4()),
            "content_object_id": "a" * 64,
            "display_name": "private.txt",
            "media_type": "text/plain",
            "size_bytes": 12,
        }
        body = self.send_body() | {
            "attachments": [material],
            "attachment_egress_confirmed": True,
            "attachment_recipient_digest": "sha256:" + "b" * 64,
        }
        sender, entered, release, calls, _settled = self.held_sender()
        with patch(_SENDER, side_effect=sender):
            for bad in (
                {"attachment_egress_confirmed": False},
                {"attachment_recipient_digest": None},
                {"attachment_recipient_digest": "bad"},
                {"attachments": [material, material | {"position": 2}]},
            ):
                response = await self.request(f"/{self.conversation_id}/turns", body | bad)
                self.assertEqual(response.status_code, 422)
            self.assertEqual(calls, [])
            pending = asyncio.create_task(self.request(f"/{self.conversation_id}/turns", body))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            release.set()
            response = await pending
        self.assertEqual(response.status_code, 200)
        self.assertEqual([asdict(item) for item in calls[0]["attachments"]], [material])
        self.assertEqual(
            calls[0]["attachment_recipient_digest"], body["attachment_recipient_digest"]
        )

    async def test_shutdown_drains_sender_and_closes_new_admission(self):
        sender, entered, release, calls, settled = self.held_sender()
        with patch(_SENDER, side_effect=sender):
            pending = asyncio.create_task(
                self.request(f"/{self.conversation_id}/turns", self.send_body())
            )
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            closing = asyncio.create_task(self.endpoint.close())
            await asyncio.sleep(0)
            self.assertFalse(closing.done())
            before = len(self.sessions.lookups)
            response = await self.request("/query")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(len(self.sessions.lookups), before)
            release.set()
            await asyncio.wait_for(closing, timeout=3)
            response = await pending
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["custody_state"], "settled")
        self.assertEqual(settled, [self.operation_id])
        self.assertEqual(len(calls), 1)

    async def test_revocation_during_sender_settles_without_disclosing_output(self):
        sender, entered, release, _, settled = self.held_sender()
        with patch(_SENDER, side_effect=sender):
            pending = asyncio.create_task(
                self.request(f"/{self.conversation_id}/turns", self.send_body())
            )
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            self.sessions.revoked = True
            release.set()
            response = await pending
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "managed_conversation.authentication_required")
        self.assertNotIn(_PRIVATE, response.text)
        self.assertNotIn("synthetic-custody", response.text)
        self.assertEqual(settled, [self.operation_id])

    async def test_expired_human_lease_refuses_only_this_invocation_before_sender_dispatch(self):
        self.sessions.revoked = True
        with patch(_SENDER) as sender:
            response = await self.request(f"/{self.conversation_id}/turns", self.send_body())
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()["detail"],
            "managed_conversation.authentication_required_before_send",
        )
        sender.assert_not_called()
        self.read_node.assert_not_called()
        self.assertNotIn(self.operation_id, response.text)

    async def test_human_failure_raised_by_scheduled_sender_cannot_claim_pre_dispatch_refusal(self):
        with patch(_SENDER, side_effect=ManagedHumanSessionError) as sender:
            response = await self.request(f"/{self.conversation_id}/turns", self.send_body())
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "managed_conversation.authentication_required")
        sender.assert_called_once()

    async def test_uncertain_or_retained_custody_is_not_a_transient_failure(self):
        errors = (
            (TransactionCommitOutcomeUnknownError(_PRIVATE), "outcome_unknown"),
            (NodeCredentialCustodyUnknown(SimpleNamespace(secret_ref=_PRIVATE)), "outcome_unknown"),
            (LocalOriginCustodyUnavailable(_PRIVATE), "inspection_required"),
            (RuntimeError(_PRIVATE), "unavailable"),
        )
        for error, code in errors:
            with self.subTest(code=code), patch(_SENDER, side_effect=error) as sender:
                response = await self.request(f"/{self.conversation_id}/turns", self.send_body())
                self.assertEqual(response.status_code, 503 if code == "unavailable" else 409)
                self.assertEqual(response.json()["detail"], "managed_conversation." + code)
                self.assertNotIn(_PRIVATE, response.text)
                sender.assert_called_once()

    async def test_returned_unknown_survives_signout_during_sender_without_disclosure(self):
        for signed_out in (False, True):
            with self.subTest(signed_out=signed_out):
                self.sessions.revoked = False
                sender, entered, release, calls, _settled = self.held_sender()
                observations = []

                def uncertain_sender(sender=sender, observations=observations, **values):
                    summary, custody = sender(**values)
                    summary["state"] = "outcome_unknown"
                    custody.custody_state = "unresolved"
                    # The actual worker durably records this before returning;
                    # this fixture isolates the subsequent lease/HTTP boundary.
                    observations.append("engine_result")
                    return summary, custody

                with patch(_SENDER, side_effect=uncertain_sender):
                    pending = asyncio.create_task(
                        self.request(f"/{self.conversation_id}/turns", self.send_body())
                    )
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    self.sessions.revoked = signed_out
                    release.set()
                    response = await pending
                self.assertEqual(response.status_code, 409)
                self.assertEqual(
                    response.json(), {"detail": "managed_conversation.outcome_unknown"}
                )
                self.assertNotIn(_PRIVATE, response.text)
                self.assertNotIn(self.operation_id, response.text)
                self.assertNotIn("synthetic-custody", response.text)
                self.assertEqual(observations, ["engine_result"])
                self.assertEqual(len(calls), 1)

    async def test_exact_operation_inspection_after_sign_out_is_content_free_and_protected(self):
        self.sessions.revoked = True
        record = SimpleNamespace(
            custody_id=str(uuid4()),
            revision=2,
            custody_state="unresolved",
            vault_confirmed=False,
            engine_entered=False,
            model_effect_entered=False,
            unknown_phases=("submission",),
            assignment=None,
            preparation=SimpleNamespace(
                context_id=self.context.context_id,
                binding=SimpleNamespace(node_id=str(uuid4()), attempt_id=str(uuid4())),
                secret_ref=_PRIVATE,
            ),
            response=_PRIVATE,
        )
        helper = "branespace.app.services.agents.runs.managed.local_send.inspect_managed_operation"
        suffix = f"/operations/{self.operation_id}/inspect"
        with patch(helper, return_value=record) as inspect:
            denied = await self.http.post(self.base + suffix, json={}, headers={})
            self.assertEqual(denied.status_code, 401)
            inspect.assert_not_called()
            response = await self.request(suffix)
            self.assertEqual(response.status_code, 200)
            inspect.assert_called_once_with(
                home=self.home,
                context_id=self.context.context_id,
                operation_id=self.operation_id,
                storage_provider=self.storage,
            )
            self.assertEqual(
                response.json(),
                {
                    "operation_id": self.operation_id,
                    "custody": {
                        "custody_id": record.custody_id,
                        "revision": 2,
                        "context_id": self.context.context_id,
                        "node_id": record.preparation.binding.node_id,
                        "attempt_id": record.preparation.binding.attempt_id,
                        "custody_state": "unresolved",
                        "vault_confirmed": False,
                        "engine_entered": False,
                        "model_effect_entered": False,
                        "unknown_phases": ["submission"],
                        "turn_id": None,
                    },
                },
            )
            self.assertNotIn(_PRIVATE, response.text)
            inspect.return_value = None
            absent = await self.request(suffix)
            self.assertEqual(absent.json(), {"operation_id": self.operation_id, "custody": None})
        self.assertEqual(self.sessions.lookups, [])
        self.read_node.assert_not_called()

    async def test_maximum_utf8_text_is_forwarded_once_with_canonical_preset_revision(self):
        body = {**self.send_body(), "text_blocks": ["é" * 1024] * 16}
        result = (
            {"turn_id": self.operation_id, "state": "completed"},
            SimpleNamespace(custody_id="synthetic-custody", custody_state="settled"),
        )
        with patch(_SENDER, return_value=result) as sender:
            response = await self.request(f"/{self.conversation_id}/turns", body)
            self.assertEqual(response.status_code, 200)
            sender.assert_called_once()
            self.assertEqual(sender.call_args.kwargs["text_blocks"], tuple(body["text_blocks"]))
            self.assertEqual(sender.call_args.kwargs["preset_revision"], body["preset_revision"])

    async def test_update_hold_retains_a_sender_after_its_browser_disconnects(self):
        sender, entered, release, calls, settled = self.held_sender()
        with patch(_SENDER, side_effect=sender):
            pending = asyncio.create_task(
                self.request(f"/{self.conversation_id}/turns", self.send_body())
            )
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            hold = self.endpoint.pause_for_update()
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertFalse(self.endpoint.update_pause_settled(hold))
            busy = await self.request(f"/{self.conversation_id}/turns", self.send_body())
            self.assertEqual(busy.status_code, 409)
            self.assertEqual(len(calls), 1)
            release.set()
            deadline = asyncio.get_running_loop().time() + 2
            while not self.endpoint.update_pause_settled(hold):
                self.assertLess(asyncio.get_running_loop().time(), deadline)
                await asyncio.sleep(0.005)
            self.assertEqual(settled, [self.operation_id])
            self.endpoint.resume_after_update(hold)
            with self.assertRaises(RuntimeError):
                self.endpoint.update_pause_settled(hold)
            resumed = await self.request(
                f"/{self.conversation_id}/turns",
                {**self.send_body(), "operation_id": str(uuid4())},
            )
            self.assertEqual(resumed.status_code, 200)
            self.assertEqual(len(calls), 2)


class ManagedLeaseUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_update_waits_for_a_live_authenticated_lease(self):
        from branespace.app.services.governance.identity.human_sessions import ManagedHumanSessions

        sessions = ManagedHumanSessions(home=None, storage_provider=object())
        context_id = str(uuid4())
        sessions._sessions[context_id] = SimpleNamespace(
            context=SimpleNamespace(context_id=context_id),
            client=SimpleNamespace(sign_out=lambda: None),
            expiry=None,
        )
        entered, release = asyncio.Event(), asyncio.Event()

        async def validate(session, **kwargs):
            entered.set()
            await release.wait()

        async def read():
            async with sessions.lease(context_id):
                pass

        with patch.object(sessions, "_validate", validate):
            task = asyncio.create_task(read())
            try:
                await asyncio.wait_for(entered.wait(), 1)
                hold = sessions.pause_for_update()
                self.assertFalse(sessions.update_pause_settled(hold))
                release.set()
                await asyncio.wait_for(task, 1)
                self.assertTrue(sessions.update_pause_settled(hold))
                sessions.resume_after_update(hold)
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
                await sessions.close()
