"""Local queue protocol preserves trusted Shell authority and the closed human API."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
from fastapi import FastAPI

from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.managed_conversations.contracts import (
    LocalManagedConversationError,
)
from branespace.surfaces.http.features.governance.managed_queue.routes import router


class LocalManagedQueueHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.context, self.conversation, self.input = (str(uuid4()) for _ in range(3))
        self.endpoint = SimpleNamespace(
            accepts_origin=lambda value: value == "http://127.0.0.1:5173",
            **{
                name: AsyncMock(return_value={"result": name})
                for name in (
                    "query",
                    "detail",
                    "recipient",
                    "enqueue",
                    "edit",
                    "reorder",
                    "remove",
                    "control",
                )
            },
        )
        self.app = FastAPI()
        self.app.state.services = HttpServices(
            status_service=None,
            managed_queue_endpoint=self.endpoint,
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="synthetic-local-authority", authority_scope="fixture-home"
            ),
        )
        self.app.include_router(router)
        self.client = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app), base_url="http://127.0.0.1:8000"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.path = (
            f"/api/v1/managed/contexts/{self.context}/conversations/{self.conversation}/inputs"
        )
        self.headers = {
            "Authorization": "Bearer synthetic-local-authority",
            "Origin": "http://127.0.0.1:5173",
        }

    async def test_authority_precedes_body_parsing_and_node_claims_are_never_accepted(self):
        for headers in (
            {},
            {"Authorization": self.headers["Authorization"]},
            {**self.headers, "Origin": "https://foreign.example"},
        ):
            response = await self.client.post(
                self.path + "/query", headers=headers, content="secret"
            )
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("secret", response.text)
        self.endpoint.query.assert_not_called()
        for body in ({"node_id": self.input}, {"principal_id": self.input}, {"promote": True}):
            response = await self.client.post(self.path + "/query", headers=self.headers, json=body)
            self.assertEqual(response.status_code, 422)
        self.endpoint.query.assert_not_called()

    async def test_explicit_resume_and_edit_actions_reach_only_their_closed_owner_methods(self):
        for suffix, method, body in (
            ("query", "query", {}),
            (
                "recipient",
                "recipient",
                {"preset_id": "preset_" + "a" * 32, "preset_revision": "rev_" + "b" * 32},
            ),
            ("control", "control", {"expected_revision": 0, "paused": False}),
            (f"{self.input}/inspect", "detail", {}),
            (f"{self.input}/edit", "edit", {"expected_revision": 2, "text_blocks": ["changed"]}),
            (f"{self.input}/reorder", "reorder", {"expected_revision": 2, "direction": "earlier"}),
            (f"{self.input}/remove", "remove", {"expected_revision": 2}),
        ):
            response = await self.client.post(
                self.path + "/" + suffix, headers=self.headers, json=body
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            values = {"context_id": self.context, "conversation_id": self.conversation, **body}
            if suffix.startswith(self.input):
                values["input_id"] = self.input
            getattr(self.endpoint, method).assert_awaited_once_with(**values)
        response = await self.client.post(
            self.path + f"/{self.input}/promote", headers=self.headers, json={}
        )
        self.assertEqual(response.status_code, 404)

    async def test_duplicate_selectors_malformed_revisions_and_utf8_oversize_never_dispatch(self):
        for suffix, content, status in (
            ("query?principal=other", "{}", 422),
            ("control", '{"expected_revision":0,"expected_revision":1,"paused":false}', 400),
            ("control", '{"expected_revision":true,"paused":false}', 422),
            ("control", '{"expected_revision":0,"paused":"false"}', 422),
        ):
            response = await self.client.post(
                self.path + "/" + suffix,
                headers={**self.headers, "Content-Type": "application/json"},
                content=content,
            )
            self.assertEqual(response.status_code, status)
        response = await self.client.post(
            self.path + "/enqueue",
            headers=self.headers,
            json={
                "input_id": self.input,
                "preset_id": "preset_" + "1" * 32,
                "preset_revision": "rev_" + "2" * 32,
                "text_blocks": ["😀" * 4097],
            },
        )
        self.assertEqual(response.status_code, 422)
        response = await self.client.post(
            self.path + "/query", headers={**self.headers, "Idempotency-Key": self.input}, json={}
        )
        self.assertEqual(response.status_code, 422)
        self.endpoint.control.assert_not_called()
        self.endpoint.enqueue.assert_not_called()
        self.endpoint.query.assert_not_called()

    async def test_unknown_failures_are_private_and_unavailable_queue_is_explicit(self):
        for failure, status, code in (
            (RuntimeError("private-sentinel"), 503, "unavailable"),
            (LocalManagedConversationError("outcome_unknown"), 409, "outcome_unknown"),
            (LocalManagedConversationError("conflict"), 409, "conflict"),
            (
                LocalManagedConversationError("authentication_required"),
                401,
                "authentication_required",
            ),
        ):
            self.endpoint.query.side_effect = failure
            response = await self.client.post(self.path + "/query", headers=self.headers, json={})
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json(), {"detail": "managed_conversation." + code})
            self.assertNotIn("private-sentinel", response.text)
        self.app.state.services = replace(self.app.state.services, managed_queue_endpoint=None)
        response = await self.client.post(self.path + "/query", headers=self.headers, json={})
        self.assertEqual(response.status_code, 503)
