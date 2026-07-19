from __future__ import annotations

import hashlib
import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.memory_operations import plans
from branespace.app.services.memory_provider_databases import pin_reads, queries
from branespace.app.services.memory_provider_databases.pin_reads import (
    MemoryActiveGenerationPinDatabaseReadUnavailable,
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory_provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_active_generation_pin_database,
    _prepare_memory_profile_active_generation_pin_database,
)
from branespace.app.services.plugin_runtime import (
    ProviderContractSidecarResult,
    mount_plugin_runtime,
)
from branespace.kernel.domain.memory_operations import MEMORY_OBSERVE_CAPABILITY_NAME
from tests.test_memory_provider_database_facet import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
)

_DIGEST = "sha256:" + ("c" * 64)
_UNRELATED_DIGEST = "sha256:" + ("d" * 64)
_NONCE = "30d195ae-dd59-4a6a-a3ae-a35bd1699617"


class MemoryProfileExactDatabaseSeamTests(unittest.TestCase):
    def test_real_plan_evidence_is_rematerialized_into_exact_runtime_references(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_plan_evidence")
            mounted, runtime_route = _mount_with_unrelated_sidecar(fixture, provider)
            source = plans._source_evidence(
                home=fixture.app_home,
                source_roots=plans._source_roots(fixture.source_roots),
            )
            evidence = plans._resolve_memory_provider_prebinding_runtime_evidence(
                runtime_snapshot=mounted.loading_result,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=(
                    runtime_route[2].steward_plugin_id,
                    runtime_route[2].contract_id,
                    runtime_route[2].contract_digest,
                ),
                provider_id=provider.provider_id,
                source=source,
            )

            self.assertIsNot(evidence.provider, runtime_route[0])
            self.assertIsNot(evidence.provider_activation, runtime_route[1])
            self.assertIsNot(evidence.provider_contract, runtime_route[2])
            self.assertIs(evidence.provider_load_result, runtime_route[3])
            self.assertIsNot(evidence.handler, runtime_route[4])
            self.assertIs(evidence.handler.handler, runtime_route[4].handler)

            prepared = _prepare_profile(
                fixture,
                mounted,
                provider,
                runtime_route,
                provider_evidence=evidence,
            )
            self.assertEqual(
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    work=lambda database: database.fetch_all("SELECT item_key FROM memory_items"),
                    revalidate=lambda: None,
                ),
                (),
            )

    def test_selected_contract_ignores_unrelated_sidecar_and_reads_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_exact")
            mounted, route = _mount_with_unrelated_sidecar(fixture, provider)

            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _prepare_memory_active_generation_pin_database(
                    home=fixture.app_home,
                    plugin_source_roots=fixture.source_roots,
                    mounted_runtime=mounted,
                    caller_plugin_id=provider.plugin_id,
                    caller_activated_manifest_digest=route[1].manifest_digest,
                    provider_id=provider.provider_id,
                    capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                    participant_ordinal=0,
                    participant_required=True,
                    memory_scope_digest=_DIGEST,
                    recipient_digest=_DIGEST,
                    downstream_flow_digest=_DIGEST,
                    policy_digest=_DIGEST,
                    limits_digest=_DIGEST,
                    operation_nonce=_NONCE,
                )

            prepared = _prepare_profile(fixture, mounted, provider, route)
            self.assertEqual(prepared.binding.contract_id, route[2].contract_id)
            self.assertEqual(prepared.binding.contract_digest, route[2].contract_digest)
            self.assertNotIn(tmpdir, repr(prepared))
            self.assertEqual(
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    work=lambda database: database.fetch_all("SELECT item_key FROM memory_items"),
                    revalidate=lambda: None,
                ),
                (),
            )

    def test_selected_contract_must_be_present_exactly_once_and_well_formed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_membership")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            unrelated = _unrelated_sidecar(route[2])
            provider_currentness = _profile_currentness(
                fixture,
                mounted,
                provider,
                route,
            )

            for label, sidecars in (
                ("missing", (unrelated,)),
                ("duplicate", (route[2], route[2])),
            ):
                with self.subTest(label=label):
                    altered, altered_route = _remount_with_sidecars(
                        fixture,
                        mounted,
                        route,
                        sidecars,
                    )
                    with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                        _prepare_profile(
                            fixture,
                            altered,
                            provider,
                            altered_route,
                            provider_currentness=provider_currentness,
                        )

            object.__setattr__(route[2], "contract_digest", "malformed")
            with self.assertRaises(MemoryProviderDatabaseFacetUnavailable):
                _prepare_profile(
                    fixture,
                    mounted,
                    provider,
                    route,
                    provider_currentness=provider_currentness,
                )

    def test_handler_or_migration_drift_denies_before_database_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_drift")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            callback_called = False

            def forbidden(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            def replacement_handler(_request: Any, _context: Any) -> None:
                raise AssertionError

            object.__setattr__(route[4], "handler", replacement_handler)
            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    work=forbidden,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = MemoryDatabaseFacetFixture(Path(tmpdir))
            provider = fixture.add_provider("profile_migration_drift")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            migration = provider.plugin_dir / "migrations" / "001_memory.sql"
            migration.write_text(
                migration.read_text(encoding="utf-8") + "\n-- drift\n",
                encoding="utf-8",
            )
            callback_called = False

            def forbidden_after_migration(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    work=forbidden_after_migration,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)

    def test_existing_generic_helpers_remain_byte_exact(self) -> None:
        expected = {
            queries: {
                "_prepare_memory_provider_database": (
                    "b574385119480e0462f85bbb5f031e61e7a7032cad6e4d0b0112060fabfcd823"
                ),
                "_revalidate_prepared_memory_provider_database": (
                    "68a56a9eaec6ef10e7753cbba395934a5cc48d694329f5805a488cc092e099b3"
                ),
                "_prepare_memory_active_generation_pin_database": (
                    "4d102a0809b0ca2162b77959b827adfb01c573eaae6f1aa4b86d7160c4e5747c"
                ),
                "_prepare_memory_revectorization_active_generation_pin_database": (
                    "82978303e1cb5c956de858b0248a0c6b3a669a7fec23fe1e1e42232cda8332cb"
                ),
                "_revalidate_prepared_memory_active_generation_pin_database": (
                    "f3573d7da2be0a72d3690b59c62961bee88d9aa2c3629eb0930abee8c59ebeba"
                ),
                "_resolve_current_memory_provider_database_binding": (
                    "7406656725c88494121862f446fbaad116013240f9a4c99d68ebc8f6691554d2"
                ),
                "_resolve_current_memory_provider_database_evidence": (
                    "02d5128ac33288110deaf67719ef3b757c15fd7c780383681a485a318201030c"
                ),
                "_seal_memory_active_generation_pin_database_binding_from_current_evidence": (
                    "d54e51bf1aa9d94ab263253d1769670d328521e1c24bf3f03db75046d5c9a267"
                ),
                "_seal_memory_revectorization_active_generation_pin_database_binding_from_current_evidence": (
                    "731c70c4803b6a82eda2a3a1cddafc0ec1bb58250ee4fd2bb3075f718462f132"
                ),
                "_require_current_memory_contract_package_and_reference": (
                    "32bf697d6abf4d5a0c89461977770511ed16a033251d5c07ac38bb0d4b5f254b"
                ),
                "_facet_unavailable": (
                    "ce04fa5df9ca387ceca138e80d28574e57b2e4729e82fd59a6b6ebaa3343498d"
                ),
            },
            pin_reads: {
                "_read_prepared_memory_active_generation_pin_database": (
                    "2f4a2a44db3f23d0aaa3a3ddc9f253a87b7d5f0cbb81b37f742d0c9c5e3179e1"
                ),
                "_require_exact_one_shot_read_snapshot": (
                    "ceb138958f6a24f5da0b3227ecfc131960c03cd038d06850b0d05658530f4856"
                ),
                "_is_async_or_streaming_callable": (
                    "486c2406ec50559161ae010a8255947498c06cf67540dfbfc84cf2c2cadd98b4"
                ),
                "_close_invalid_result_no_raise": (
                    "c05ebadf8cc2ceba67224df6581f4d1d5573ec8f3532ef214f8cf3c047959ca6"
                ),
                "_interrupt_controller_no_raise": (
                    "6ea8c0eb209ad9bc81039821481dc2eccdf2238fb9952aca653b725ab380e1ec"
                ),
                "_revoke_scope_no_raise": (
                    "1644b44b7ee105ed82079f3d0cbd16b5eac15a917b2d8f64c737ebb4ff78d969"
                ),
                "_pin_read_unavailable": (
                    "a3478de70139c27b45708f169280a80082ae5a9d8e2450bad9ac263546fda32b"
                ),
            },
        }
        for module, functions in expected.items():
            for name, digest in functions.items():
                with self.subTest(module=module.__name__, function=name):
                    source = inspect.getsource(getattr(module, name)).encode("utf-8")
                    self.assertEqual(hashlib.sha256(source).hexdigest(), digest)


def _exact_route(mounted: Any, provider: FixtureProvider) -> tuple[Any, ...]:
    runtime = mounted.loading_result
    descriptor = next(
        candidate
        for candidate in runtime.active_capabilities.descriptors_for(MEMORY_OBSERVE_CAPABILITY_NAME)
        if candidate.provider_id == provider.provider_id
    )
    activation = next(
        candidate
        for candidate in runtime.activated_manifest_digests
        if candidate.plugin_id == provider.plugin_id
    )
    contract = next(
        candidate
        for candidate in runtime.provider_contract_sidecars
        if candidate.provider_id == provider.provider_id
    )
    load_result = next(
        candidate
        for candidate in runtime.plugin_results
        if candidate.plugin_id == provider.plugin_id
    )
    handler = next(
        candidate
        for candidate in runtime.provider_handlers
        if candidate.provider_id == provider.provider_id
    )
    return descriptor, activation, contract, load_result, handler


def _unrelated_sidecar(selected: ProviderContractSidecarResult) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=selected.provider_id,
        provider_plugin_id=selected.provider_plugin_id,
        capability_name=selected.capability_name,
        activated_manifest_digest=selected.activated_manifest_digest,
        runtime_artifact_revision=selected.runtime_artifact_revision,
        steward_plugin_id=selected.steward_plugin_id,
        contract_id="memory.observe.unrelated.v1",
        contract_digest=_UNRELATED_DIGEST,
    )


