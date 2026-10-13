from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.relevance.maintenance.authorization import (
    active_relevance_host_projection_maintenance_scope_for_digest,
    list_active_relevance_host_projection_maintenance_scopes,
)
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationCeremony,
    RelevanceMaintenanceAuthorizationState,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceSettingsReview,
    RelevanceSettingsReviewNeeded,
)
from branespace.app.services.relevance.maintenance.planning import (
    RelevanceHostProjectionPlanner,
)
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.query.authorization import (
    RelevanceAuthorizationCeremonyConflict,
    RelevanceAuthorizationCeremonyRejected,
)
from branespace.app.services.relevance.runtime.embedding_authority import require_embedding_grant
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grants,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.relevance.host_projection_maintenance_authority import (
    RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
)
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class RelevanceMaintenanceAuthorizationCeremonyTests(unittest.TestCase):
    def test_stale_settings_identify_the_relevance_plugin_without_offering_a_grant(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary))
            initialize_selected_core(home)
            ceremony = _ceremony(home, _scope())
            review = RelevanceSettingsReview("example.vector", "1.0.0", "1.1.0")
            ceremony._planner.prepare_authorization_route.side_effect = (
                RelevanceSettingsReviewNeeded(review)
            )
            route = ceremony.inspect().routes[0]
            self.assertEqual(route.reason_code, "relevance.maintenance.settings_release_stale")
            self.assertEqual(route.settings_review, review)
            self.assertIsNone(route.authority_scope)
            self.assertIsNone(route.embedding_permission)
            self.assertEqual(read_scoped_permission_grants(database_path(home)), ())

    def test_missing_model_permission_is_actionable_and_grants_only_exact_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary))
            initialize_selected_core(home)
            scope = _scope()
            ceremony = _ceremony(home, scope)
            prepared = ceremony._planner.prepare_authorization_route.return_value
            model_scope = ModelEmbeddingAuthorityScope.from_parts(
                provider_id="example.embedding",
                provider_plugin_id="example.models",
                provider_class="local_runtime",
                model_id="test-model",
                vector_space_digest="sha256:" + "b" * 64,
                data_egress_class="local_process",
                connection_type_id=None,
            )
            binding = scope.embedding_binding_digest

            def prepare(**_):
                require_embedding_grant(
                    storage=ceremony._storage,
                    caller_plugin_id="example.relevance",
                    authority_scope=model_scope,
                    binding_digest=binding,
                )
                return prepared

            ceremony._planner.prepare_authorization_route.side_effect = prepare
            missing = ceremony.inspect().routes[0]
            self.assertEqual(
                missing.reason_code, "relevance.maintenance.embedding_permission_needed"
            )
            self.assertEqual(missing.embedding_permission.authority_scope, model_scope)
            self.assertIsNone(missing.authority_scope)
            request = dict(
                source_plugin_id=scope.source_plugin_id,
                authority_scope_digest=model_scope.digest,
                embedding_binding_digest=binding,
                authorize_exact_scope=True,
            )
            with self.assertRaises(RelevanceAuthorizationCeremonyRejected):
                ceremony.grant_embedding(**{**request, "authorize_exact_scope": False})
            for key in ("authority_scope_digest", "embedding_binding_digest"):
                with (
                    self.subTest(key=key),
                    self.assertRaises(RelevanceAuthorizationCeremonyConflict),
                ):
                    ceremony.grant_embedding(**{**request, key: "sha256:" + "f" * 64})
            self.assertEqual(read_scoped_permission_grants(database_path(home)), ())

            after = ceremony.grant_embedding(**request).routes[0]
            self.assertIs(after.state, RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED)
            self.assertIsNone(after.embedding_permission)
            grants = read_scoped_permission_grants(database_path(home))
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, "example.relevance")
            self.assertEqual(grants[0].capability_name, "model.embed")
            self.assertEqual(grants[0].authority_scope, model_scope.payload)
            self.assertEqual(
                _read_authority(ceremony, list_active_relevance_host_projection_maintenance_scopes),
                (),
            )
            ceremony.grant(
                source_plugin_id=scope.source_plugin_id,
                authority_scope_digest=scope.digest,
                authorize_exact_scope=True,
            )
            self.assertIs(
                ceremony.inspect().routes[0].state,
                RelevanceMaintenanceAuthorizationState.AUTHORIZED,
            )

    def test_grant_is_durable_restart_safe_separate_and_revocable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary) / ".branespace")
            initialize_selected_core(home)
            scope = _scope()
            first = _ceremony(home, scope)

            needed = first.inspect().routes[0]
            self.assertIs(needed.state, RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED)
            authorized = first.grant(
                source_plugin_id=scope.source_plugin_id,
                authority_scope_digest=scope.digest,
                authorize_exact_scope=True,
            ).routes[0]
            self.assertIs(authorized.state, RelevanceMaintenanceAuthorizationState.AUTHORIZED)

            restarted = _ceremony(home, scope)
            self.assertIs(
                restarted.inspect().routes[0].state,
                RelevanceMaintenanceAuthorizationState.AUTHORIZED,
            )
            records = read_scoped_permission_grants(
                database_path(home),
                capability_name=RELEVANCE_HOST_PROJECTION_MAINTENANCE_PERMISSION_NAME,
            )
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].authority_scope, scope.payload)
            self.assertNotEqual(records[0].capability_name, "model.embed")
            self.assertNotEqual(records[0].capability_name, "relevance.query")
            self.assertEqual(
                _read_authority(
                    restarted, list_active_relevance_host_projection_maintenance_scopes
                ),
                (scope,),
            )
            self.assertEqual(
                _read_authority(
                    restarted,
                    active_relevance_host_projection_maintenance_scope_for_digest,
                    authority_scope_digest=scope.digest,
                ),
                scope,
            )

            revoked = restarted.revoke(
                source_plugin_id=scope.source_plugin_id,
                authority_scope_digest=scope.digest,
                revoke_exact_scope=True,
            ).routes[0]
            self.assertIs(revoked.state, RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED)
            self.assertIs(
                _ceremony(home, scope).inspect().routes[0].state,
                RelevanceMaintenanceAuthorizationState.PERMISSION_NEEDED,
            )
            self.assertEqual(
                _read_authority(
                    restarted, list_active_relevance_host_projection_maintenance_scopes
                ),
                (),
            )
            self.assertIsNone(
                _read_authority(
                    restarted,
                    active_relevance_host_projection_maintenance_scope_for_digest,
                    authority_scope_digest=scope.digest,
                )
            )

    def test_unreadable_grant_registry_fails_closed_without_exposing_details(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary) / ".branespace")
            initialize_selected_core(home)
            ceremony = _ceremony(home, _scope())

            with patch(
                "branespace.app.services.relevance.maintenance.authorization_ceremony."
                "active_relevance_host_projection_maintenance_grant",
                side_effect=RelevanceHostProjectionMaintenanceUnavailable(
                    "private database sentinel"
                ),
            ):
                route = ceremony.inspect().routes[0]

            self.assertIs(route.state, RelevanceMaintenanceAuthorizationState.UNAVAILABLE)
            self.assertEqual(
                route.reason_code,
                "relevance.maintenance.route_unavailable",
            )
            self.assertNotIn("private", route.reason_code)
            self.assertIsNone(route.authority_scope_digest)


