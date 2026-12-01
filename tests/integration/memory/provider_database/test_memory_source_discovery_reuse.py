from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins import sources as source_queries
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle import queries as lifecycle_queries
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.mounted import mounted_currentness
from branespace.app.services.memory.operation_coordination.plans import currentness, preparation
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
    _observe_contract_identity,
    _recall_contract_identity,
)
from branespace.app.services.memory.provider_databases import queries
from branespace.app.services.memory.provider_databases.commands import (
    _open_memory_profile_provider_database,
)
from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MemoryProviderDatabaseMigration,
    seal_memory_provider_database_binding,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _dependent_selections,
    _model_call_count,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
    _activation,
    _total_calls,
)
from tests.support.memory.profiles.profile_routes import _profile_route_and_provider
from tests.support.memory.providers.provider_database import (
    MemoryDatabaseFacetFixture,
    _drift_memory_contract_package,
    _exact_route,
    _profile_currentness,
    selected_corpus_binding,
)


@contextmanager
def _count_discoveries():
    roots_seen = []

    def discover(roots):
        roots = tuple(roots)
        roots_seen.append(roots)
        return discover_source_plugins(roots)

    with ExitStack() as stack:
        for module in (currentness, preparation, queries, source_queries):
            if hasattr(module, "discover_source_plugins"):
                stack.enter_context(patch.object(module, "discover_source_plugins", discover))
        yield roots_seen


def _prepare(fixture, selection, role):
    dependency = selection.dependency.retention_inference
    source, evidence = _profile_route_and_provider(
        fixture,
        capability_name=f"memory.{role}",
        contract_identity=(
            _observe_contract_identity() if role == "observe" else _recall_contract_identity()
        ),
        provider_id=selection.provider_id,
        retention_inference=dependency,
    )
    provider = currentness._capture_memory_provider_runtime_currentness(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        source=source,
        evidence=evidence,
    )
    retention = None
    if dependency is not None:
        retention = currentness._capture_memory_retention_inference_currentness(
            runtime_snapshot=fixture.runtime,
            provider_currentness=provider,
            owner_activation=evidence.provider_activation,
            dependency=dependency,
        )
    child = (
        selection.dependency.document_embedding
        if role == "observe"
        else selection.dependency.query_embedding
    )
    kwargs = dict(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_activation=_activation(fixture, CALLER_PLUGIN_ID),
        provider_currentness=provider,
        retention_currentness=retention,
        sealed_embedding_binding=None if child is None else child.binding,
    )
    prepare = getattr(preparation, f"_prepare_memory_{role}_profile_participant")
    participant = prepare(selection=selection, **kwargs)
    return kwargs | {"participant": participant}


def _measure_boundary_counts(root):
    fixture, model_log = _build_dependency_fixture(root, with_memory_provider_database=False)
    observe, recall = _dependent_selections(fixture)
    prepared = {
        role: _prepare(fixture, selection, role)
        for role, selection in (("observe", observe), ("recall", recall))
    }
    counts = {}
    for role, kwargs in prepared.items():
        with _count_discoveries() as calls:
            preparation._require_prepared_memory_profile_participant_current(**kwargs)
        counts[f"prepared_{role}"] = len(calls)
    kwargs = prepared["observe"]
    with _count_discoveries() as calls:
        currentness._revalidate_memory_retention_inference_currentness(
            runtime_snapshot=fixture.runtime,
            provider_currentness=kwargs["provider_currentness"],
            owner_activation=observe.dependency.owner_activation,
            dependency=observe.dependency.retention_inference,
            currentness=kwargs["retention_currentness"],
        )
    counts["retention"] = len(calls)
    with _count_discoveries() as calls:
        for _ in range(3):
            preparation._require_prepared_memory_profile_participant_current(**kwargs)
    counts["three_separate_observe_checks"] = len(calls)
    mounted = mount_plugin_runtime(
        home=fixture.app_home, source_roots=(fixture.source_root,), loading_result=fixture.runtime
    )
    try:
        with _count_discoveries() as calls:
            queries._resolve_current_memory_profile_provider_database_evidence(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=mounted,
                provider_currentness=kwargs["provider_currentness"],
            )
        counts["provider_database"] = len(calls)
    finally:
        asyncio.run(mounted.stop())
    assert _total_calls(fixture) == 0
    assert _model_call_count(model_log) == 0
    return counts


