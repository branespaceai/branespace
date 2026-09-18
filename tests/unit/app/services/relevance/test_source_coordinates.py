from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.relevance.maintenance.authorization import (
    relevance_host_projection_maintenance_scope_matches_route,
)
from branespace.app.services.relevance.sources.coordinates import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID,
    RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
    RelevanceSourceScopeFacts,
    resolve_core_local_domain_record_relevance_source_coordinate,
)
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration,
    mounted_runtime,
    runtime_support,
    selected,
    selection,
    source,
)
from tests.unit.app.services.relevance.test_host_projection_planner_protocol import (
    _select_request,
)
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class RelevanceSourceCoordinateTests(unittest.TestCase):
    def test_plugin_qualified_authority_survives_query_and_maintenance_preparation(self):
        facts = RelevanceSourceScopeFacts(
            source_authority_id="ai.branespace.core.conversations/local",
            source_corpus_id="core.conversation.messages",
            authority_binding_digest="sha256:" + "a" * 64,
            privacy_scope_digest="sha256:" + "b" * 64,
            tenant_scope_digest="sha256:" + "c" * 64,
            connection_binding_digest=None,
        )
        for scope in (facts, _select_request(), _scope()):
            with self.subTest(scope=type(scope).__name__):
                prepared = replace(scope, source_authority_id=facts.source_authority_id)
                self.assertEqual(prepared.source_authority_id, facts.source_authority_id)
                for invalid in (
                    "ai..conversations/local",
                    "ai.branespace.core.conversations/local/extra",
                    "ai.branespace.core.conversations/",
                ):
                    with self.assertRaises(ValueError):
                        replace(scope, source_authority_id=invalid)

    def test_core_local_coordinate_names_global_feed_and_revision_is_not_identity(self) -> None:
        with tempfile.TemporaryDirectory() as raw_home:
            home = Path(raw_home)
            _seed_corpus_revision(home, revision=7)
            authority = authority_declaration()
            activated_source = source(authority=authority)
            selected_authority = selected(authority, "local", None)
            mounted = mounted_runtime(
                provider_plugin_id="ai.branespace.relevance.local_vector",
                app_home=home,
                supports=(
                    runtime_support(
                        authority_kind="core_local",
                        route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                        query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                        connection_type_id=None,
                        data_egress_class="local_process",
                    ),
                ),
            )
            resolved = resolve_relevance_route(
                source=activated_source,
                selected_authority=selected_authority,
                mounted_runtime=mounted,
                provider_selection=selection(
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                    data_egress_class="local_process",
                ),
            )
            assert resolved.sealed_route is not None

            first = resolve_core_local_domain_record_relevance_source_coordinate(
                database_sessions=SQLiteDatabaseSessionFactory(database_path(home)),
                source=activated_source,
                selected_authority=selected_authority,
                sealed_route=resolved.sealed_route,
            )
            _seed_corpus_revision(home, revision=8)
            second = resolve_core_local_domain_record_relevance_source_coordinate(
                database_sessions=SQLiteDatabaseSessionFactory(database_path(home)),
                source=activated_source,
                selected_authority=selected_authority,
                sealed_route=resolved.sealed_route,
            )

        self.assertEqual(first.schema_id, RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID)
        self.assertEqual(
            first.source_authority_id,
            CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
        )
        self.assertEqual(first.source_corpus_id, CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID)
        self.assertEqual((first.corpus_revision, second.corpus_revision), (7, 8))
        self.assertEqual(first.stable_identity_digest, second.stable_identity_digest)
        self.assertEqual(
            first.maintenance_route_digest(resolved.sealed_route),
            second.maintenance_route_digest(resolved.sealed_route),
        )
        exact = first.with_maintenance_authority_scope_digest("sha256:" + "e" * 64)
        self.assertNotEqual(
            first.maintenance_authority_scope_digest,
            exact.maintenance_authority_scope_digest,
        )
        self.assertEqual(
            first.maintenance_route_digest(resolved.sealed_route),
            exact.maintenance_route_digest(resolved.sealed_route),
        )
        self.assertEqual(first.facet_set.source_plugin_id, activated_source.source_plugin_id)

        provider = resolved.sealed_route.provider
        matching_scope = replace(
            _scope(),
            operation_route_digest=resolved.sealed_route.operation_route_digest,
            source_authority_id=first.source_authority_id,
            source_corpus_id=first.source_corpus_id,
            authority_binding_digest=first.authority_binding_digest,
            privacy_scope_digest=first.privacy_scope_digest,
            tenant_scope_digest=first.tenant_scope_digest,
            source_plugin_id=activated_source.source_plugin_id,
            source_plugin_version=activated_source.source_plugin_version,
            source_manifest_digest=activated_source.source_manifest_digest,
            source_runtime_artifact_revision=(activated_source.source_runtime_artifact_revision),
            facet_set=first.facet_set,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_plugin_version=provider.provider_plugin_version,
            provider_manifest_digest=provider.provider_manifest_digest,
            provider_runtime_artifact_revision=(provider.provider_runtime_artifact_revision),
            provider_runtime_artifact_digest=(provider.provider_runtime_artifact_digest),
            route_destination_id=provider.destination_id,
            route_data_egress_class=provider.data_egress_class,
        )
        self.assertTrue(
            relevance_host_projection_maintenance_scope_matches_route(
                authority_scope=matching_scope,
                sealed_route=resolved.sealed_route,
                source_coordinate=first,
            )
        )
        self.assertTrue(
            relevance_host_projection_maintenance_scope_matches_route(
                authority_scope=replace(
                    matching_scope,
                    embedding_target_digest="sha256:" + "f" * 64,
                ),
                sealed_route=resolved.sealed_route,
                source_coordinate=first,
            )
        )
        self.assertFalse(
            relevance_host_projection_maintenance_scope_matches_route(
                authority_scope=replace(
                    matching_scope,
                    provider_runtime_artifact_digest="sha256:" + "f" * 64,
                ),
                sealed_route=resolved.sealed_route,
                source_coordinate=first,
            )
        )


def _seed_corpus_revision(home: Path, *, revision: int) -> None:
    path = home / "data" / "branespace.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_domain_record_corpus_revision (
                singleton INTEGER PRIMARY KEY,
                revision INTEGER NOT NULL,
                latest_event_sequence INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO plugin_domain_record_corpus_revision (
                singleton, revision, latest_event_sequence
            ) VALUES (1, ?, ?)
            ON CONFLICT(singleton) DO UPDATE SET
                revision = excluded.revision,
                latest_event_sequence = excluded.latest_event_sequence
            """,
            (revision, revision),
        )
        connection.commit()
    finally:
        connection.close()


if __name__ == "__main__":
    unittest.main()