def _read_authority(ceremony, read, **values):
    with ceremony._storage.open(readonly=True) as storage, storage.snapshot():
        return read(storage=storage, **values)


def _ceremony(home: Path, scope) -> RelevanceMaintenanceAuthorizationCeremony:
    planner = object.__new__(RelevanceHostProjectionPlanner)
    planner._storage = RelevanceProjectionStorage(
        home,
        storage_provider=sqlite_storage_provider(home),
    )
    source = SimpleNamespace(
        source_plugin_id=scope.source_plugin_id,
        relevance_routes=(SimpleNamespace(kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
    )
    prepared = SimpleNamespace(
        maintenance_authority_scope=scope,
        target_authority_id=f"{scope.source_plugin_id}/core_local",
        selected_authority=SimpleNamespace(mode=SimpleNamespace(id="core_local")),
    )
    planner.source_catalogs = MagicMock(
        return_value=((source,), {scope.source_plugin_id: (object(),)})
    )
    planner.prepare_authorization_route = MagicMock(return_value=prepared)
    planner.prepare_current_route = MagicMock(
        side_effect=AssertionError("authorization inspection must not complete ranking")
    )
    return RelevanceMaintenanceAuthorizationCeremony(
        app_home=home,
        planner=planner,
    )


if __name__ == "__main__":
    unittest.main()
