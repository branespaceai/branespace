from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.provider_databases import commands, queries
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
    _open_memory_profile_provider_database,
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_profile_provider_database,
    _revalidate_prepared_memory_profile_provider_database,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_ID,
    seal_memory_provider_database_binding,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.providers.provider_database import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
    _drift_memory_contract_package,
    _exact_route,
    _mount_with_unrelated_sidecar,
    _profile_currentness,
    selected_corpus_binding,
)

_OPERATION_BINDING_DIGEST = "sha256:" + ("e" * 64)
_OTHER_DIGEST = "sha256:" + ("f" * 64)


class MemoryProfileProviderDatabaseSeamTests(unittest.TestCase):
    def test_exact_profile_prepare_open_and_transactions_never_use_generic_helpers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_task_7")
            mounted, route = _mount_with_unrelated_sidecar(fixture, provider)
            currentness = _profile_currentness(fixture, mounted, provider, route)

            with (
                patch.object(
                    queries,
                    "_prepare_memory_provider_database",
                    side_effect=AssertionError("generic prepare reached"),
                ) as generic_prepare,
                patch.object(
                    queries,
                    "_revalidate_prepared_memory_provider_database",
                    side_effect=AssertionError("generic query revalidation reached"),
                ) as generic_query_revalidation,
                patch.object(
                    commands,
                    "_revalidate_prepared_memory_provider_database",
                    side_effect=AssertionError("generic command revalidation reached"),
                ) as generic_command_revalidation,
                patch.object(
                    commands,
                    "_open_memory_provider_database",
                    side_effect=AssertionError("generic opener reached"),
                ) as generic_open,
            ):
                prepared = _prepare_memory_profile_provider_database(
                    home=fixture.app_home,
                    plugin_source_roots=fixture.source_roots,
                    mounted_runtime=mounted,
                    provider_currentness=currentness,
                    operation_binding_digest=_OPERATION_BINDING_DIGEST,
                )
                _revalidate_prepared_memory_profile_provider_database(prepared)
                operation = _open_memory_profile_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                )
                self.assertIs(type(operation), _MemoryProfileProviderDatabaseOperation)
                with operation:
                    context = operation.provider_context
                    retained = context
                    self.assertEqual(
                        context.with_transaction(lambda database: database.reserve().disposition),
                        "reserved",
                    )
                    self.assertEqual(
                        context.with_transaction(
                            lambda database: database.observation().disposition
                        ),
                        "reserved",
                    )

            generic_prepare.assert_not_called()
            generic_query_revalidation.assert_not_called()
            generic_command_revalidation.assert_not_called()
            generic_open.assert_not_called()
            self.assertEqual(
                prepared.binding.operation_binding_digest,
                _OPERATION_BINDING_DIGEST,
            )
            self.assertEqual(prepared.binding.contract_id, route[2].contract_id)
            self.assertNotIn(tmpdir, repr(prepared))
            self.assertNotIn(tmpdir, repr(operation))
            self.assertTrue(operation.snapshot is not None and operation.snapshot.revoked)
            self._assert_provider_unavailable(
                lambda: retained.with_transaction(lambda _database: None)
            )

    def test_profile_and_generic_preparations_cannot_cross_openers_or_substitute_digest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_types")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            generic = fixture.prepare(mounted, provider)

            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _open_memory_profile_provider_database(
                    generic, corpus_binding=selected_corpus_binding(generic)
                ).__enter__()  # type: ignore[arg-type]
            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _open_memory_provider_database(
                    prepared, corpus_binding=selected_corpus_binding(prepared)
                ).__enter__()  # type: ignore[arg-type]
            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _revalidate_prepared_memory_profile_provider_database(generic)  # type: ignore[arg-type]

            binding = prepared.binding
            substituted_binding = seal_memory_provider_database_binding(
                provider_id=binding.provider_id,
                provider_plugin_id=binding.provider_plugin_id,
                capability_name=binding.capability_name,
                contract_steward_plugin_id=binding.contract_steward_plugin_id,
                contract_id=binding.contract_id,
                contract_digest=binding.contract_digest,
                plugin_version=binding.plugin_version,
                activated_manifest_digest=binding.activated_manifest_digest,
                runtime_artifact_revision=binding.runtime_artifact_revision,
                activation_event_id=binding.activation_event_id,
                operation_binding_digest=_OTHER_DIGEST,
                migrations=binding.migrations,
            )
            forged = replace(prepared, binding=substituted_binding)
            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _revalidate_prepared_memory_profile_provider_database(forged)

    def test_published_contract_survives_source_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_contract_drift")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            currentness = _profile_currentness(fixture, mounted, provider, route)
            _drift_memory_contract_package(fixture)
            prepared = _prepare_memory_profile_provider_database(
                home=fixture.app_home,
                plugin_source_roots=fixture.source_roots,
                mounted_runtime=mounted,
                provider_currentness=currentness,
                operation_binding_digest=_OPERATION_BINDING_DIGEST,
            )
            self.assertEqual(prepared.binding.contract_digest, route[2].contract_digest)

    def test_profile_handle_opens_no_storage_and_revocation_blocks_first_use(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_inert_handle")
            mounted = fixture.mount()
            currentness = _profile_currentness(
                fixture, mounted, provider, _exact_route(mounted, provider)
            )
            storage = mounted.loading_result._publication_metadata.storage_provider
            with (
                patch.object(
                    type(storage), "session", side_effect=AssertionError("handle acquired storage")
                ),
                patch.object(
                    type(storage),
                    "phase_session",
                    side_effect=AssertionError("handle acquired a phase"),
                ),
                patch.object(
                    type(storage),
                    "preparation_reader",
                    side_effect=AssertionError("handle read currentness"),
                ),
            ):
                prepared = _prepare_memory_profile_provider_database(
                    home=fixture.app_home,
                    plugin_source_roots=fixture.source_roots,
                    mounted_runtime=mounted,
                    provider_currentness=currentness,
                    operation_binding_digest=_OPERATION_BINDING_DIGEST,
                )
                operation = self.enterContext(
                    _open_memory_profile_provider_database(
                        prepared,
                        corpus_binding=selected_corpus_binding(prepared),
                    )
                )
            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                plugin_source_roots=fixture.source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(
                    lambda _: self.fail("Revoked provider reached its first corpus callback")
                )

    def test_provider_disable_between_transactions_blocks_callback_and_revokes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_steward_disable")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            callback_called = False

            with _open_memory_profile_provider_database(
                prepared, corpus_binding=selected_corpus_binding(prepared)
            ) as operation:
                context = operation.provider_context
                self.assertEqual(
                    context.with_transaction(lambda database: database.snapshot().generation),
                    None,
                )
                disable_plugin(
                    home=fixture.app_home,
                    plugin_id=provider.plugin_id,
                    plugin_source_roots=fixture.source_roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                def forbidden(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                self._assert_provider_unavailable(lambda: context.with_transaction(forbidden))
            self.assertFalse(callback_called)

    def test_both_entry_points_require_explicit_typed_corpus_coordinates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("required_corpus")
            mounted = fixture.mount()
            generic = fixture.prepare(mounted, provider)
            profile = _prepare_profile(fixture, mounted, provider, _exact_route(mounted, provider))
            with patch.object(
                type(mounted),
                "open_operation_scope",
                side_effect=AssertionError("missing binding opened runtime"),
            ):
                for opener, prepared in (
                    (_open_memory_provider_database, generic),
                    (_open_memory_profile_provider_database, profile),
                ):
                    with self.subTest(opener=opener.__name__):
                        with self.assertRaises(TypeError):
                            opener(prepared)
                        for invalid in (None, object()):
                            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                                opener(prepared, corpus_binding=invalid)

    def _assert_provider_unavailable(self, work: Any) -> None:
        with self.assertRaises(MemoryCorpusUnavailable) as raised:
            work()
        self.assertEqual(str(raised.exception), "Memory corpus operation is unavailable.")
        self.assertIsNone(raised.exception.__cause__)


def _prepare_profile(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    route: tuple[Any, ...],
):
    return _prepare_memory_profile_provider_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        provider_currentness=_profile_currentness(
            fixture,
            mounted,
            provider,
            route,
        ),
        operation_binding_digest=_OPERATION_BINDING_DIGEST,
    )


def _with_drifted_provider_reference(
    activated: tuple[Any, ...],
    provider: FixtureProvider,
) -> tuple[Any, ...]:
    altered = []
    for record in activated:
        if record.plugin_id != provider.plugin_id:
            altered.append(record)
            continue
        provided = tuple(
            replace(
                capability,
                contract_references=tuple(
                    replace(reference, contract_digest=_OTHER_DIGEST)
                    if reference.contract_id == MEMORY_OBSERVE_CONTRACT_ID
                    else reference
                    for reference in capability.contract_references
                ),
            )
            if capability.name == MEMORY_OBSERVE_CAPABILITY_NAME
            else capability
            for capability in record.manifest.capabilities.provides
        )
        altered.append(
            replace(
                record,
                manifest=replace(
                    record.manifest,
                    capabilities=replace(
                        record.manifest.capabilities,
                        provides=provided,
                    ),
                ),
            )
        )
    return tuple(altered)


if __name__ == "__main__":
    unittest.main()
