from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle import queries as lifecycle_queries
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.extensions.runtime.mounted import mounted_currentness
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
    _total_calls,
)
from tests.support.memory.providers.provider_database import (
    _drift_memory_contract_package,
    _exact_route,
    _mounted_provider,
    _profile_currentness,
    selected_corpus_binding,
)


@contextmanager
def _without_publication(runtime):
    publication = runtime._publication_metadata
    try:
        object.__setattr__(runtime, "_publication_metadata", None)
        yield
    finally:
        object.__setattr__(runtime, "_publication_metadata", publication)


def _disable_and_reenable(home, roots, plugin_id):
    for change in (disable_plugin, enable_plugin):
        change(
            home=home,
            plugin_id=plugin_id,
            plugin_source_roots=roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )


def _prepare_database(fixture, mounted, proof, digest):
    return queries._prepare_memory_profile_provider_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        provider_currentness=proof,
        operation_binding_digest=digest,
    )


class MemorySourceDiscoveryReuseTests(unittest.TestCase):
    def _assert_publication_loss(self, runtime, check, error):
        with (
            patch.object(
                mounted_currentness,
                "read_profile_preparation_changes",
                side_effect=ProfilePreparationChangesUnavailable("unreadable"),
            ),
            self.assertRaises(error),
        ):
            check()
        check()
        with _without_publication(runtime), self.assertRaises(error):
            check()
        with self.assertRaises(error):
            check()

    def _database_preparation(self, suffix="release_reuse"):
        fixture, mounted, provider = self.enterContext(_mounted_provider(suffix))
        proof = _profile_currentness(fixture, mounted, provider, _exact_route(mounted, provider))
        self.assertIsNotNone(proof._published)
        prepared = _prepare_database(fixture, mounted, proof, "sha256:" + "a" * 64)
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
                            _prepare_database(
                                fixture,
                                mounted,
                                profile_with_migration,
                                prepared._operation_binding_digest,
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
        _disable_and_reenable(fixture.app_home, fixture.source_roots, provider.plugin_id)
        with self.assertRaises(queries.MemoryProviderDatabaseFacetUnavailable):
            queries._revalidate_prepared_memory_profile_provider_database(prepared)
        self.assertFalse(provider.marker_path.exists())

        _, provider, mounted, prepared = self._database_preparation("release_lost")
        self._assert_publication_loss(
            mounted.loading_result,
            lambda: queries._revalidate_prepared_memory_profile_provider_database(prepared),
            queries.MemoryProviderDatabaseFacetUnavailable,
        )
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

        def rebind(**changes):
            return replace(
                prepared, binding=seal_memory_provider_database_binding(**(values | changes))
            )

        for changed in (
            replace(prepared, _release_evidence=foreign._release_evidence),
            rebind(activation_event_id="00000000-0000-4000-8000-000000000001"),
            rebind(
                migrations=(MemoryProviderDatabaseMigration("migrations/001_memory.sql", "f" * 64),)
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

    def test_unpublished_database_preparation_never_acquires_release_reuse(self):
        fixture, provider, mounted, published = self._database_preparation("release_legacy")
        runtime = mounted.loading_result
        with _without_publication(runtime):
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
                        _prepare_database(
                            fixture, mounted, proof, published._operation_binding_digest
                        )
                    self.assertIsNone(failure.exception.__cause__)
                facts.assert_not_called()
        queries._revalidate_prepared_memory_profile_provider_database(published)
        self.assertFalse(provider.marker_path.exists())

    @contextmanager
    def _dependencies(self):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as loading:
            fixture, model_log = _build_dependency_fixture(Path(tmpdir))
            loading.enter_context(fixture.runtime)
            observe, recall = _dependent_selections(fixture)

            @contextmanager
            def database_evidence(prepared):
                mounted = mount_plugin_runtime(
                    home=fixture.app_home,
                    source_roots=(fixture.source_root,),
                    loading_result=fixture.runtime,
                )
                try:
                    # Only a successful mount takes over the loading result's storage.
                    loading.pop_all()
                    yield dict(
                        app_home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        mounted_runtime=mounted,
                        provider_currentness=prepared["provider_currentness"],
                    )
                finally:
                    asyncio.run(mounted.stop())

            yield fixture, observe, recall, database_evidence
            self.assertEqual(_total_calls(fixture), 0)
            self.assertEqual(_model_call_count(model_log), 0)
