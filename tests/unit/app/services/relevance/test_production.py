from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.management.settings import (
    PluginSettingsSnapshotResult,
)
from branespace.app.services.relevance.maintenance.contracts import (
    PreparedRelevanceHostProjectionRecovery,
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
    RelevanceHostProjectionSourceAdvanced,
    RelevanceSettingsReviewNeeded,
)
from branespace.app.services.relevance.maintenance.planning import (
    RelevanceHostProjectionPlanner,
)
from branespace.app.services.relevance.query.local_execution import (
    RelevanceHostLocalExecutionUnavailable,
)
from branespace.app.services.relevance.query.settlement_recovery import QuerySettlementRecovery
from branespace.app.services.relevance.runtime.embedding_authority import require_embedding_grant
from branespace.app.services.relevance.runtime.production import (
    _ProductionRelevanceResolver,
    create_production_relevance_composition,
)
from branespace.app.services.relevance.runtime.query_recovery import (
    prepare_query_recovery_revalidation,
)
from branespace.app.services.relevance.sources.coordinates import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID,
    RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
    RelevanceHostLocalSourceCoordinate,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)
from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSchemaArtifact
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_REQUIRED_RISK_CLASS
from branespace.kernel.domain.models.model_embedding_authority import ModelEmbeddingAuthorityScope
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from tests.unit.app.services.relevance._route_fixtures import (
    facets,
    mounted_runtime,
    source,
)


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


