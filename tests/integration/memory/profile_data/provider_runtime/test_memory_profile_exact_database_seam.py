from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as plans
from branespace.app.services.memory.provider_databases.pin_reads import (
    MemoryActiveGenerationPinDatabaseReadUnavailable,
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    MemoryProviderDatabaseFacetUnavailable,
    _prepare_memory_active_generation_pin_database,
    _prepare_memory_profile_active_generation_pin_database,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MemoryProviderDatabaseMigration,
)
from tests.support.memory.providers.provider_database import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
    _exact_route,
    _mount_with_unrelated_sidecar,
    _profile_currentness,
    _remount_with_sidecars,
    _unrelated_sidecar,
)

_DIGEST = "sha256:" + ("c" * 64)
_NONCE = "30d195ae-dd59-4a6a-a3ae-a35bd1699617"


class MemoryProfileExactDatabaseSeamTests(unittest.TestCase):
    def test_real_plan_evidence_is_rematerialized_into_exact_runtime_references(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
                    memory_scope_id="fixture.memory.scope.v1",
                    work=lambda database: database.snapshot().generation,
                    revalidate=lambda: None,
                ),
                None,
            )

    def test_selected_contract_ignores_unrelated_sidecar_and_reads_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
                    memory_scope_id="fixture.memory.scope.v1",
                    work=lambda database: database.snapshot().generation,
                    revalidate=lambda: None,
                ),
                None,
            )

    def test_selected_contract_must_be_present_exactly_once_and_well_formed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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

    def test_handler_or_binding_drift_denies_before_database_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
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
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_binding_drift")
            mounted = fixture.mount()
            route = _exact_route(mounted, provider)
            prepared = _prepare_profile(fixture, mounted, provider, route)
            object.__setattr__(
                prepared.binding,
                "migrations",
                (MemoryProviderDatabaseMigration("migrations/001_memory.sql", "f" * 64),),
            )
            callback_called = False

            def forbidden_after_binding_change(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden_after_binding_change,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)

    def test_profile_pin_validates_before_callback_and_after_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_bounded_currentness")
            mounted = fixture.mount()
            prepared = _prepare_profile(fixture, mounted, provider, _exact_route(mounted, provider))
            order = []

            def revalidate():
                order.append("validate")

            def read(database):
                order.append("read")
                return database.snapshot().generation

            result = _read_prepared_memory_profile_active_generation_pin_database(
                prepared=prepared,
                memory_scope_id="fixture.memory.scope.v1",
                work=read,
                revalidate=revalidate,
            )
            self.assertIsNone(result)
            self.assertEqual(order.count("read"), 1)
            self.assertEqual(order[0], "validate")
            self.assertEqual(order[-1], "validate")
            self.assertGreater(order.index("read"), 0)
            self.assertLess(order.index("read"), len(order) - 1)

    def test_profile_pin_suppresses_result_when_currentness_drifts_after_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("profile_post_read_drift")
            mounted = fixture.mount()
            prepared = _prepare_profile(fixture, mounted, provider, _exact_route(mounted, provider))
            callback_calls = 0
            refused_after_read = False

            def revalidate():
                nonlocal refused_after_read
                if callback_calls:
                    refused_after_read = True
                    raise RuntimeError("caller drift after the one-shot read")

            def read(database):
                nonlocal callback_calls
                database.snapshot()
                callback_calls += 1
                return "must not escape"

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_profile_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=read,
                    revalidate=revalidate,
                )
            self.assertEqual(callback_calls, 1)
            self.assertTrue(refused_after_read)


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


if __name__ == "__main__":
    unittest.main()
