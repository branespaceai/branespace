"""Source-only release changes preserve evidence, never historical authority."""

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionEmbeddingPreplan,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.operator import inspect_indexes
from branespace.app.services.relevance.maintenance.planner_protocol import (
    RelevanceHostProjectionEmbeddingTarget,
)
from branespace.app.services.relevance.maintenance.planning import RelevanceHostProjectionPlanner
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.sources.compatibility import (
    RelevancePromotedSourceCompatibility,
    RelevanceSourceSemanticsChanged,
    prove_promoted_source_compatibility,
    read_promoted_maintenance_scope,
)
from branespace.app.services.relevance.sources.coordinates import (
    resolve_core_local_domain_record_relevance_source_coordinate,
)
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    ValidatedPluginSettingsDocument,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionGeneration,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
)
from branespace.kernel.services.extensions.plugin_settings.service import PluginSettingsService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance import test_coordination_sqlite as coordination
from tests.integration.relevance.maintenance._fixtures import NOW, digest, metadata
from tests.unit.app.services.plugin_runtime.test_relevance_provider_facets import activated_fixture
from tests.unit.app.services.relevance._route_fixtures import (
    mounted_runtime,
    runtime_support,
    selected,
    selection,
    source,
)
from tests.unit.memory.revectorization_lifecycle.test_memory_revectorization_provider_context import (
    _embedding_child,
)
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class SourceReleaseCompatibilityTests(unittest.TestCase):
    def setUp(self, *, saved_settings=False):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        storage_selection = select_core_storage(self.home)
        self.addCleanup(storage_selection.close)
        self.storage = RelevanceProjectionStorage(
            self.home, storage_provider=storage_selection.conversation_storage()
        )
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection, transactions=self.transactions
        )
        self.grants = SQLiteScopedPermissionGrantStore(self.connection)
        self.source = source()
        initial = self.save_settings(self.source) if saved_settings else None
        self.selected = selected(
            self.source.authority, "local", None if initial is None else initial.revision
        )
        self.mounted = mounted_runtime(
            storage_provider=self.storage.provider,
            provider_plugin_id="ai.branespace.relevance.local_vector",
            app_home=self.home,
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
        self.old_route, coordinate = self.route(self.source, self.selected)
        provider = self.old_route.provider
        self.scope = replace(
            _scope(),
            operation_route_digest=self.old_route.operation_route_digest,
            source_plugin_id=self.source.source_plugin_id,
            source_plugin_version=self.source.source_plugin_version,
            source_manifest_digest=self.source.source_manifest_digest,
            source_runtime_artifact_revision=self.source.source_runtime_artifact_revision,
            authority_binding_digest=coordinate.authority_binding_digest,
            privacy_scope_digest=coordinate.privacy_scope_digest,
            tenant_scope_digest=coordinate.tenant_scope_digest,
            facet_set=coordinate.facet_set,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            provider_plugin_version=provider.provider_plugin_version,
            provider_manifest_digest=provider.provider_manifest_digest,
            provider_runtime_artifact_revision=provider.provider_runtime_artifact_revision,
            provider_runtime_artifact_digest=provider.provider_runtime_artifact_digest,
            route_destination_id=provider.destination_id,
            route_data_egress_class=provider.data_egress_class,
        )
        self.persist_scope(self.scope)
        ranking = metadata(1).ranking_descriptor
        target = RelevanceHostProjectionGeneration(
            generation=1,
            maintenance_route_digest=coordinate.maintenance_route_digest(self.old_route),
            projection_space_digest=ranking.projection_space_digest,
            base_generation_digest=None,
        )
        values = {
            name: getattr(self.scope, name)
            for name in (
                "operation_route_digest",
                "source_authority_id",
                "source_corpus_id",
                "privacy_scope_digest",
                "tenant_scope_digest",
                "source_plugin_id",
                "facet_set",
                "provider_id",
                "provider_plugin_id",
                "provider_runtime_artifact_digest",
                "embedding_target_digest",
                "embedding_binding_digest",
            )
        }
        job_metadata = RelevanceHostProjectionJobMetadata.from_parts(
            **values,
            target_generation=target,
            base_generation=None,
            ranking_descriptor=ranking,
            maintenance_authority_scope_digest=self.scope.digest,
        )
        with self.transactions.transaction() as transaction:
            job = RuntimeService(
                runtime=self.runtime,
                events=SQLiteEventStore(self.connection),
                transactions=self.transactions,
            ).create_job_in_current_transaction(
                scope=transaction,
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=job_metadata.payload,
                actor_id="local.node.operator",
            )
            record = self.store.create(
                scope=transaction,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id, metadata=job_metadata
                ),
                target_corpus_revision=0,
                now=NOW,
            )
        # Reuse the existing coordination protocol driver, not its test suite.
        driver = coordination.SQLiteHostProjectionCoordinationTests()
        driver.store = self.store
        record = driver._acquire(record)
        from branespace.kernel.domain.relevance.host_projection_jobs import (
            RelevanceHostProjectionCoverageState,
            RelevanceHostProjectionOperationKind,
        )

        record = driver._operate(
            record,
            operation_id="00000000-0000-4000-8000-000000000192",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=0,
            through=0,
            batch=None,
            indexed=0,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        self.record = driver._promote(record)
        self.current = replace(
            self.source,
            source_plugin_version="1.2.4",
            source_manifest_digest=digest("d"),
            source_runtime_artifact_revision=digest("e"),
            activation_lifecycle_revision=8,
        )

    def route(self, source_value, selected_value):
        sealed = resolve_relevance_route(
            source=source_value,
            selected_authority=selected_value,
            mounted_runtime=self.mounted,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY, data_egress_class="local_process"
            ),
        ).sealed_route
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            coordinate = resolve_core_local_domain_record_relevance_source_coordinate(
                source_storage=storage.source,
                source=source_value,
                selected_authority=selected_value,
                sealed_route=sealed,
            )
        return sealed, coordinate

    def persist_scope(self, scope, *, revoked=False):
        grant = scope.grant
        values = {
            name: getattr(grant, name)
            for name in (
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "authority_scope_schema_id",
                "authority_scope_digest",
            )
        }
        with self.transactions.transaction():
            if revoked:
                self.grants.revoke(**values, revoked_by="local.node.operator")
            else:
                self.grants.grant(
                    **values, authority_scope=scope.payload, granted_by="local.node.operator"
                )
            SQLiteEventStore(self.connection).append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE
                if revoked
                else SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                actor_id="local.node.operator",
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                payload={
                    **values,
                    "risk_class": grant.risk_class.value,
                    "authority_scope": scope.payload,
                },
            )

    def read_scope(self):
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            return read_promoted_maintenance_scope(
                app_home=self.home, promoted_record=self.record, storage=storage
            )

    def prove(self, *, source_value=None, selected_value=None, coordinate_change=None, **overrides):
        source_value = source_value or self.current
        selected_value = selected_value or self.selected
        route, coordinate = self.route(source_value, selected_value)
        if coordinate_change:
            coordinate = replace(coordinate, **coordinate_change)
        values = dict(
            app_home=self.home,
            source=source_value,
            selected_authority=selected_value,
            sealed_route=route,
            source_coordinate=coordinate,
            promoted_record=self.record,
        )
        values.update(overrides)
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            return prove_promoted_source_compatibility(**values, storage=storage)

    def test_business_logic_release_reuses_scope_evidence_without_writes(self):
        before = self.connection.total_changes
        proof = self.prove()
        self.assertIs(type(proof), RelevancePromotedSourceCompatibility)
        self.assertEqual(proof.previous_scope, self.scope)
        self.assertNotEqual(
            proof.current_scope_facts.authority_binding_digest, self.scope.authority_binding_digest
        )
        route, coordinate = self.route(self.current, self.selected)
        self.assertTrue(
            proof.matches(
                sealed_route=route, source_coordinate=coordinate, promoted_record=self.record
            )
        )
        self.assertTrue(
            proof.matches(
                sealed_route=route,
                source_coordinate=replace(
                    coordinate, maintenance_authority_scope_digest=digest("f")
                ),
                promoted_record=self.record,
            )
        )
        self.assertFalse(
            proof.matches(
                sealed_route=route,
                source_coordinate=replace(coordinate, corpus_revision=1),
                promoted_record=self.record,
            )
        )
        self.assertEqual(
            self.read_scope(),
            self.scope,
        )
        self.assertFalse(
            proof.matches(
                sealed_route=self.old_route,
                source_coordinate=coordinate,
                promoted_record=self.record,
            )
        )
        self.assertFalse(
            replace(proof, _seal=object()).matches(
                sealed_route=route, source_coordinate=coordinate, promoted_record=self.record
            )
        )
        self.assertEqual(self.connection.total_changes, before)

    def test_revoked_historical_scope_is_evidence_without_regrant(self):
        self.persist_scope(self.scope, revoked=True)
        events = self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertIsNotNone(self.prove())
        self.assertEqual(self.grants.list_grants()[0].status.value, "revoked")
        self.assertEqual(
            self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], events
        )

    def test_unproved_current_settings_revision_is_unavailable(self):
        self.assertIsNone(
            self.prove(selected_value=replace(self.selected, settings_revision="changed"))
        )

    def save_settings(self, source_value, *, mode="local"):
        store = SQLitePluginSettingsStore(self.connection)
        current = store.get(plugin_id=source_value.source_plugin_id)
        artifact = PluginSettingsSchemaArtifact(
            plugin_id=source_value.source_plugin_id,
            plugin_version=source_value.source_plugin_version,
            manifest_digest=source_value.source_manifest_digest,
            schema={"type": "object"},
        )
        return PluginSettingsService(
            settings=store,
            events=SQLiteEventStore(self.connection),
            transactions=self.transactions,
        ).replace(
            schema_artifact=artifact,
            document=ValidatedPluginSettingsDocument(
                settings={"storage_mode": mode}, model_selectors=()
            ),
            expected_revision=None if current is None else current.revision,
            actor_id="local.node.operator",
            current_schema_artifact=lambda: artifact,
        )

    def test_first_explicit_local_settings_save_preserves_exact_source_semantics(self):
        saved = self.save_settings(self.current)
        selected_value = replace(self.selected, settings_revision=saved.revision)
        before = self.connection.serialize()
        proof = self.prove(selected_value=selected_value)
        self.assertIs(type(proof), RelevancePromotedSourceCompatibility)
        self.assertEqual(proof.previous_scope, self.scope)
        self.assertNotEqual(
            proof.current_scope_facts.authority_binding_digest, self.scope.authority_binding_digest
        )
        self.assertNotEqual(
            proof.current_scope_facts.privacy_scope_digest, self.scope.privacy_scope_digest
        )
        self.assertEqual(self.connection.serialize(), before)

    def arranged(self, *, saved_settings=False):
        fixture = SourceReleaseCompatibilityTests()
        fixture.setUp(saved_settings=saved_settings)
        self.addCleanup(fixture.doCleanups)
        return fixture

    def test_exact_non_null_historical_settings_revision_survives_resave(self):
        fixture = self.arranged(saved_settings=True)
        saved = fixture.save_settings(fixture.current)
        proof = fixture.prove(
            selected_value=replace(fixture.selected, settings_revision=saved.revision)
        )
        self.assertIs(type(proof), RelevancePromotedSourceCompatibility)
        self.assertNotEqual(fixture.selected.settings_revision, saved.revision)
        self.assertEqual(proof.previous_scope, fixture.scope)
        # A second unchanged save still uses the canonical endpoint at Job creation.
        again = fixture.save_settings(fixture.current)
        self.assertIsNotNone(
            fixture.prove(
                selected_value=replace(fixture.selected, settings_revision=again.revision)
            )
        )

    def test_mode_round_trip_never_changes_the_retained_core_local_dataset(self):
        self.save_settings(self.current, mode="remote")
        saved = self.save_settings(self.current)
        self.assertIsNotNone(
            self.prove(selected_value=replace(self.selected, settings_revision=saved.revision))
        )

    @contextmanager
    def corrupt_canonical_evidence(self):
        # Disposable corruption probe: restore the append-only schema before reads.
        triggers = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
            "AND name IN ('events_no_update', 'events_no_delete')"
        ).fetchall()
        with self.transactions.transaction():
            self.connection.execute("DROP TRIGGER events_no_update")
            self.connection.execute("DROP TRIGGER events_no_delete")
            try:
                yield
            finally:
                for row in triggers:
                    self.connection.execute(row["sql"])

    def test_missing_duplicate_or_mismatched_job_event_is_unavailable(self):
        for defect in ("missing", "duplicate", "payload", "source"):
            with self.subTest(defect=defect):
                fixture = self.arranged()
                saved = fixture.save_settings(fixture.current)
                event = fixture.connection.execute(
                    "SELECT * FROM events WHERE event_type = 'kernel.job.created'"
                ).fetchone()
                with fixture.corrupt_canonical_evidence():
                    if defect == "missing":
                        fixture.connection.execute(
                            "DELETE FROM events WHERE id = ?", (event["id"],)
                        )
                    elif defect == "duplicate":
                        from branespace.data_layer.sqlite.serialization.json_codec import (
                            decode_json,
                        )

                        SQLiteEventStore(fixture.connection).append(
                            event_type=event["event_type"],
                            actor_id=None,
                            source=event["source"],
                            payload=decode_json(event["payload_json"]),
                        )
                    elif defect == "payload":
                        fixture.connection.execute(
                            "UPDATE events SET payload_json = json_set(payload_json, '$.payload', json('{}')) "
                            "WHERE id = ?",
                            (event["id"],),
                        )
                    else:
                        fixture.connection.execute(
                            "UPDATE events SET source = 'foreign' WHERE id = ?", (event["id"],)
                        )
                self.assertIsNone(
                    fixture.prove(
                        selected_value=replace(fixture.selected, settings_revision=saved.revision)
                    )
                )

    def test_invalid_settings_endpoint_or_projection_cannot_prove_reuse(self):
        for defect in (
            "missing_event",
            "previous_revision",
            "source",
            "projection",
            "missing_projection",
        ):
            with self.subTest(defect=defect):
                fixture = self.arranged(saved_settings=True)
                saved = fixture.save_settings(fixture.current)
                with fixture.corrupt_canonical_evidence():
                    if defect == "missing_event":
                        fixture.connection.execute(
                            "DELETE FROM events WHERE id = ?", (saved.revision,)
                        )
                    elif defect == "previous_revision":
                        fixture.connection.execute(
                            "UPDATE events SET payload_json = json_set(payload_json, '$.previous_revision', 'foreign') "
                            "WHERE id = ?",
                            (saved.revision,),
                        )
                    elif defect == "source":
                        fixture.connection.execute(
                            "UPDATE events SET source = 'foreign' WHERE id = ?", (saved.revision,)
                        )
                    elif defect == "projection":
                        fixture.connection.execute(
                            "UPDATE settings SET value_json = json_set(value_json, '$.settings.storage_mode', 'remote')"
                        )
                    else:
                        fixture.connection.execute("DELETE FROM settings")
                self.assertIsNone(
                    fixture.prove(
                        selected_value=replace(fixture.selected, settings_revision=saved.revision)
                    )
                )

    def test_changed_materialization_recipe_is_not_release_compatibility(self):
        facets = (
            replace(
                self.current.semantic_facets[0],
                representation_recipe_id="example.record.plain_text.v2",
            ),
        )
        with self.assertRaises(RelevanceSourceSemanticsChanged):
            self.prove(source_value=replace(self.current, semantic_facets=facets))

    def test_proved_facet_change_selects_fresh_plan_and_requires_explicit_rebuild(self):
        changed = replace(
            self.current,
            semantic_facets=(
                replace(
                    self.current.semantic_facets[0],
                    representation_recipe_id="example.record.plain_text.v2",
                ),
            ),
        )
        route, coordinate = self.route(changed, self.selected)
        fresh_preplan = self.fresh_preplan(route)
        resolve = Mock(return_value=fresh_preplan)
        planner = RelevanceHostProjectionPlanner(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=resolve,
            complete_provider_plan=Mock(side_effect=AssertionError("inspection must not index")),
        )
        service = SimpleNamespace(
            _planner=planner,
            _read_storage=planner._read_storage,
            _require_authorization=Mock(),
        )
        before = self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        with (
            patch.object(planner, "source_catalogs", return_value=((changed,), {})),
            patch.object(
                planner, "_prepare_route_identity", return_value=(self.selected, route, coordinate)
            ),
            patch.object(
                planner,
                "_prepare_route_identity_in_snapshot",
                return_value=(self.selected, route, coordinate),
            ),
        ):
            (inspection,) = inspect_indexes(service)
            self.assertEqual(inspection.state, "needs_reindex")
            self.assertTrue(inspection.needs_reindex)
            self.assertTrue(inspection.can_reindex)
            self.assertIsNotNone(inspection.confirmation_digest)
            self.assertIsNone(resolve.call_args.kwargs["reuse_record"])
            self.assertIsNone(resolve.call_args.kwargs["reuse_source_proof"])
            planner._complete_provider_plan.assert_not_called()
            self.assertEqual(len(self.runtime.list_jobs()), 1)
            self.assertEqual(
                self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], before
            )

            # The same declared facet change cannot infer rebuild from missing
            # canonical history; it must fail before selecting a fresh plan.
            with self.transactions.transaction():
                self.connection.execute("DELETE FROM scoped_permission_grants")
            resolve.reset_mock()
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                planner.prepare_authorization_route(source=changed, records=(), generation=None)
            (unavailable,) = inspect_indexes(service)
            self.assertEqual(unavailable.state, "unavailable")
            self.assertFalse(unavailable.needs_reindex)
            self.assertFalse(unavailable.can_reindex)
            resolve.assert_not_called()

    def fresh_preplan(self, route):
        # A closed model-planning result is the test boundary; no model is run.
        provider = route.provider
        activated = activated_fixture()[0]
        activated = replace(
            activated,
            plugin_id=provider.provider_plugin_id,
            manifest_digest=provider.provider_manifest_digest,
        )
        child = _embedding_child()
        child = replace(
            child,
            binding=replace(
                child.binding,
                caller_plugin_id=activated.plugin_id,
                caller_activated_manifest_digest=activated.manifest_digest,
            ),
        )
        binding = child.binding
        target = RelevanceHostProjectionEmbeddingTarget(
            provider_id=binding.provider_id,
            provider_plugin_id=binding.provider_plugin_id,
            provider_plugin_version="1.0.0",
            provider_manifest_digest=binding.provider_activated_manifest_digest,
            provider_runtime_artifact_revision=binding.provider_runtime_artifact_revision,
            provider_artifact_digest=binding.vector_space.payload["provider_artifact_digest"],
            model_id=binding.model_id,
        )
        return RelevanceHostProjectionEmbeddingPreplan(
            activated_provider=activated,
            planning_key_digest=digest("a"),
            selection_digest=digest("b"),
            selected_embedding_target=target,
            document_embedding_child=child,
        )

    def test_current_privacy_tenant_and_authority_facts_cannot_be_dropped(self):
        for field in ("privacy_scope_digest", "tenant_scope_digest", "authority_binding_digest"):
            with self.subTest(field=field):
                self.assertIsNone(self.prove(coordinate_change={field: digest("f")}))

    def test_missing_or_noncanonical_old_scope_is_unavailable(self):
        with self.transactions.transaction():
            SQLiteEventStore(self.connection).append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                actor_id="local.node.operator",
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                payload={
                    "caller_plugin_id": self.scope.grant.caller_plugin_id,
                    "capability_name": self.scope.grant.capability_name,
                    "risk_class": self.scope.grant.risk_class.value,
                    "authority_scope_schema_id": self.scope.schema_id,
                    "authority_scope_digest": self.scope.digest,
                    "authority_scope": self.scope.payload,
                },
            )
        self.assertIsNone(self.prove())
        # A simultaneously changed setting does not turn absent evidence into a
        # positive rebuild verdict.
        self.assertIsNone(
            self.prove(selected_value=replace(self.selected, settings_revision="changed"))
        )

    def test_missing_projection_grant_is_not_rebuild_evidence(self):
        with self.transactions.transaction():
            self.connection.execute("DELETE FROM scoped_permission_grants")
        self.assertIsNone(self.prove())

    def test_same_source_uncertainty_blocks_compatibility_evidence(self):
        with patch.object(
            SQLiteRelevanceHostProjectionCoordinationStore,
            "get_outcome_unknown_for_source",
            return_value=object(),
        ):
            self.assertIsNone(self.prove())

    def test_corrupt_scope_and_job_cannot_seed_reuse(self):
        with self.transactions.transaction():
            self.connection.execute(
                "UPDATE scoped_permission_grants SET authority_scope_json = '{}' "
            )
        self.assertIsNone(self.prove())
        # Independently check the exact Job join using restored canonical scope.
        with self.transactions.transaction():
            self.connection.execute("DELETE FROM scoped_permission_grants")
        self.persist_scope(self.scope)
        job = self.runtime.get_job(self.record.job_id)
        for absent_or_corrupt in (None, replace(job, payload={})):
            with (
                self.subTest(job=absent_or_corrupt),
                patch.object(SQLiteRuntimeStore, "get_job", return_value=absent_or_corrupt),
            ):
                self.assertIsNone(self.prove())

    def test_wrong_promoted_record_cannot_borrow_scope_evidence(self):
        self.assertIsNone(
            self.prove(promoted_record=replace(self.record, updated_at="2026-09-30T00:00:00Z"))
        )


if __name__ == "__main__":
    unittest.main()