class MemorySourceDiscoveryReuseTests(unittest.TestCase):
    def test_database_evidence_reads_only_selected_activation_despite_catalog_growth(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = root / ".branespace"
        initialize_selected_core(home)
        selected = self.enterContext(select_core_storage(home))
        fixture = self.enterContext(
            MemoryDatabaseFacetFixture(
                root,
                storage_provider=selected.conversation_storage(),
            )
        )
        provider = fixture.add_provider("selected_evidence")
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        original = lifecycle_queries.configuration_facts_for_session
        observed = []

        def acquire(*args, **kwargs):
            with meter.measure(f"selected_activation_{len(observed)}"):
                result = original(*args, **kwargs)
            observed.append(result)
            return result

        for count in (1, 4):
            if count > 1:
                for index in range(count - 1):
                    fixture.add_provider(f"unrelated_evidence_{index}")
            mounted = fixture.mount()
            with (
                meter.enabled(),
                patch.object(lifecycle_queries, "configuration_facts_for_session", acquire),
            ):
                fixture.prepare(mounted, provider)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(len(observed), 2)
        for lifecycle, _ in observed:
            self.assertEqual(tuple(record.plugin_id for record in lifecycle), (provider.plugin_id,))
        counts = [
            report["windows"][f"selected_activation_{i}"]["product"]["execute"] for i in range(2)
        ]
        self.assertGreater(counts[0], 0)
        self.assertEqual(counts[0], counts[1])

    def _database_preparation(self, suffix="release_reuse"):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = self.enterContext(MemoryDatabaseFacetFixture(root))
        provider = fixture.add_provider(suffix)
        mounted = fixture.mount()
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        proof = _profile_currentness(fixture, mounted, provider, _exact_route(mounted, provider))
        self.assertIsNotNone(proof._published)
        prepared = queries._prepare_memory_profile_provider_database(
            home=fixture.app_home,
            plugin_source_roots=fixture.source_roots,
            mounted_runtime=mounted,
            provider_currentness=proof,
            operation_binding_digest="sha256:" + "a" * 64,
        )
        return fixture, provider, mounted, prepared

    def test_database_preparation_rejects_private_migrations_without_reading_sql(self):
        fixture, provider, mounted, prepared = self._database_preparation("retired_sql")
        relative = "migrations/001_retired.sql"
        sql_file = provider.plugin_dir / relative
        sql_file.parent.mkdir()
        sql_file.write_text("CREATE TABLE retired_fixture (value TEXT);\n")
        activated_manifests = queries.currently_activated_plugin_manifests
        read_text = Path.read_text
        reads = []

        def with_retired_declaration(**kwargs):
            return tuple(
                replace(record, manifest=replace(record.manifest, migrations=(relative,)))
                if record.plugin_id == provider.plugin_id
                else record
                for record in activated_manifests(**kwargs)
            )

        currentness = prepared._provider_currentness
        participant, source, discovery = currentness._published
        records = tuple(
            replace(record, manifest=replace(record.manifest, migrations=(relative,)))
            if record.manifest.id == provider.plugin_id
            else record
            for record in source.records
        )
        self.assertEqual(
            [
                record.manifest.migrations
                for record in records
                if record.manifest.id == provider.plugin_id
            ],
            [(relative,)],
        )
        profile_with_migration = replace(
            currentness,
            _published=(participant, replace(source, records=records), discovery),
        )

        def observe_read(path, *args, **kwargs):
            if path == sql_file:
                reads.append(path)
            return read_text(path, *args, **kwargs)

        with (
            patch.object(queries, "currently_activated_plugin_manifests", with_retired_declaration),
            patch.object(Path, "read_text", observe_read),
        ):
            for role in ("ordinary", "profile"):
                with self.subTest(role=role):
                    with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
                        if role == "ordinary":
                            fixture.prepare(mounted, provider)
                        else:
                            queries._prepare_memory_profile_provider_database(
                                home=fixture.app_home,
                                plugin_source_roots=fixture.source_roots,
                                mounted_runtime=mounted,
                                provider_currentness=profile_with_migration,
                                operation_binding_digest=prepared._operation_binding_digest,
                            )
                    self.assertEqual(reads, [])
        self.assertFalse(provider.marker_path.exists())

    def test_prepared_database_reuses_release_with_fresh_route_and_empty_migration_set(self):
        fixture, provider, _, prepared = self._database_preparation()
        with ExitStack() as stack:
            for name in (
                "_memory_database_configuration_facts",
                "discover_activation_manifest_candidates",
                "verify_plugin_runtime_artifact_stage",
                "_require_current_memory_contract_package_and_reference",
            ):
                stack.enter_context(patch.object(queries, name, side_effect=AssertionError(name)))
            live = stack.enter_context(
                patch.object(
                    queries,
                    "_inspect_memory_provider_runtime_currentness_for_host",
                    wraps=queries._inspect_memory_provider_runtime_currentness_for_host,
                )
            )
            for _ in range(5):
                queries._revalidate_prepared_memory_profile_provider_database(prepared)
            self.assertEqual(live.call_count, 5)
            _drift_memory_contract_package(fixture)
            (provider.plugin_dir / "runtime.py").write_text("unloaded source edit")
            with _open_memory_profile_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                retained = operation.provider_context
                self.assertEqual(
                    retained.with_transaction(lambda database: database.snapshot().generation),
                    None,
                )
        with self.assertRaises(MemoryCorpusUnavailable):
            retained.with_transaction(lambda _database: None)
        self.assertFalse(provider.marker_path.exists())

    def test_prepared_database_change_back_and_publication_loss_remain_invalid(self):
        fixture, provider, _, prepared = self._database_preparation("release_change_back")
        for change in (disable_plugin, enable_plugin):
            change(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                plugin_source_roots=fixture.source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
            queries._revalidate_prepared_memory_profile_provider_database(prepared)
        self.assertFalse(provider.marker_path.exists())

        _, provider, mounted, prepared = self._database_preparation("release_lost")
        with (
            patch.object(
                mounted_currentness,
                "read_profile_preparation_changes",
                side_effect=ProfilePreparationChangesUnavailable("unreadable"),
            ),
            self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable),
        ):
            queries._revalidate_prepared_memory_profile_provider_database(prepared)
        queries._revalidate_prepared_memory_profile_provider_database(prepared)
        publication = mounted.loading_result._publication_metadata
        try:
            object.__setattr__(mounted.loading_result, "_publication_metadata", None)
            with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
                queries._revalidate_prepared_memory_profile_provider_database(prepared)
        finally:
            object.__setattr__(mounted.loading_result, "_publication_metadata", publication)
        with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
            queries._revalidate_prepared_memory_profile_provider_database(prepared)
        self.assertFalse(provider.marker_path.exists())

    def test_prepared_database_rejects_foreign_release_and_changed_binding(self):
        _, _, _, prepared = self._database_preparation("release_selected")
        _, _, _, foreign = self._database_preparation("release_foreign")
        values = {
            name: getattr(prepared.binding, name)
            for name in (
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "plugin_version",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "activation_event_id",
                "operation_binding_digest",
                "migrations",
            )
        }
        for changed in (
            replace(prepared, _release_evidence=foreign._release_evidence),
            replace(
                prepared,
                binding=seal_memory_provider_database_binding(
                    **(values | {"activation_event_id": "00000000-0000-4000-8000-000000000001"})
                ),
            ),
            replace(
                prepared,
                binding=seal_memory_provider_database_binding(
                    **(
                        values
                        | {
                            "migrations": (
                                MemoryProviderDatabaseMigration(
                                    "migrations/001_memory.sql", "f" * 64
                                ),
                            )
                        }
                    )
                ),
            ),
        ):
            with (
                self.subTest(changed=changed),
                self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable),
            ):
                queries._revalidate_prepared_memory_profile_provider_database(changed)
        release = prepared._release_evidence
        for changes in (
            {"evidence": replace(release.evidence, activation_event_id="other")},
            {"evidence": replace(release.evidence, plugin_version="99.0.0")},
            {"publication": object()},
        ):
            with self.assertRaises(TypeError):
                replace(release, **changes)
        for copying in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copying(release)
        # Exposed evidence is detached; changing it cannot coordinate a forged
        # release and binding.
        exposed = release.evidence
        object.__setattr__(exposed, "activation_event_id", "other")
        self.assertEqual(release.evidence.activation_event_id, prepared.binding.activation_event_id)
        queries._revalidate_prepared_memory_profile_provider_database(prepared)

    def test_unrelated_private_file_does_not_control_selected_corpus_custody(self):
        for mutation in ("contents", "replacement"):
            fixture, provider, _, prepared = self._database_preparation("release_" + mutation)
            path = fixture.app_home / "data" / "plugins" / provider.plugin_id / "plugin.sqlite3"
            self.assertFalse(path.exists())
            with self.subTest(mutation=mutation):
                with _open_memory_profile_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                ) as operation:
                    context = operation.provider_context
                    context.with_transaction(lambda database: database.reserve())
                    context.with_transaction(lambda database: database.decline())
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b"Unrelated synthetic file, not a database")
                    if mutation == "contents":
                        path.write_bytes(b"Unrelated changed contents")
                    else:
                        replacement = path.with_name("replacement.sqlite3")
                        replacement.write_bytes(b"Unrelated replacement contents")
                        replacement.replace(path)
                    self.assertEqual(
                        context.with_transaction(
                            lambda database: database.observation().disposition
                        ),
                        "declined",
                    )
                self.assertTrue(operation.snapshot.revoked)

    def test_unpublished_database_preparation_never_acquires_release_reuse(self):
        fixture, provider, mounted, published = self._database_preparation("release_legacy")
        runtime = mounted.loading_result
        publication = runtime._publication_metadata
        try:
            object.__setattr__(runtime, "_publication_metadata", None)
            proof = _profile_currentness(
                fixture, mounted, provider, _exact_route(mounted, provider)
            )
            self.assertIsNone(proof._published)
            with patch.object(
                lifecycle_queries,
                "configuration_facts_for_session",
                side_effect=AssertionError("unpublished runtime read selected storage"),
            ) as facts:
                for _ in range(3):
                    with self.assertRaises(
                        queries.MemoryProviderDatabaseFacetUnavailable
                    ) as failure:
                        queries._prepare_memory_profile_provider_database(
                            home=fixture.app_home,
                            plugin_source_roots=fixture.source_roots,
                            mounted_runtime=mounted,
                            provider_currentness=proof,
                            operation_binding_digest=published._operation_binding_digest,
                        )
                    self.assertIsNone(failure.exception.__cause__)
                facts.assert_not_called()
        finally:
            object.__setattr__(runtime, "_publication_metadata", publication)
        queries._revalidate_prepared_memory_profile_provider_database(published)
        self.assertFalse(provider.marker_path.exists())

    def test_unreadable_publication_evidence_never_retains_positive_currentness(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture, model_log = _build_dependency_fixture(Path(tmpdir))
            resources.enter_context(fixture.runtime)
            _, recall = _dependent_selections(fixture)
            prepared = _prepare(fixture, recall, "recall")
            with (
                patch.object(
                    mounted_currentness,
                    "read_profile_preparation_changes",
                    side_effect=ProfilePreparationChangesUnavailable("unreadable"),
                ),
                self.assertRaises(MemoryOperationPlanError),
            ):
                preparation._require_prepared_memory_profile_participant_current(**prepared)
            preparation._require_prepared_memory_profile_participant_current(**prepared)
            publication = fixture.runtime._publication_metadata
            try:
                object.__setattr__(fixture.runtime, "_publication_metadata", None)
                with self.assertRaises(MemoryOperationPlanError):
                    preparation._require_prepared_memory_profile_participant_current(**prepared)
            finally:
                object.__setattr__(fixture.runtime, "_publication_metadata", publication)
            with self.assertRaises(MemoryOperationPlanError):
                preparation._require_prepared_memory_profile_participant_current(**prepared)
            self.assertEqual(_total_calls(fixture), 0)
            self.assertEqual(_model_call_count(model_log), 0)

    def test_published_definition_checks_reuse_source_discovery_across_boundaries(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertEqual(
                _measure_boundary_counts(Path(tmpdir)),
                {
                    "prepared_observe": 0,
                    "prepared_recall": 0,
                    "retention": 0,
                    "three_separate_observe_checks": 0,
                    "provider_database": 0,
                },
            )

    def test_source_edits_remain_inert_but_selected_publication_invalidates(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture, model_log = _build_dependency_fixture(Path(tmpdir))
            resources.enter_context(fixture.runtime)
            observe, _ = _dependent_selections(fixture)
            kwargs = _prepare(fixture, observe, "observe")
            path = fixture.source_root / "memory_plan_provider_1" / "plugin.json"
            original = path.read_bytes()
            with _count_discoveries() as calls:
                preparation._require_prepared_memory_profile_participant_current(**kwargs)
                manifest = json.loads(original)
                manifest["version"] = "9.9.9"
                path.write_text(json.dumps(manifest))
                try:
                    preparation._require_prepared_memory_profile_participant_current(**kwargs)
                finally:
                    path.write_bytes(original)
            self.assertEqual(len(calls), 0)
            # The loaded release survives a source edit; a committed disable and
            # change-back invalidate the original preparation without an effect.
            for change in (disable_plugin, enable_plugin):
                change(
                    home=fixture.app_home,
                    plugin_id=PROVIDER_ONE_PLUGIN_ID,
                    plugin_source_roots=(fixture.source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            with self.assertRaises(MemoryOperationPlanError):
                preparation._require_prepared_memory_profile_participant_current(**kwargs)
            self.assertEqual(_total_calls(fixture), 0)
            self.assertEqual(_model_call_count(model_log), 0)

    def test_database_validation_observes_canonical_deactivation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_log = _build_dependency_fixture(
                Path(tmpdir), with_memory_provider_database=False
            )
            _, recall = _dependent_selections(fixture)
            prepared = _prepare(fixture, recall, "recall")
            mounted = mount_plugin_runtime(
                home=fixture.app_home,
                source_roots=(fixture.source_root,),
                loading_result=fixture.runtime,
            )
            kwargs = dict(
                app_home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                mounted_runtime=mounted,
                provider_currentness=prepared["provider_currentness"],
            )
            try:
                queries._resolve_current_memory_profile_provider_database_evidence(**kwargs)
                disable_plugin(
                    home=fixture.app_home,
                    plugin_id=PROVIDER_ONE_PLUGIN_ID,
                    plugin_source_roots=(fixture.source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                with _count_discoveries() as calls, self.assertRaises(MemoryOperationPlanError):
                    queries._resolve_current_memory_profile_provider_database_evidence(**kwargs)
                self.assertEqual(len(calls), 0)
            finally:
                asyncio.run(mounted.stop())
            self.assertEqual(_total_calls(fixture), 0)
            self.assertEqual(_model_call_count(model_log), 0)

    def test_preparation_rejects_substituted_host_without_source_discovery(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            fixture, _ = _build_dependency_fixture(Path(tmpdir))
            resources.enter_context(fixture.runtime)
            _, recall = _dependent_selections(fixture)
            prepared = _prepare(fixture, recall, "recall")
            prepared["plugin_source_roots"] = (Path(tmpdir) / "unrelated",)
            with _count_discoveries() as calls, self.assertRaises(MemoryOperationPlanError):
                preparation._require_prepared_memory_profile_participant_current(**prepared)
            self.assertEqual(calls, [])
            self.assertEqual(_total_calls(fixture), 0)