class ProductionRelevanceCompositionTests(unittest.TestCase):
    def test_prior_runtime_recovery_failure_keeps_workers_available_and_reporting_incomplete(
        self,
    ) -> None:
        composition = self.lifecycle_composition()
        receipt = composition.query_service._settlement_recovery
        workers = MagicMock()
        failure = RuntimeError("prior-runtime recovery failed")
        workers.recover.side_effect = failure
        with (
            patch.object(composition.query_service, "_recover_prior_runtime_once", workers.recover),
            patch.object(receipt, "start", workers.receipt_start),
            patch.object(receipt, "stop", workers.receipt_stop),
            patch.object(type(composition.maintenance_runtime), "start", workers.maintenance_start),
            patch.object(type(composition.maintenance_runtime), "stop", workers.maintenance_stop),
            self.assertLogs(
                "branespace.app.services.relevance.query.startup_recovery", level="WARNING"
            ),
        ):
            composition.start()
        self.assertEqual(
            workers.mock_calls, [call.recover(), call.receipt_start(), call.maintenance_start()]
        )
        self.assertFalse(composition.query_service._recovered)
        with self.assertRaises(OperationalStatusUnavailable):
            composition.query_service.require_reporting_complete()

    def test_receipt_worker_retries_failed_startup_reconciliation_without_provider_calls(
        self,
    ) -> None:
        with patch(
            "branespace.app.services.relevance.query.preparation.QuerySettlementRecovery",
            side_effect=lambda **options: QuerySettlementRecovery(
                poll_interval_seconds=0.01, **options
            ),
        ):
            composition = self.lifecycle_composition()
        query = composition.query_service
        receipt = query._settlement_recovery
        recover_prior_runtime = query._recover_prior_runtime_once
        retry_entered = Event()
        release_retry = Event()
        reconciled = Event()
        attempts: list[int] = []

        def recover_queries() -> None:
            attempts.append(len(attempts) + 1)
            if len(attempts) == 1:
                raise RuntimeError("initial local reporting write unavailable")
            if len(attempts) == 2:
                retry_entered.set()
                if not release_retry.wait(3):
                    raise RuntimeError("test did not release local recovery")
                raise RuntimeError("first local reporting retry unavailable")
            recover_prior_runtime()
            reconciled.set()

        with (
            patch.object(query, "_recover_prior_runtime_once", side_effect=recover_queries),
            patch.object(
                query,
                "_resolve_host_local_execution_binding",
                side_effect=AssertionError("startup recovery must not invoke a provider"),
            ) as resolve_binding,
            patch.object(
                _ProductionRelevanceResolver,
                "_invoke_planner",
                side_effect=AssertionError("startup recovery must not invoke a planner"),
            ) as invoke_planner,
            patch.object(
                _ProductionRelevanceResolver,
                "_select_embedding",
                side_effect=AssertionError("startup recovery must not select an embedding model"),
            ) as select_embedding,
            patch.object(type(composition.maintenance_runtime), "start") as maintenance_start,
            patch.object(type(composition.maintenance_runtime), "stop") as maintenance_stop,
            self.assertLogs(
                "branespace.app.services.relevance.query.startup_recovery", level="WARNING"
            ),
        ):
            try:
                composition.start()
                maintenance_start.assert_called_once_with()
                self.assertTrue(retry_entered.wait(3), "owned worker did not retry recovery")
                self.assertFalse(query._recovered)
                with self.assertRaises(OperationalStatusUnavailable):
                    query.require_reporting_complete()
                release_retry.set()
                self.assertTrue(reconciled.wait(3), "owned worker did not complete local recovery")
                self.assertTrue(query._recovered)
                self.assertIs(type(query.require_reporting_complete()), int)
            finally:
                release_retry.set()
                composition.stop()
            maintenance_stop.assert_called_once_with(timeout_seconds=None)
            resolve_binding.assert_not_called()
            invoke_planner.assert_not_called()
            select_embedding.assert_not_called()
        self.assertEqual(attempts, [1, 2, 3])
        self.assertEqual(receipt.pending, 0)
        self.assertIsNotNone(receipt._thread)
        self.assertFalse(receipt._thread.is_alive())

    def test_maintenance_start_failure_stops_the_started_receipt_worker(self) -> None:
        composition = self.lifecycle_composition()
        receipt = composition.query_service._settlement_recovery
        workers = MagicMock()
        failure = RuntimeError("maintenance startup failed")
        workers.maintenance_start.side_effect = failure
        with (
            patch.object(composition.query_service, "_recover_prior_runtime_once", workers.recover),
            patch.object(receipt, "start", workers.receipt_start),
            patch.object(receipt, "stop", workers.receipt_stop),
            patch.object(type(composition.maintenance_runtime), "start", workers.maintenance_start),
            self.assertRaises(RuntimeError) as raised,
        ):
            composition.start()
        self.assertIs(raised.exception, failure)
        self.assertEqual(
            workers.mock_calls,
            [call.recover(), call.receipt_start(), call.maintenance_start(), call.receipt_stop()],
        )

    def test_receipt_start_failure_does_not_start_maintenance(self) -> None:
        composition = self.lifecycle_composition()
        receipt = composition.query_service._settlement_recovery
        workers = MagicMock()
        failure = RuntimeError("receipt startup failed")
        workers.receipt_start.side_effect = failure
        with (
            patch.object(composition.query_service, "_recover_prior_runtime_once", workers.recover),
            patch.object(receipt, "start", workers.receipt_start),
            patch.object(receipt, "stop", workers.receipt_stop),
            patch.object(type(composition.maintenance_runtime), "start", workers.maintenance_start),
            self.assertRaises(RuntimeError) as raised,
        ):
            composition.start()
        self.assertIs(raised.exception, failure)
        self.assertEqual(workers.mock_calls, [call.recover(), call.receipt_start()])

    def test_shutdown_failure_does_not_skip_the_other_owned_worker(self) -> None:
        for failed_worker in ("maintenance_stop", "receipt_stop"):
            with self.subTest(failed_worker=failed_worker):
                composition = self.lifecycle_composition()
                receipt = composition.query_service._settlement_recovery
                workers = MagicMock()
                failure = RuntimeError("worker shutdown failed")
                getattr(workers, failed_worker).side_effect = failure
                with (
                    patch.object(receipt, "stop", workers.receipt_stop),
                    patch.object(
                        type(composition.maintenance_runtime), "stop", workers.maintenance_stop
                    ),
                    self.assertRaises(RuntimeError) as raised,
                ):
                    composition.stop()
                self.assertIs(raised.exception, failure)
                self.assertEqual(
                    workers.mock_calls,
                    [call.maintenance_stop(timeout_seconds=None), call.receipt_stop()],
                )

    def lifecycle_composition(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name)
        initialize_selected_core(home)
        return create_production_relevance_composition(
            app_home=home,
            plugin_source_roots=(home,),
            mounted_runtime=mounted_runtime(
                app_home=home,
                source_roots=(home,),
                storage_provider=select_core_storage(home).conversation_storage(),
            ),
        )

    def production_resolver(self):
        planner = self.lifecycle_composition().maintenance_runtime.service._planner
        return planner._complete_provider_plan.__self__

    def test_query_recovery_rechecks_local_dependencies_without_provider_callbacks(self):
        prefix = "branespace.app.services.relevance.runtime.query_recovery."
        binding = SimpleNamespace(
            provider_plugin_id="example.embedding",
            provider_activated_manifest_digest=_digest("a"),
            provider_runtime_artifact_revision=_digest("b"),
            connection_type_id="example.embedding.connection",
            digest=_digest("c"),
        )
        facts = SimpleNamespace(
            settings_revision="1",
            activated_provider=SimpleNamespace(plugin_id="example.vector"),
        )
        selected = SimpleNamespace(binding=binding, facts=facts, authority_scope=object())
        resolver = self.production_resolver()
        resolver._storage = MagicMock()
        resolver._current_planner_facts = MagicMock(return_value=facts)
        resolver._select_embedding = MagicMock(side_effect=AssertionError("no metadata calls"))
        resolver._invoke_planner = MagicMock(side_effect=AssertionError("no planner calls"))
        lifecycle = SimpleNamespace(
            plugin_id=binding.provider_plugin_id,
            state=PluginLifecycleState.ENABLED,
            version="1.0.0",
            updated_at="first",
        )
        activation = SimpleNamespace(
            activated=True,
            version="1.0.0",
            manifest_digest=binding.provider_activated_manifest_digest,
            runtime_artifact_revision=binding.provider_runtime_artifact_revision,
            event_sequence=1,
        )
        initial = {
            "configuration_facts_for_session": (
                (lifecycle,),
                {binding.provider_plugin_id: activation},
            ),
            "plugin_settings_snapshot_result": {"revision": "1"},
            "resolve_global_default_connection_in_session": SimpleNamespace(
                available=True, connection={"connection_id": "first"}
            ),
        }
        with ExitStack() as stack:
            readers = {}
            for name, value in initial.items():
                owner = prefix
                if name == "configuration_facts_for_session":
                    owner = "branespace.app.services.relevance.runtime.planner_facts."
                readers[name] = stack.enter_context(patch(owner + name, return_value=value))
            maintenance = stack.enter_context(
                patch(prefix + "require_relevance_host_projection_maintenance_authorization")
            )
            embedding = stack.enter_context(patch(prefix + "require_embedding_grant"))
            sealed = object()
            scope = object()
            guard = prepare_query_recovery_revalidation(
                resolver=resolver, sealed_route=sealed, selected=selected, maintenance_scope=scope
            )
            self.assertIsNotNone(guard)
            guard()
            maintenance.assert_called_once_with(
                authority_scope=scope,
                storage=resolver._storage.read.return_value.__enter__.return_value,
            )
            embedding.assert_called_once_with(
                caller_plugin_id="example.vector",
                authority_scope=selected.authority_scope,
                binding_digest=binding.digest,
                storage=resolver._storage,
                selected=resolver._storage.read.return_value.__enter__.return_value,
            )
            drift = {
                "lifecycle": (
                    (SimpleNamespace(**{**vars(lifecycle), "updated_at": "second"}),),
                    {binding.provider_plugin_id: activation},
                ),
                "activation": (
                    (lifecycle,),
                    {
                        binding.provider_plugin_id: SimpleNamespace(
                            **{**vars(activation), "event_sequence": 2}
                        )
                    },
                ),
                "plugin_settings_snapshot_result": {"revision": "2"},
                "resolve_global_default_connection_in_session": SimpleNamespace(
                    available=True, connection={"connection_id": "second"}
                ),
            }
            for name, changed in drift.items():
                with self.subTest(dependency=name):
                    reader = (
                        "configuration_facts_for_session"
                        if name in {"lifecycle", "activation"}
                        else name
                    )
                    readers[reader].return_value = changed
                    with self.assertRaises(ValueError):
                        guard()
                    readers[reader].return_value = initial[reader]
            resolver._current_planner_facts.return_value = SimpleNamespace(
                **{**vars(facts), "settings_revision": "2"}
            )
            with self.assertRaises(ValueError):
                guard()
            resolver._current_planner_facts.return_value = facts
            for permission in (maintenance, embedding):
                with self.subTest(permission=permission):
                    permission.side_effect = ValueError("grant revoked")
                    with self.assertRaises(ValueError):
                        guard()
                    permission.side_effect = None
            resolver._select_embedding.assert_not_called()
            resolver._invoke_planner.assert_not_called()

    def test_query_recovery_unreadable_capture_does_not_supply_recovery_proof(self):
        resolver = SimpleNamespace(_app_home=Path("/unused"))
        with patch(
            "branespace.app.services.relevance.runtime.query_recovery.planner_configuration",
            side_effect=OSError("unavailable"),
        ):
            self.assertIsNone(
                prepare_query_recovery_revalidation(
                    resolver=resolver,
                    sealed_route=object(),
                    selected=SimpleNamespace(binding=object()),
                    maintenance_scope=object(),
                )
            )

    def test_old_job_is_retired_before_requiring_new_target_maintenance_permission(self):
        planner = self.lifecycle_composition().maintenance_runtime.service._planner
        item = SimpleNamespace(source_plugin_id="example.records")
        planner._prepare_record_authorization = MagicMock(
            return_value=SimpleNamespace(
                maintenance_authority_scope=SimpleNamespace(digest=_digest("b")),
            )
        )
        planner.complete_authorization_route = MagicMock(
            side_effect=AssertionError("obsolete work must not need a new grant or source reads")
        )
        record = SimpleNamespace(
            authorization=SimpleNamespace(
                payload={
                    "source_plugin_id": item.source_plugin_id,
                    "maintenance_authority_scope_digest": _digest("a"),
                },
                target_generation=SimpleNamespace(generation=1),
            )
        )
        grant = MagicMock(side_effect=AssertionError("obsolete work must not read the new grant"))
        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            planner.prepare_for_record(record, require_maintenance_authorization=grant)
        grant.assert_not_called()
        planner.complete_authorization_route.assert_not_called()

    def test_stale_settings_are_actionable_without_weakening_active_release_matching(self) -> None:
        home = Path("/tmp/relevance-settings-review")
        runtime = mounted_runtime(app_home=home)
        resolver = object.__new__(_ProductionRelevanceResolver)
        resolver._app_home = home
        resolver._plugin_source_roots = ()
        resolver._mounted_runtime = runtime
        artifact = PluginSettingsSchemaArtifact(
            plugin_id="example.vector",
            plugin_version="1.2.3",
            manifest_digest=_digest("a"),
            schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["mode"],
                "properties": {"mode": {"type": "string", "minLength": 1, "maxLength": 32}},
            },
        )
        activated = SimpleNamespace(
            plugin_id=artifact.plugin_id,
            version=artifact.plugin_version,
            manifest_digest=artifact.manifest_digest,
        )
        resolver._planner_facet = MagicMock()
        resolver._eligible_embedding_targets = MagicMock(return_value=())
        current = PluginSettingsSnapshotResult(
            plugin_id=artifact.plugin_id,
            plugin_version=artifact.plugin_version,
            manifest_digest=artifact.manifest_digest,
            revision="saved-revision",
            settings={"mode": "unchanged"},
            created_at="",
            updated_at="",
        )
        prefix = "branespace.app.services.relevance.runtime.production."
        with patch(prefix + "read_planner_configuration") as configuration:
            for stale in (
                replace(current, plugin_version="1.2.2"),
                replace(current, manifest_digest=_digest("b")),
            ):
                with self.subTest(stale_version=stale.plugin_version):
                    configuration.return_value = activated, artifact, stale
                    with self.assertRaises(RelevanceSettingsReviewNeeded) as raised:
                        resolver._current_planner_facts(MagicMock())
                    self.assertEqual(raised.exception.review.plugin_id, artifact.plugin_id)
                    self.assertEqual(raised.exception.review.saved_version, stale.plugin_version)
                    resolver._eligible_embedding_targets.assert_not_called()
            configuration.return_value = activated, artifact, current
            facts = resolver._current_planner_facts(MagicMock())
            self.assertEqual(facts.validated_settings, current.settings)
            configuration.return_value = (
                activated,
                replace(artifact, manifest_digest=_digest("c")),
                current,
            )
            with self.assertRaises(ValueError):
                resolver._current_planner_facts(MagicMock())

    def test_only_missing_or_revoked_model_grants_allow_a_new_authorization(self) -> None:
        scope = ModelEmbeddingAuthorityScope.from_parts(
            provider_id="example.embedding",
            provider_plugin_id="example.models",
            provider_class="local_runtime",
            model_id="local-model",
            vector_space_digest=_digest("b"),
            data_egress_class="local_process",
            connection_type_id=None,
        )
        record = ScopedPermissionGrantRecord(
            caller_plugin_id="example.relevance",
            capability_name="model.embed",
            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            granted_by="test",
            granted_at="2026-09-22T00:00:00Z",
        )
        storage = MagicMock()
        reader = storage.read.return_value.__enter__.return_value.permission_record
        request = dict(
            storage=storage,
            caller_plugin_id=record.caller_plugin_id,
            authority_scope=scope,
            binding_digest=_digest("c"),
        )
        for missing in (
            None,
            replace(
                record,
                status=ScopedPermissionGrantStatus.REVOKED,
                revoked_at="2026-09-22T00:01:00Z",
            ),
        ):
            reader.return_value = missing
            with (
                self.subTest(missing=missing is None),
                self.assertRaises(RelevanceEmbeddingPermissionNeeded),
            ):
                require_embedding_grant(**request)
        reader.return_value = record
        require_embedding_grant(**request)
        for invalid in ((), object(), replace(record, caller_plugin_id="different.caller")):
            reader.return_value = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                require_embedding_grant(**request)
        reader.side_effect = ScopedPermissionGrantReadError("private registry detail")
        with self.assertRaises(ScopedPermissionGrantReadError):
            require_embedding_grant(**request)

    def test_factory_shares_one_exact_resolver_across_query_and_maintenance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            initialize_selected_core(home)
            runtime = mounted_runtime(
                app_home=home,
                source_roots=(home,),
                storage_provider=select_core_storage(home).conversation_storage(),
            )

            composition = create_production_relevance_composition(
                app_home=home,
                plugin_source_roots=(home,),
                mounted_runtime=runtime,
            )

        query_resolver = composition.query_service._resolve_host_local_execution_binding
        maintenance_preplan = (
            composition.maintenance_runtime.service._planner._resolve_embedding_preplan
        )
        maintenance_completion = (
            composition.maintenance_runtime.service._planner._complete_provider_plan
        )
        self.assertIs(composition.authorization_ceremony._inspector, composition.query_service)
        self.assertIs(
            composition.maintenance_authorization_ceremony._storage,
            composition.maintenance_authorization_ceremony._planner._storage,
        )
        query_storage = composition.query_service._projection_storage
        for storage in (
            composition.maintenance_runtime.service._storage,
            composition.maintenance_runtime.service._planner._storage,
            composition.maintenance_runtime.service._worker_invoker._storage,
        ):
            self.assertIs(storage.provider, query_storage.provider)
            self.assertEqual(storage.history, query_storage.history)
        self.assertIs(
            composition.maintenance_runtime.service._job_custody._storage.provider,
            composition.query_service._storage_provider,
        )
        self.assertIs(query_resolver.__self__, maintenance_preplan.__self__)
        self.assertEqual(
            composition.query_service._host_local_maintenance_pending,
            composition.maintenance_runtime.incremental_maintenance_pending,
        )
        self.assertFalse(composition.maintenance_runtime.snapshot.running)
        self.assertIs(maintenance_completion.__self__, maintenance_preplan.__self__)
        self.assertIs(
            composition.maintenance_authorization_ceremony._planner._resolve_embedding_preplan.__self__,
            maintenance_preplan.__self__,
        )
        self.assertIs(
            composition.maintenance_authorization_ceremony._planner._complete_provider_plan.__self__,
            maintenance_preplan.__self__,
        )

    def test_projection_item_bound_counts_each_live_record_per_matching_facet(
        self,
    ) -> None:
        first_facet = replace(
            facets()[0],
            material_selector="/name",
            presentable_source_relation_type="example.record.has_version",
        )
        second_facet = replace(
            first_facet,
            facet_id="example.record.summary",
            material_selector="/summary",
        )
        activated_source = source(semantic_facets=(first_facet, second_facet))
        activated_record = _activated_record()
        coordinate = _coordinate(activated_source)
        resolver = object.__new__(_ProductionRelevanceResolver)
        storage = MagicMock()
        store = storage.source.domain_records
        store.count_active_records_for_declarations.return_value = (3000,)
        item_bound = resolver._source_item_upper_bound(
            source=activated_source,
            activated_records=(activated_record,),
            source_coordinate=coordinate,
            storage=storage,
        )

        self.assertEqual(item_bound, 6000)
        self.assertGreater(item_bound, 4096)
        store.count_active_records_for_declarations.assert_called_once_with(
            declaring_plugin_id="example.records",
            declaration_identities=(
                (
                    activated_record.declaration.record_type_id,
                    activated_record.declaration_digest,
                ),
            ),
            expected_corpus_revision=12,
        )

    def test_recovery_preparation_never_resolves_provider_or_embedding_plan(self) -> None:
        planner = object.__new__(RelevanceHostProjectionPlanner)
        source_value = MagicMock(source_plugin_id="example.records")
        selected = MagicMock()
        sealed_route = MagicMock()
        coordinate = MagicMock()
        activated_provider = MagicMock()
        worker = MagicMock()
        record = MagicMock()
        record.authorization.payload = {"source_plugin_id": "example.records"}
        planner.source_catalogs = MagicMock(
            return_value=((source_value,), {"example.records": (MagicMock(),)})
        )
        planner._prepare_route_identity = MagicMock(
            return_value=(selected, sealed_route, coordinate)
        )
        planner._activated_provider_for_route = MagicMock(return_value=activated_provider)
        planner._worker_for_route = MagicMock(return_value=worker)
        planner._resolve_embedding_preplan = MagicMock(
            side_effect=AssertionError("provider/model plan must not run during recovery")
        )
        planner._complete_provider_plan = MagicMock(
            side_effect=AssertionError("provider/model plan must not run during recovery")
        )

        with patch(
            "branespace.app.services.relevance.maintenance.planning.record_matches_recovery",
            return_value=True,
        ):
            result = planner.prepare_recovery_for_record(record)

        self.assertIsInstance(result, PreparedRelevanceHostProjectionRecovery)
        self.assertIs(result.activated_provider, activated_provider)
        self.assertIs(result.worker, worker)
        planner._resolve_embedding_preplan.assert_not_called()
        planner._complete_provider_plan.assert_not_called()

    def test_missing_maintenance_grant_stops_before_source_count_or_ranking(self) -> None:
        resolver = self.production_resolver()
        selected = MagicMock()
        resolver._revalidate_embedding_preplan = MagicMock(return_value=selected)
        resolver._source_item_upper_bound = MagicMock(
            side_effect=AssertionError("source rows must not be counted without authority")
        )
        resolver._ranking_request = MagicMock(
            side_effect=AssertionError("ranking must not run without authority")
        )
        resolver._invoke_planner = MagicMock(
            side_effect=AssertionError("provider must not run without authority")
        )

        def deny(storage) -> None:
            storage.source.session.require_coherent_read()
            raise RelevanceHostProjectionMaintenanceUnavailable("maintenance permission is needed")

        source_value = MagicMock(source_plugin_id="example.records")
        sealed_route = MagicMock()
        sealed_route.dataset.source_plugin_id = "example.records"
        with self.assertRaisesRegex(
            RelevanceHostProjectionMaintenanceUnavailable,
            "maintenance permission is needed",
        ):
            resolver.complete_provider_plan(
                source=source_value,
                activated_records=(),
                sealed_route=sealed_route,
                source_coordinate=MagicMock(),
                generation=1,
                embedding_preplan=MagicMock(),
                require_maintenance_authorization=deny,
            )

        resolver._source_item_upper_bound.assert_not_called()
        resolver._ranking_request.assert_not_called()
        resolver._invoke_planner.assert_not_called()

    def test_source_mutation_between_coordinate_and_count_is_safe_replanning(self):
        resolver = self.production_resolver()
        activated_source = source(
            semantic_facets=(
                replace(
                    facets()[0],
                    material_selector="/name",
                    presentable_source_relation_type="example.record.has_version",
                ),
            )
        )
        coordinate = replace(_coordinate(activated_source), corpus_revision=0)
        selected = MagicMock()
        resolver._revalidate_embedding_preplan = MagicMock(return_value=selected)
        resolver._ranking_request = MagicMock()
        resolver._invoke_planner = MagicMock()
        sealed_route = MagicMock()
        sealed_route.dataset.source_plugin_id = activated_source.source_plugin_id
        # Another source transaction commits after coordinate capture, before the
        # production resolver opens its independent, revision-fenced count read.
        provider = select_core_storage(resolver._app_home).conversation_storage()
        with provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="example.record.changed",
                actor_id="test",
                source="kernel.domain_records",
                payload={"schema_version": 1},
            )
            session.domain_records.advance_corpus_revision(
                source_event_sequence=event.sequence,
            )
        with self.assertRaisesRegex(
            RelevanceHostProjectionSourceAdvanced,
            "source corpus advanced",
        ):
            resolver.complete_provider_plan(
                source=activated_source,
                activated_records=(_activated_record(),),
                sealed_route=sealed_route,
                source_coordinate=coordinate,
                generation=1,
                embedding_preplan=MagicMock(),
                require_maintenance_authorization=lambda storage: (
                    storage.source.session.require_coherent_read()
                ),
            )
        resolver._ranking_request.assert_not_called()
        resolver._invoke_planner.assert_not_called()
        with resolver._storage.read() as storage:
            self.assertEqual(
                resolver._source_item_upper_bound(
                    source=activated_source,
                    activated_records=(_activated_record(),),
                    source_coordinate=replace(coordinate, corpus_revision=1),
                    storage=storage,
                ),
                0,
            )

    def test_ranking_revalidation_rejects_same_space_target_or_binding_drift(
        self,
    ) -> None:
        resolver = object.__new__(_ProductionRelevanceResolver)
        expected_descriptor = MagicMock()
        selected = MagicMock()
        selected.target.digest = _digest("1")
        selected.binding.digest = _digest("2")
        resolver._select_embedding = MagicMock(return_value=selected)
        resolver._ranking_request = MagicMock()
        resolver._invoke_planner = MagicMock()

        for field_name, target_digest, binding_digest in (
            ("embedding target", _digest("3"), _digest("2")),
            ("embedding binding", _digest("1"), _digest("4")),
        ):
            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    RuntimeError,
                    "embedding target is no longer current",
                ),
            ):
                resolver._revalidate_ranking(
                    sealed_route=MagicMock(),
                    source_coordinate=MagicMock(),
                    generation=1,
                    expected_descriptor=expected_descriptor,
                    expected_target_digest=target_digest,
                    expected_binding_digest=binding_digest,
                )
        resolver._ranking_request.assert_not_called()
        resolver._invoke_planner.assert_not_called()

    def test_query_binding_requires_maintenance_grant_at_open_and_release(self) -> None:
        resolver = self.production_resolver()
        resolver._storage = MagicMock()
        selected = MagicMock()
        selected.facts.runtime_snapshot = resolver._mounted_runtime.loading_result_for_host(
            app_home=resolver._app_home, source_roots=resolver._plugin_source_roots
        )
        selected.target.digest = _digest("1")
        selected.binding.digest = _digest("2")
        selected.binding.payload = {"binding": "exact"}
        selected.authority_scope = MagicMock()
        resolver._revalidate_ranking = MagicMock(return_value=selected)
        resolver._ranking_request = MagicMock()
        resolver._invoke_planner = MagicMock()
        promoted = MagicMock()
        promoted.authorization.target_generation.generation = 2
        promoted.authorization.payload = {
            "embedding_target_digest": _digest("1"),
            "embedding_binding_digest": _digest("2"),
        }
        resolver._invoke_planner.return_value.ranking_descriptor = promoted.ranking_descriptor
        local_guard = MagicMock()
        scope = MagicMock()
        scope.digest = _digest("3")
        scope.payload = {"scope": "exact"}
        binding = MagicMock()
        activated_source = source()
        sealed_route = MagicMock()

        with (
            patch(
                "branespace.app.services.relevance.runtime.query_binding."
                "resolve_current_activated_relevance_source",
                return_value=activated_source,
            ) as current_source,
            patch.object(resolver, "_embedding_preplan", return_value=MagicMock()),
            patch(
                "branespace.app.services.relevance.runtime.query_binding._PresealedModelEmbeddingChild",
                return_value=MagicMock(),
            ),
            patch(
                "branespace.app.services.relevance.runtime.query_binding."
                "build_relevance_host_projection_maintenance_authority_scope",
                return_value=scope,
            ),
            patch(
                "branespace.app.services.relevance.runtime.query_binding."
                "require_relevance_host_projection_maintenance_authorization",
            ) as require_authorization,
            patch(
                "branespace.app.services.relevance.runtime.query_binding."
                "prepare_relevance_host_local_query_execution_binding",
                return_value=binding,
            ) as prepare_binding,
            patch(
                "branespace.app.services.relevance.runtime.query_binding."
                "prepare_query_recovery_revalidation",
                return_value=local_guard,
            ),
        ):
            result = resolver.resolve_query_binding(
                sealed_route=sealed_route,
                source_coordinate=_coordinate(source()),
                promoted_record=promoted,
            )
            self.assertIs(result, binding)
            current_source.assert_called_once_with(
                app_home=resolver._app_home,
                plugin_source_roots=resolver._plugin_source_roots,
                source_plugin_id=sealed_route.dataset.source_plugin_id,
                source_plugin_version=sealed_route.source_plugin_version,
                source_manifest_digest=sealed_route.source_manifest_digest,
                source_runtime_artifact_revision=sealed_route.source_runtime_artifact_revision,
                storage_session=resolver._storage.open.return_value.__enter__.return_value.source.session,
                _activation_candidates=selected.facts.runtime_snapshot._publication_metadata.materialize_activation_candidates(),
            )
            self.assertEqual(
                prepare_binding.call_args.kwargs["semantic_facets"],
                activated_source.semantic_facets,
            )
            self.assertIs(
                prepare_binding.call_args.kwargs["_mounted_runtime"], resolver._mounted_runtime
            )
            self.assertEqual(require_authorization.call_count, 1)
            self.assertIs(
                require_authorization.call_args.kwargs["storage"],
                resolver._storage.open.return_value.__enter__.return_value,
            )

            revalidate_operation_authority = prepare_binding.call_args.kwargs[
                "revalidate_operation_authority"
            ]
            revalidate_release_currentness = prepare_binding.call_args.kwargs[
                "revalidate_release_currentness"
            ]
            revalidate_operation_authority()
            self.assertEqual(require_authorization.call_count, 2)
            self.assertEqual(resolver._revalidate_ranking.call_count, 1)
            revalidate_release_currentness()
            self.assertEqual(local_guard.call_count, 2)
            self.assertEqual(resolver._revalidate_ranking.call_count, 1)
            for _ in range(3):
                revalidate_release_currentness()
            self.assertEqual(resolver._revalidate_ranking.call_count, 1)
            self.assertEqual(resolver._invoke_planner.call_count, 4)
            local_guard.side_effect = [None, ValueError("connection changed during planner")]
            with self.assertRaises(ValueError):
                revalidate_release_currentness()
            local_guard.side_effect = None
            resolver._invoke_planner.return_value.ranking_descriptor = object()
            with self.assertRaisesRegex(RuntimeError, "plan is no longer current"):
                revalidate_release_currentness()
            resolver._invoke_planner.return_value.ranking_descriptor = promoted.ranking_descriptor
            require_authorization.side_effect = RelevanceHostProjectionMaintenanceUnavailable(
                "maintenance permission revoked"
            )
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                revalidate_operation_authority()
            local_guard.side_effect = RelevanceHostProjectionMaintenanceUnavailable(
                "embedding dependency changed"
            )
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                revalidate_release_currentness()
            self.assertEqual(resolver._invoke_planner.call_count, 6)
            require_authorization.side_effect = None
            current_source.side_effect = ValueError("source unavailable")
            prepare_binding.reset_mock()
            with self.assertRaises(RelevanceHostLocalExecutionUnavailable):
                resolver.resolve_query_binding(
                    sealed_route=sealed_route,
                    source_coordinate=_coordinate(activated_source),
                    promoted_record=promoted,
                )
            prepare_binding.assert_not_called()

        resolver._revalidate_ranking.assert_called()