def _mount_with_unrelated_sidecar(
    fixture: MemoryDatabaseFacetFixture,
    provider: FixtureProvider,
) -> tuple[Any, tuple[Any, ...]]:
    mounted = fixture.mount()
    route = _exact_route(mounted, provider)
    return _remount_with_sidecars(
        fixture,
        mounted,
        route,
        (route[2], _unrelated_sidecar(route[2])),
    )


def _remount_with_sidecars(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    route: tuple[Any, ...],
    sidecars: tuple[ProviderContractSidecarResult, ...],
) -> tuple[Any, tuple[Any, ...]]:
    runtime = mounted.loading_result
    selected_load_result = route[3]
    altered_load_result = replace(
        selected_load_result,
        provider_contract_sidecars=sidecars,
    )
    altered_runtime = replace(
        runtime,
        plugin_results=tuple(
            altered_load_result if result is selected_load_result else result
            for result in runtime.plugin_results
        ),
        provider_contract_sidecars=sidecars,
    )
    altered_mounted = mount_plugin_runtime(
        home=fixture.app_home,
        loading_result=altered_runtime,
        source_roots=fixture.source_roots,
    )
    return altered_mounted, (route[0], route[1], route[2], altered_load_result, route[4])


def _prepare_profile(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    route: tuple[Any, ...],
    *,
    provider_evidence: Any | None = None,
    provider_currentness: Any | None = None,
):
    currentness = provider_currentness
    if currentness is None:
        currentness = _profile_currentness(
            fixture,
            mounted,
            provider,
            route,
            provider_evidence=provider_evidence,
        )
    return _prepare_memory_profile_active_generation_pin_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        caller_plugin_id=provider.plugin_id,
        caller_activated_manifest_digest=route[1].manifest_digest,
        provider_currentness=currentness,
        participant_ordinal=0,
        participant_required=True,
        memory_scope_digest=_DIGEST,
        recipient_digest=_DIGEST,
        downstream_flow_digest=_DIGEST,
        policy_digest=_DIGEST,
        limits_digest=_DIGEST,
        operation_nonce=_NONCE,
    )


def _profile_currentness(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    route: tuple[Any, ...],
    *,
    provider_evidence: Any | None = None,
):
    source = plans._source_evidence(
        home=fixture.app_home,
        source_roots=plans._source_roots(fixture.source_roots),
    )
    evidence = provider_evidence
    if evidence is None:
        evidence = plans._resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=mounted.loading_result,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=(
                route[2].steward_plugin_id,
                route[2].contract_id,
                route[2].contract_digest,
            ),
            provider_id=provider.provider_id,
            source=source,
        )
    return plans._capture_memory_provider_runtime_currentness(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        runtime_snapshot=mounted.loading_result,
        source=source,
        evidence=evidence,
    )


if __name__ == "__main__":
    unittest.main()
