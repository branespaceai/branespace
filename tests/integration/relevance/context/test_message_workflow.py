from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.query.coordinator import RelevanceCoordinationLaneState
from branespace.app.services.relevance.query.focus import read_completed_relevance_focus
from branespace.app.services.relevance.query.preparation import (
    ProductionRelevanceQueryService,
    RelevancePreparationUnavailable,
)
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationProvider,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointUnavailable,
)
from tests.integration.relevance.federation.test_http import _route_app
from tests.support.substrate.home import sqlite_storage_provider


def identity() -> str:
    return str(uuid.uuid4())


class MessageRelevanceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        initialize_selected_core(self.home)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        provider = sqlite_storage_provider(self.home)
        with provider.session() as session, session.transaction() as scope:
            owner = session.local_identity.read()
            principal = PrincipalScope(owner.principal_id, owner.private_space_id)
            self.focus, self.other = (
                create_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=principal,
                    clock=lambda: datetime(2026, 9, 4, 12, tzinfo=UTC),
                    authority_scope="message-workflow",
                    idempotency_key=key,
                )[0].conversation_id
                for key in ("focus", "other")
            )

    def event(self, kind, payload):
        return self.connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (identity(), kind, "kernel.conversation.runtime", json.dumps(payload)),
        ).lastrowid

    def message(self, conversation, text="Hello", role="user"):
        message = identity()
        content = PreparedMessageContent(message_content_bytes_from_text(text))
        prefix, event = ("submitted", "accepted") if role == "user" else ("output", "completed")
        with (
            sqlite_storage_provider(self.home).session() as session,
            session.transaction() as scope,
        ):
            fact = session.events.append(
                event_type="kernel.conversation.turn." + event,
                source="kernel.conversation.runtime",
                actor_id="test",
                payload={
                    "conversation_id": conversation,
                    "turn_id": identity(),
                    prefix + "_message_id": message,
                    prefix + "_content_object_id": content.object_id.value,
                },
            )
            session.branes.create_brane(
                brane_id=message,
                brane_type="core.message",
                source_event_id=fact.id,
            )
            session.structured_content.publish(
                brane_id=message,
                schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                content=content.content,
                scope=scope,
            )
        return SQLiteMessageRelevanceSource(self.connection).get(message)

    def source_access(self):
        focus = read_completed_relevance_focus(
            focus_session_id=self.focus,
            focus_turn_id=None,
            storage_provider=sqlite_storage_provider(self.home),
        )
        return RelevanceQuerySourceAccess(
            app_home=self.home,
            focus=focus.context_focus,
            query=focus.authority_query,
            require_authority=lambda: True,
            target_authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
            storage_provider=sqlite_storage_provider(self.home),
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
            focus_session_id=self.focus,
            focus_turn_id=None,
            storage_provider=sqlite_storage_provider(self.home),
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
        services = replace(
            base,
            feedback_endpoint=LocalFeedbackCommands(
                self.home,
                storage_provider=sqlite_storage_provider(self.home),
            ),
        )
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
                "score": {
                    "value": "0.5",
                    "metric": "cosine_similarity",
                    "ranking_space_id": "example.space",
                    "ranking_space_digest": "sha256:" + "e" * 64,
                    "score_semantics_id": "example.cosine",
                    "score_semantics_digest": "sha256:" + "f" * 64,
                },
                "rank": index + 1,
            }
            for index, target in enumerate(targets)
        ]
        query = SimpleNamespace(
            _projection_storage=RelevanceProjectionStorage(
                self.home,
                storage_provider=sqlite_storage_provider(self.home),
            ),
            inspect_source=lambda _, **_values: SimpleNamespace(
                active_grant=object(), resolution=SimpleNamespace(sealed_route=sealed)
            ),
            presentation_coordinate=lambda _, **_values: "sha256:" + "d" * 64,
            query=lambda **_: SimpleNamespace(
                source_refresh_pending=False,
                lanes=(
                    SimpleNamespace(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
                        response=SimpleNamespace(claims=claims),
                    ),
                ),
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
        self.assertEqual(first.edges[0].score_details, claims[0]["score"])
        self.assertEqual(first.edges[0].score, 0.5)
        continuation = endpoint.paged_query(**args, cursor=first.next_cursor)
        self.assertEqual(continuation.edges[0].score_details, claims[1]["score"])
        self.assertEqual(continuation.edges[0].rank, 2)
        services = replace(
            _route_app(None).state.services, spatial_semantic_neighborhood_endpoint=endpoint
        )
        with TestClient(create_asgi_app(services=services)) as client:
            del claims[0]["score"]["metric"]
            for opaque_value in ("42", "-7", "0.64"):
                with self.subTest(opaque_value=opaque_value):
                    claims[0]["score"]["value"] = opaque_value
                    response = client.post(
                        "/api/v1/spatial-semantic-neighborhoods/paged-query",
                        headers={"Authorization": "Bearer relevance-test"},
                        json={"focus_session_id": self.focus, "page_size": 1},
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    edge = response.json()["edges"][0]
                    self.assertEqual(edge["score"], 0.0)
                    self.assertEqual(edge["score_details"]["value"], opaque_value)
                    self.assertIsNone(edge["score_details"]["metric"])
                    self.assertEqual(edge["target_brane_id"], targets[0].message_id)
                    self.assertEqual(edge["rank"], 1)
        del claims[0]["score"]
        unscored = endpoint.paged_query(**args, cursor=None)
        self.assertIsNone(unscored.edges[0].score_details)
        self.assertEqual(unscored.edges[0].score, 0.0)
        self.assertEqual(unscored.edges[0].target_brane_id, targets[0].message_id)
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

    def test_changed_source_release_requires_explicit_activation_before_query_dispatch(self):
        self.message(self.focus)
        catalog = self.home / "plugins"
        plugin = catalog / "core.conversations"
        shutil.copytree(Path(__file__).resolve().parents[4] / "plugins/core.conversations", plugin)
        # This fixture deliberately owns an unbound concrete SQLite database.
        # Lifecycle configuration must use that owner, not select another home.
        configuration = SQLitePluginConfigurationProvider(database_path(self.home))
        arguments = dict(
            home=self.home,
            plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            plugin_source_roots=(catalog,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        install_plugin(**arguments, storage_provider=configuration)
        enable_plugin(**arguments, storage_provider=configuration)
        self.assertTrue(activate_plugin(**arguments).activated)

        # Keep lifecycle/source discovery real. The ready provider response is
        # deterministic so this guard cannot perform model or indexing effects.
        route = SimpleNamespace(
            provider=SimpleNamespace(
                provider_id="example.vector",
                provider_plugin_id="example.vector",
                provider_manifest_digest="sha256:" + "a" * 64,
                provider_runtime_artifact_revision="sha256:" + "b" * 64,
            ),
            contract_id="relevance.query.v1",
            contract_digest="sha256:" + "c" * 64,
        )
        service = object.__new__(ProductionRelevanceQueryService)
        service._app_home = self.home
        service._projection_storage = RelevanceProjectionStorage(
            self.home,
            storage_provider=sqlite_storage_provider(self.home),
        )
        service._storage_provider = service._projection_storage.provider
        service._storage_history = service._projection_storage.history
        service._storage_principal = service._projection_storage.principal
        service._plugin_source_roots = (catalog,)
        service._discover_source_route = lambda source, **_: SimpleNamespace(
            source=source, active_grant=object(), resolution=SimpleNamespace(sealed_route=route)
        )
        service.presentation_coordinate = Mock(return_value="sha256:" + "d" * 64)
        service.query = Mock(
            return_value=SimpleNamespace(
                source_refresh_pending=False,
                lanes=(
                    SimpleNamespace(
                        source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                        state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
                        response=SimpleNamespace(claims=()),
                    ),
                ),
            )
        )
        endpoint = AppRelevanceMessageNeighborhoodEndpoint(
            app_home=self.home, query_service=service
        )
        services = replace(
            _route_app(None).state.services, spatial_semantic_neighborhood_endpoint=endpoint
        )
        request = dict(
            headers={"Authorization": "Bearer relevance-test"},
            json={"focus_session_id": self.focus, "page_size": 24},
        )
        path = "/api/v1/spatial-semantic-neighborhoods/paged-query"
        with TestClient(create_asgi_app(services=services)) as client:
            self.assertEqual(client.post(path, **request).status_code, 200)
            service.query.reset_mock()
            service.presentation_coordinate.reset_mock()
            manifest_path = plugin / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["name"] += " changed release"
            manifest_path.write_text(json.dumps(manifest))
            self.assertIsNone(service.inspect_source(MESSAGE_SOURCE_PLUGIN_ID))
            response = client.post(path, **request)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "relevance.source_unavailable"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            service.query.assert_not_called()
            service.presentation_coordinate.assert_not_called()

            # Explicit normal activation restores eligibility; reads never repair
            # release identities or grant authority themselves.
            repair = activate_plugin(
                home=self.home,
                plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
                plugin_source_roots=(catalog,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(repair.activated)
            self.assertIsNotNone(service.inspect_source(MESSAGE_SOURCE_PLUGIN_ID))
            response = client.post(path, **request)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["state"], "empty")
            service.query.assert_called_once()

            # Unreadable catalogs and unresolved provider routes must not be
            # misclassified as a missing exact source release.
            for inspection in (
                {"side_effect": RelevancePreparationUnavailable("catalog unavailable")},
                {"return_value": SimpleNamespace(resolution=None)},
            ):
                with (
                    self.subTest(inspection=tuple(inspection)),
                    patch.object(service, "inspect_source", **inspection),
                ):
                    response = client.post(path, **request)
                    self.assertEqual(response.status_code, 503)
                    self.assertEqual(
                        response.json(),
                        {"detail": "Spatial semantic-neighborhood provider is unavailable."},
                    )
