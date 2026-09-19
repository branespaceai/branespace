from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.app.services.relevance.query.coordinator import RelevanceCoordinationLaneState
from branespace.app.services.relevance.query.focus import read_completed_relevance_focus
from branespace.app.services.relevance.query.preparation import RelevancePreparationUnavailable
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.domain.substrate.message_content import message_content_bytes_from_text
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointUnavailable,
)
from tests.integration.relevance.federation.test_http import _route_app


def identity() -> str:
    return str(uuid.uuid4())


class MessageRelevanceWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.baseline = connect_database(Path(cls.directory.name) / "baseline.sqlite3")
        run_migrations(cls.baseline, load_migrations())

    @classmethod
    def tearDownClass(cls):
        cls.baseline.close()
        cls.directory.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        database_path(self.home).parent.mkdir(parents=True, exist_ok=True)
        self.connection = connect_database(database_path(self.home))
        self.baseline.backup(self.connection)
        self.addCleanup(self.connection.close)
        (self.home / "objects").mkdir()
        self.objects = LocalObjectStore(root=self.home / "objects")
        self.focus = identity()
        self.other = identity()

    def event(self, kind, payload):
        return self.connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (identity(), kind, "kernel.conversation.runtime", json.dumps(payload)),
        ).lastrowid

    def message(self, conversation, text="Hello", role="user"):
        message = identity()
        content = self.objects.put(message_content_bytes_from_text(text))
        prefix, event = ("submitted", "accepted") if role == "user" else ("output", "completed")
        self.event(
            "kernel.conversation.turn." + event,
            {
                "conversation_id": conversation,
                "turn_id": identity(),
                prefix + "_message_id": message,
                prefix + "_content_object_id": content.object_id.value,
            },
        )
        return SQLiteMessageRelevanceSource(self.connection).get(message)

    def source_access(self):
        focus = read_completed_relevance_focus(
            app_home=self.home, focus_session_id=self.focus, focus_turn_id=None
        )
        return RelevanceQuerySourceAccess(
            app_home=self.home,
            focus=focus.context_focus,
            query=focus.authority_query,
            require_authority=lambda: True,
            target_authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
        )

    def test_paged_focus_preserves_every_pending_message_and_obeys_embedding_byte_bound(self):
        expected = {self.message(self.focus, "語" * 1666).message_id for _ in range(32)}
        source = self.source_access()
        cursor = ""
        seen = []
        while True:
            page = source.read_focus_page(after=cursor, limit=16, include_text=True)
            self.assertTrue(page["items"])
            self.assertLessEqual(sum(len(item["text"].encode()) for item in page["items"]), 65536)
            seen.extend(item["reference"]["brane_id"] for item in page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(set(seen), expected)
        self.assertEqual(len(seen), 32)
        # A completely full final page has no spurious empty continuation.
        first = source.read_focus_page(limit=16)
        self.assertIsNone(
            source.read_focus_page(after=first["next_cursor"], limit=16)["next_cursor"]
        )
        self.message(self.focus, "Newly submitted input")
        with self.assertRaises(ValueError):
            source.read_focus_page()

    def command(self, target, **changes):
        focus = read_completed_relevance_focus(
            app_home=self.home, focus_session_id=self.focus, focus_turn_id=None
        )
        values = dict(
            command_id=identity(),
            actor_id="local.node.operator",
            context=FeedbackReference(
                MESSAGE_SOURCE_AUTHORITY_ID,
                self.focus,
                focus.context_focus["conversation_version_brane_id"],
            ),
            target=FeedbackReference(
                MESSAGE_SOURCE_AUTHORITY_ID, target.message_id, target.message_id
            ),
            kind="context_usefulness",
            direction=1,
            strength=2,
            expected_revision=0,
        )
        return FeedbackCommand(**{**values, **changes})

    def test_feedback_http_is_actor_bound_durable_and_invalidates_sealed_queries(self):
        self.message(self.focus)
        target = self.message(self.other)
        source = self.source_access()
        command = self.command(target)
        base = _route_app(None).state.services
        services = replace(base, feedback_endpoint=LocalFeedbackCommands(self.home))
        client = TestClient(create_asgi_app(services=services))
        payload = command.payload()
        del payload["actor_id"]
        headers = {"Authorization": "Bearer relevance-test"}
        path = "/api/v1/feedback/assessments"
        self.assertNotEqual(client.post(path, json=payload).status_code, 200)
        response = client.post(path, json=payload, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["assessment"]["revision"], 1)
        self.assertEqual(client.post(path, json=payload, headers=headers).json(), response.json())
        self.assertEqual(
            client.post(path, json={**payload, "actor_id": "other"}, headers=headers).status_code,
            422,
        )
        with self.assertRaises(ValueError):
            source.read_feedback_page()
        current = self.source_access().read_feedback_page()
        self.assertEqual(current["items"][0]["command"]["direction"], 1)
        self.event("kernel.conversation.session.archived", {"session_id": self.other})
        response = client.post(
            path,
            json={**payload, "command_id": identity(), "expected_revision": 1},
            headers=headers,
        )
        self.assertEqual(response.status_code, 409)

    def test_message_pages_recheck_authority_generation_and_canonical_eligibility(self):
        anchor = self.message(self.focus, "C++ on multiple operating systems")
        targets = [
            self.message(self.other, "Qt works across platforms"),
            self.message(self.other, "你好"),
        ]
        provider = SimpleNamespace(
            provider_id="example.vector",
            provider_plugin_id="example.vector",
            provider_manifest_digest="sha256:" + "a" * 64,
            provider_runtime_artifact_revision="sha256:" + "b" * 64,
        )
        sealed = SimpleNamespace(
            provider=provider,
            contract_id="relevance.query.v1",
            contract_digest="sha256:" + "c" * 64,
        )
        claims = [
            {
                "target": target.reference,
                "context_match": anchor.reference,
                "score": {"value": "0.5"},
                "rank": index + 1,
            }
            for index, target in enumerate(targets)
        ]
        query = SimpleNamespace(
            inspect_source=lambda _: SimpleNamespace(
                active_grant=object(), resolution=SimpleNamespace(sealed_route=sealed)
            ),
            presentation_coordinate=lambda _: "sha256:" + "d" * 64,
            query=lambda **_: SimpleNamespace(
                lanes=(
                    SimpleNamespace(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
                        response=SimpleNamespace(claims=claims),
                    ),
                )
            ),
        )
        endpoint = AppRelevanceMessageNeighborhoodEndpoint(app_home=self.home, query_service=query)
        args = dict(
            focus_session_id=self.focus,
            focus_turn_id=None,
            page_size=1,
            caller_coordinate="local-node:test",
        )
        first = endpoint.paged_query(**args, cursor=None)
        self.assertEqual(first.edges[0].target_brane_id, targets[0].message_id)
        self.assertIsNotNone(first.next_cursor)
        with (
            patch.object(
                query, "presentation_coordinate", side_effect=RelevancePreparationUnavailable
            ),
            self.assertRaises(SpatialSemanticNeighborhoodEndpointUnavailable),
        ):
            endpoint.paged_query(**args, cursor=first.next_cursor)
        with (
            patch.object(query, "presentation_coordinate", return_value="sha256:" + "e" * 64),
            self.assertRaises(SpatialSemanticNeighborhoodEndpointCursorStale),
        ):
            endpoint.paged_query(**args, cursor=first.next_cursor)
        self.event("kernel.conversation.session.archived", {"session_id": self.focus})
        with self.assertRaises(SpatialSemanticNeighborhoodEndpointCursorStale):
            endpoint.paged_query(**args, cursor=first.next_cursor)