def _activated_record() -> ActivatedDomainRecordType:
    declaration = DomainRecordTypeDeclaration(
        record_type_id="example.record.v1",
        stable_brane_type="example.record",
        version_brane_type="example.record.version",
        has_version_relation_type="example.record.has_version",
        version_content_relation_type="example.record.has_content",
        created_event_type="example.record.created",
        replaced_event_type="example.record.replaced",
        tombstoned_event_type="example.record.tombstoned",
        record_schema_id="example.record.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "summary": {"type": "string"},
            },
            "required": ["name", "summary"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/name",
            summary_fields=("/summary",),
        ),
        semantic_fields=("/name", "/summary"),
    )
    return ActivatedDomainRecordType(
        declaring_plugin_id="example.records",
        declaration_digest=domain_record_declaration_digest(
            "example.records",
            declaration,
        ),
        declaration=declaration,
        presentations=(),
    )


def _coordinate(activated_source) -> RelevanceHostLocalSourceCoordinate:
    facet_set = RelevanceHostProjectionFacetSet.from_declarations(
        source_plugin_id=activated_source.source_plugin_id,
        declarations=tuple(
            RelevanceHostProjectionFacetDeclaration(
                facet_id=facet.facet_id,
                facet_declaration_digest=_digest(str(index)),
            )
            for index, facet in enumerate(activated_source.semantic_facets, start=1)
        ),
    )
    return RelevanceHostLocalSourceCoordinate(
        schema_id=RELEVANCE_HOST_LOCAL_SOURCE_COORDINATE_SCHEMA_ID,
        schema_version=1,
        source_authority_id=CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
        source_corpus_id=CORE_LOCAL_DOMAIN_RECORD_SOURCE_CORPUS_ID,
        privacy_scope_digest=_digest("3"),
        tenant_scope_digest=_digest("4"),
        corpus_revision=12,
        maintenance_authority_scope_digest=_digest("5"),
        authority_binding_digest=_digest("6"),
        facet_set=facet_set,
    )


if __name__ == "__main__":
    unittest.main()
