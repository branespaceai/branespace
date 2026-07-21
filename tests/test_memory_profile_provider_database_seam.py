from __future__ import annotations

import hashlib
import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory_provider_databases import commands, queries
from branespace.app.services.memory_provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
    _open_memory_profile_provider_database,
    _open_memory_provider_database,
)
from branespace.app.services.memory_provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_profile_provider_database,
    _revalidate_prepared_memory_profile_provider_database,
)
from branespace.app.services.plugins.commands import disable_plugin
from branespace.data_layer.sqlite.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    seal_memory_provider_database_binding,
)
from tests.test_memory_profile_exact_database_seam import (
    _exact_route,
    _mount_with_unrelated_sidecar,
    _profile_currentness,
)
from tests.test_memory_provider_database_facet import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
)

_OPERATION_BINDING_DIGEST = "sha256:" + ("e" * 64)
_OTHER_DIGEST = "sha256:" + ("f" * 64)


class MemoryProfileProviderDatabaseSeamTests(unittest.TestCase):
    def test_exact_profile_prepare_open_and_transactions_never_use_generic_helpers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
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
                operation = _open_memory_profile_provider_database(prepared)
                self.assertIs(type(operation), _MemoryProfileProviderDatabaseOperation)
                with operation:
                    context = operation.provider_context
                    retained = context
                    self.assertEqual(
                        context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key, item_value) VALUES (?, ?)",
                                ("profile", "exact"),
                            )
                        ),
                        1,
                    )
                    self.assertEqual(
                        context.with_transaction(
                            lambda database: database.fetch_one(
                                "SELECT item_value FROM memory_items WHERE item_key = ?",
                                ("profile",),
                            )
                        ),
                        ("exact",),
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
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_types")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            generic = fixture.prepare(mounted, provider)

            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _open_memory_profile_provider_database(generic).__enter__()  # type: ignore[arg-type]
            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _open_memory_provider_database(prepared).__enter__()  # type: ignore[arg-type]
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

    def test_steward_status_and_contract_package_reference_drift_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_contract_drift")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            currentness = _profile_currentness(fixture, mounted, provider, route)
            statuses, error = queries.activation_statuses_for_home(fixture.app_home)
            self.assertIsNone(error)
            steward_status = statuses[MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID]
            altered_statuses = dict(statuses)
            altered_statuses[MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID] = replace(
                steward_status,
                plugin_id="ai.branespace.core.changed_steward",
            )

            with (
                patch.object(
                    queries,
                    "activation_statuses_for_home",
                    return_value=(altered_statuses, None),
                ),
                self.assertRaises(MemoryProviderDatabaseFacetUnavailable),
            ):
                _prepare_memory_profile_provider_database(
                    home=fixture.app_home,
                    plugin_source_roots=fixture.source_roots,
                    mounted_runtime=mounted,
                    provider_currentness=currentness,
                    operation_binding_digest=_OPERATION_BINDING_DIGEST,
                )

            original_current = queries.currently_activated_plugin_manifests
            for label, alter in (
                ("missing steward package", _without_selected_steward_package),
                ("provider reference digest drift", _with_drifted_provider_reference),
            ):

                def altered_current(
                    *args: Any,
                    _alter: Any = alter,
                    **kwargs: Any,
                ) -> tuple[Any, ...]:
                    return _alter(original_current(*args, **kwargs), provider)

                with (
                    self.subTest(label=label),
                    patch.object(
                        queries,
                        "currently_activated_plugin_manifests",
                        side_effect=altered_current,
                    ),
                    self.assertRaises(MemoryProviderDatabaseFacetUnavailable),
                ):
                    _prepare_memory_profile_provider_database(
                        home=fixture.app_home,
                        plugin_source_roots=fixture.source_roots,
                        mounted_runtime=mounted,
                        provider_currentness=currentness,
                        operation_binding_digest=_OPERATION_BINDING_DIGEST,
                    )

    def test_steward_disablement_between_transactions_blocks_callback_and_revokes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_steward_disable")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            callback_called = False

            with _open_memory_profile_provider_database(prepared) as operation:
                context = operation.provider_context
                self.assertEqual(
                    context.with_transaction(
                        lambda database: database.fetch_all("SELECT item_key FROM memory_items")
                    ),
                    (),
                )
                disable_plugin(
                    home=fixture.app_home,
                    plugin_id=MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

                def forbidden(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                self._assert_provider_unavailable(lambda: context.with_transaction(forbidden))
            self.assertFalse(callback_called)

    def test_generic_helpers_remain_source_exact(self) -> None:
        expected = {
            queries._prepare_memory_provider_database: (
                "b574385119480e0462f85bbb5f031e61e7a7032cad6e4d0b0112060fabfcd823"
            ),
            queries._revalidate_prepared_memory_provider_database: (
                "68a56a9eaec6ef10e7753cbba395934a5cc48d694329f5805a488cc092e099b3"
            ),
            commands.MemoryProviderDatabaseOperation.__enter__: (
                "05c63b965bbf9c2e4a2008671d64215b0f225053c77aa7cb56d31655be03dc23"
            ),
            commands.MemoryProviderDatabaseOperation._run_host_work_while_runtime_active: (
                "87144a6f719496619e2492cd472f7b77dc21898d0154084f4210f24249183718"
            ),
            commands._open_memory_provider_database: (
                "f892ffe34df0b5eacc328eaeb64a0daf4136c23223ef07156b0c6b697b301d84"
            ),
        }

        for function, expected_digest in expected.items():
            with self.subTest(function=function.__qualname__):
                actual = hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()
                self.assertEqual(actual, expected_digest)

    def _assert_provider_unavailable(self, work: Any) -> None:
        with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
            work()
        self.assertEqual(str(raised.exception), MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)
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


def _without_selected_steward_package(
    activated: tuple[Any, ...],
    _provider: FixtureProvider,
) -> tuple[Any, ...]:
    return tuple(
        replace(
            record,
            manifest=replace(
                record.manifest,
                capabilities=replace(
                    record.manifest.capabilities,
                    contracts=tuple(
                        package
                        for package in record.manifest.capabilities.contracts
                        if package.contract_id != MEMORY_OBSERVE_CONTRACT_ID
                    ),
                ),
            ),
        )
        if record.plugin_id == MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID
        else record
        for record in activated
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
