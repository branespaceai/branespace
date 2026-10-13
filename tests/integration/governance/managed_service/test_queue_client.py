"""Native TLS queue transport against a synthetic, bounded protocol peer."""

import asyncio
import json
import secrets
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from uuid import uuid4

from branespace.app.runtime.managed.client import (
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.runtime.managed.queue import ManagedQueueClient
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.app.services.governance.managed_access.identity import (
    CompletedOidcLogin,
    VerifiedLoginIdentity,
)
from branespace.kernel.ports.governance.managed_access import MANAGED_INPUT_CONTRACT
from tests.integration.governance.managed_access.issuer_fixture import ProtocolIssuer


class QueueClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.peer = ProtocolIssuer(tls=True)
        self.addCleanup(self.peer.close)
        self.store, self.history, self.conversation, self.node, self.enrollment = (
            str(uuid4()) for _ in range(5)
        )
        self.requests, self.node_reads = [], 0
        self.descriptor = {
            "store_id": self.store,
            "history_id": self.history,
            "supported_contracts": ["managed-conversations.v1", MANAGED_INPUT_CONTRACT],
        }
        self.fault = None
        self.entered, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        owner = self
        handler = self.peer.server.RequestHandlerClass

        def get(request):
            owner.requests.append(
                (
                    request.path,
                    request.headers.get("Authorization"),
                    request.headers.get("Branespace-Node-Authorization"),
                )
            )
            request.send_json(owner.descriptor)

        def post(request):
            owner.requests.append(
                (
                    request.path,
                    request.headers.get("Authorization"),
                    request.headers.get("Branespace-Node-Authorization"),
                )
            )
            value = json.loads(request.rfile.read(int(request.headers["Content-Length"])))
            owner.entered.set()
            if owner.fault == "wait":
                owner.release.wait(3)
            response = {
                "input": {
                    "input_id": value["input_id"],
                    "conversation_id": owner.conversation,
                    "revision": 1,
                    "state": "pending",
                    "position": 1,
                    "turn_id": None,
                    "reason": None,
                    "node_id": owner.node,
                    "enrollment_event_id": owner.enrollment,
                },
                "duplicate": False,
            }
            if owner.fault == "wrong_input":
                response["input"]["input_id"] = str(uuid4())
            if owner.fault == "extra":
                response["unbounded"] = "ignored?"
            with suppress(OSError):
                request.send_json(response)

        handler.do_GET, handler.do_POST = get, post
        now = int(time.time())
        oidc = OidcClientConfiguration(
            context_id="queue",
            issuer=self.peer.url,
            discovery_url=self.peer.url + "/.well-known/openid-configuration",
            client_id=self.peer.client_id,
            redirect_uri="http://127.0.0.1:31337/callback",
            signing_algorithm="ES256",
            resource=self.peer.resource,
            tls_ca_file=self.peer.ca_file,
        )
        self.human = ManagedMetadataClient(
            ManagedServiceConfiguration(
                self.peer.url, self.store, self.history, oidc, tls_ca_file=self.peer.ca_file
            ),
            CompletedOidcLogin(
                VerifiedLoginIdentity("queue", self.peer.url, "synthetic", now, now, now + 300),
                secrets.token_urlsafe(32),
                now + 300,
            ),
        )
        self.node_bearer = "Bearer bn1." + str(uuid4()) + "." + secrets.token_urlsafe(32)

        def node_authorization():
            self.node_reads += 1
            self.assertEqual(self.requests[-1][0], "/api/managed/v1/deployment")
            return self.node_bearer

        self.client = ManagedQueueClient(
            self.human, node_authorization=node_authorization, node_id=self.node, node_revision=1
        )

    async def enqueue(self, *, text="private text"):
        return await self.client.enqueue(
            self.conversation,
            input_id=str(uuid4()),
            preset_id="preset_" + "1" * 32,
            preset_revision="rev_" + "2" * 32,
            text_blocks=(text,),
        )

    async def test_preflight_then_distinct_bearers_and_maximum_text(self):
        value = await self.enqueue(text="x" * 16_384)
        self.assertFalse(value.duplicate)
        self.assertEqual(self.node_reads, 1)
        self.assertEqual(self.requests[0][1:], (None, None))
        self.assertIsNotNone(self.requests[1][1])
        self.assertEqual(self.requests[1][2], self.node_bearer)
        self.assertNotEqual(self.requests[1][1], self.requests[1][2])

    async def test_wrong_target_or_missing_contract_releases_neither_bearer(self):
        for changes in (
            {"store_id": str(uuid4())},
            {"supported_contracts": ["managed-conversations.v1"]},
        ):
            original = self.descriptor.copy()
            self.descriptor.update(changes)
            with self.assertRaises(ManagedClientError):
                await self.enqueue()
            self.descriptor = original
        self.assertEqual(self.node_reads, 0)
        self.assertTrue(all(request[1:] == (None, None) for request in self.requests))

    async def test_malformed_or_conflicting_mutation_ack_is_unknown(self):
        for fault in ("wrong_input", "extra"):
            self.fault = fault
            with self.assertRaises(ManagedClientError) as raised:
                await self.enqueue()
            self.assertEqual(raised.exception.code, "outcome_unknown")

    async def test_cancel_after_post_retains_unknown_and_does_not_retry(self):
        self.fault = "wait"
        task = asyncio.create_task(self.enqueue())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        task.cancel()
        with self.assertRaises(ManagedClientError) as raised:
            await task
        self.assertEqual(raised.exception.code, "outcome_unknown")
        self.release.set()
        self.assertEqual(sum(path.endswith("/inputs") for path, _, _ in self.requests), 1)

    def blocked_node_supplier(self):
        def supply():
            self.entered.set()
            self.release.wait(3)
            return self.node_bearer

        self.client._node_authorization = supply

    async def test_cancel_during_local_vault_read_keeps_ownership_and_never_posts(self):
        self.blocked_node_supplier()
        task = asyncio.create_task(self.enqueue())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        task.cancel()
        await asyncio.sleep(0.03)
        self.assertFalse(task.done())
        task.cancel()
        self.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(all(path.endswith("/deployment") for path, _, _ in self.requests))

    async def test_vault_read_deadline_does_not_post_late_result(self):
        self.blocked_node_supplier()
        self.human.configuration = replace(self.human.configuration, request_timeout_seconds=0.2)
        task = asyncio.create_task(self.enqueue())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        await asyncio.sleep(0.25)
        self.assertFalse(task.done())
        self.release.set()
        with self.assertRaises(ManagedClientError) as raised:
            await task
        self.assertEqual(raised.exception.code, "unavailable")
        self.assertTrue(all(path.endswith("/deployment") for path, _, _ in self.requests))

    async def test_signout_during_vault_read_rechecks_human_before_post(self):
        self.blocked_node_supplier()
        task = asyncio.create_task(self.enqueue())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        self.human.sign_out()
        self.release.set()
        with self.assertRaises(ManagedClientError) as raised:
            await task
        self.assertEqual(raised.exception.code, "authentication_required")
        self.assertTrue(all(path.endswith("/deployment") for path, _, _ in self.requests))

    async def test_disarmed_origin_after_vault_read_never_hands_promotion_to_transport(self):
        self.blocked_node_supplier()
        armed = True

        def guard():
            if not armed:
                raise ManagedClientError("authentication_required")

        self.client._new_work_guard = guard
        task = asyncio.create_task(self.client.promote(self.conversation, str(uuid4()), payload={}))
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 2))
        armed = False
        self.release.set()
        with self.assertRaises(ManagedClientError) as raised:
            await task
        self.assertEqual(raised.exception.code, "authentication_required")
        self.assertTrue(all(path.endswith("/deployment") for path, _, _ in self.requests))

    async def test_cancel_queued_vault_read_never_enters_supplier_later(self):
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        occupied, ready = threading.Event(), asyncio.Event()
        blocker = None
        deployment = self.human.deployment

        def occupy():
            occupied.set()
            self.release.wait(3)

        async def preflight():
            nonlocal blocker
            value = await deployment()
            blocker = asyncio.create_task(asyncio.to_thread(occupy))
            while not occupied.is_set():
                await asyncio.sleep(0.001)
            ready.set()
            return value

        self.human.deployment = preflight
        task = asyncio.create_task(self.enqueue())
        await asyncio.wait_for(ready.wait(), 2)
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.release.set()
        await blocker
        await asyncio.sleep(0.01)
        self.assertEqual(self.node_reads, 0)
        self.assertTrue(all(path.endswith("/deployment") for path, _, _ in self.requests))
