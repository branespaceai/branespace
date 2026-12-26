from __future__ import annotations

import copy
import inspect
import pickle
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    ComputerResourceOperationHandoff,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.facets.computer_facets import (
    ComputerProviderRuntimeFacet,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.support.computer.resources.mounts import (
    HOST_GENERATION_ONE,
    HOST_GENERATION_TWO,
    PLUGIN_ID,
    PROVIDER_ID,
    RESOURCE_REFERENCE_ONE,
    RESOURCE_REFERENCE_TWO,
    _challenge,
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _host_facts,
    _inspect,
    _mount,
    _patched_host_facts,
    _patched_supervisor,
    _prepare,
    _provider_id,
    _synthetic_identity,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def _mount_provider(self, resolver):
        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        self.addCleanup(catalog.stop)
        return catalog

    def _assert_challenge_unavailable(self, catalog, record) -> None:
        with self.assertRaises(MountedComputerResourcesUnavailable) as denied:
            _challenge(catalog, record)
        self.assertIs(type(denied.exception), MountedComputerResourcesUnavailable)

    def test_quarantined_prepare_denies_before_resolver_or_host_facts(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = self._mount_provider(resolver)
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "resolve_local_computer_host_facts"
            ) as host_facts,
            self.assertRaises(MountedComputerResourcesUnavailable) as raised,
        ):
            catalog.prepare_resource(
                resource_reference=str(RESOURCE_REFERENCE_ONE),
                identity=_synthetic_identity(catalog),
                durable_quarantined_physical_resource_lock_ids=(
                    computer_resource_physical_lock_id(),
                ),
            )

        self.assertEqual(
            str(raised.exception),
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
        )
        self.assertEqual(calls, 0)
        host_facts.assert_not_called()

    def test_prepare_after_inspection_freshly_revalidates_resolver_and_host(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = self._mount_provider(resolver)
        with _patched_host_facts() as host_facts:
            (record,) = _inspect(catalog)
            before_host_calls = host_facts.call_count
            before_prepare = calls
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _prepare(catalog, record)

        self.assertGreater(before_prepare, 0)
        self.assertEqual(calls, before_prepare + 1)
        self.assertEqual(host_facts.call_count, before_host_calls + 2)

    def test_challenge_prepare_derives_current_identity_without_provider_invocation(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return _declaration()

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts() as host_facts,
        ):
            catalog = self._mount_provider(resolver)
            (record,) = _inspect(catalog)
            before_host_calls = host_facts.call_count
            preparation = _challenge(catalog, record)

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(preparation.mounted_resource.descriptor, record.descriptor)
        self.assertEqual(
            preparation.physical_resource_lock_id,
            computer_resource_physical_lock_id(),
        )
        self.assertEqual(resolver_calls, 2)
        self.assertEqual(host_facts.call_count, before_host_calls + 2)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertEqual(manager.leases, [])
        self.assertEqual(manager.proxies[-1].state, "ready")

        parameters = inspect.signature(
            MountedComputerResourceCatalog.prepare_resource_for_challenge
        ).parameters
        self.assertEqual(
            set(parameters),
            {
                "self",
                "resource_reference",
                "durable_quarantined_physical_resource_lock_ids",
                "profile_only",
            },
        )
        self.assertTrue(
            all(
                parameter.default is inspect.Parameter.empty
                for name, parameter in parameters.items()
                if name != "profile_only"
            )
        )
        self.assertIs(parameters["profile_only"].default, False)

    def test_challenge_preparation_is_redacted_process_local_and_nonserializable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (record,) = _inspect(catalog)
            preparation = _challenge(catalog, record)

        self.assertEqual(repr(preparation), "<prepared computer resource redacted>")
        self.assertNotIn(PROVIDER_ID, repr(preparation))
        self.assertNotIn(PLUGIN_ID, repr(preparation))
        self.assertFalse(hasattr(preparation, "__dict__"))
        self.assertFalse(hasattr(preparation, "payload"))
        self.assertFalse(hasattr(preparation, "proxy"))
        self.assertFalse(hasattr(preparation, "handler"))
        self.assertFalse(hasattr(preparation, "provider"))
        self.assertFalse(hasattr(preparation, "invoke"))
        self.assertEqual(manager.leases, [])
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(preparation)

    def test_challenge_prepare_rejects_stale_foreign_and_forked_use(self) -> None:
        first_manager = _FakeSupervisorManager()
        second_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state.uuid4",
                side_effect=(
                    HOST_GENERATION_ONE,
                    HOST_GENERATION_TWO,
                    RESOURCE_REFERENCE_ONE,
                    RESOURCE_REFERENCE_TWO,
                ),
            ),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = self._mount_provider(_valid_resolver)
            second_catalog = self._mount_provider(_valid_resolver)
            (first_record,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)
            self._assert_challenge_unavailable(first_catalog, second_record)
            preparation = _challenge(first_catalog, first_record)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(
                    second_catalog,
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000124",
                )
            fork_handoff = ComputerResourceOperationHandoff()
            with (
                patch(
                    "branespace.app.services.extensions.runtime.computer.computer_mounts._CURRENT_PROCESS_ID",
                    return_value=9_999_999,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                first_catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000125",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=fork_handoff,
                )
            handoff = _freeze_resource(
                first_catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000126",
            )
            self.addCleanup(handoff.close_proven_pre_t1)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(
                    first_catalog,
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000127",
                )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(len(first_manager.leases), 1)
        self.assertEqual(second_manager.leases, [])

    def test_challenge_prepare_honors_durable_and_process_local_alias_quarantine(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        resolver_calls = {"a": 0, "b": 0}

        def resolver(name: str):
            def resolve() -> ComputerResourceDescriptorDeclaration:
                resolver_calls[name] += 1
                return _declaration(display_label=f"Alias {name.upper()}")

            return resolve

        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=resolver("a"),
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=resolver("b"),
                with_handler=True,
            ),
        )
        with _patched_supervisor(manager):
            catalog = _mount(facets)
            self.addCleanup(catalog.stop)
            records = {record.descriptor.display_label: record for record in _inspect(catalog)}
            with self.assertRaises(MountedComputerResourcesUnavailable) as durable:
                catalog.prepare_resource_for_challenge(
                    resource_reference=records["Alias B"].descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(
                        computer_resource_physical_lock_id(),
                    ),
                )
            self.assertIs(type(durable.exception), MountedComputerResourcesUnavailable)
            self.assertEqual(resolver_calls, {"a": 1, "b": 1})

            quarantine_source = _challenge(catalog, records["Alias A"])
            self.assertEqual(resolver_calls, {"a": 2, "b": 1})
            catalog.retain_process_local_quarantine(quarantine_source)
            self._assert_challenge_unavailable(catalog, records["Alias B"])

        self.assertEqual(resolver_calls, {"a": 2, "b": 1})
        self.assertEqual(manager.leases, [])
        self.assertGreaterEqual(manager.close_count, 1)

    def test_challenge_prepare_requires_handler_and_rebuilds_exact_dead_readiness(
        self,
    ) -> None:
        resolver_only_manager = _FakeSupervisorManager()
        with _patched_supervisor(resolver_only_manager):
            resolver_only_catalog = _mount((_facet(resolver=_valid_resolver),))
            self.addCleanup(resolver_only_catalog.stop)
            (resolver_only_record,) = _inspect(resolver_only_catalog)
            self._assert_challenge_unavailable(resolver_only_catalog, resolver_only_record)
        self.assertEqual(resolver_only_manager.launch_count, 0)

        ready_manager = _FakeSupervisorManager()
        with _patched_supervisor(ready_manager):
            ready_catalog = self._mount_provider(_valid_resolver)
            (ready_record,) = _inspect(ready_catalog)
            ready_manager.proxies[-1].alive = False
            preparation = _challenge(ready_catalog, ready_record)

        self.assertEqual(
            preparation.resource_reference,
            ready_record.descriptor.resource_reference,
        )
        self.assertEqual(ready_manager.restart_count, 1)
        self.assertEqual(ready_manager.launch_count, 1)
        self.assertEqual(ready_manager.leases, [])
        self.assertEqual(ready_manager.proxies[-1].state, "ready")

    def test_challenge_prepare_collapses_resolver_policy_limits_and_host_drift(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current_declaration = _declaration()
        current_host = _host_facts()

        def resolver() -> ComputerResourceDescriptorDeclaration:
            return current_declaration

        with _patched_supervisor(manager, host_facts=lambda: current_host):
            catalog = self._mount_provider(resolver)
            (record,) = _inspect(catalog)
            current_declaration = _declaration(display_label="Drifted")
            self._assert_challenge_unavailable(catalog, record)

        policy_manager = _FakeSupervisorManager()
        with _patched_supervisor(policy_manager):
            policy_catalog = self._mount_provider(_valid_resolver)
            (policy_record,) = _inspect(policy_catalog)
            policy_resource = policy_catalog._resources_by_reference[
                policy_record.descriptor.resource_reference
            ]
            object.__setattr__(
                policy_resource.policy,
                "challenge_lifetime_seconds",
                301,
            )
            self._assert_challenge_unavailable(policy_catalog, policy_record)

        limits_manager = _FakeSupervisorManager()
        with _patched_supervisor(limits_manager):
            limits_catalog = self._mount_provider(_valid_resolver)
            (limits_record,) = _inspect(limits_catalog)
            limits_resource = limits_catalog._resources_by_reference[
                limits_record.descriptor.resource_reference
            ]
            object.__setattr__(
                limits_resource.mounted_resource.descriptor.limits,
                "deadline_milliseconds",
                119_999,
            )
            self._assert_challenge_unavailable(limits_catalog, limits_record)

        host_manager = _FakeSupervisorManager()
        current_host = _host_facts()
        with _patched_supervisor(host_manager, host_facts=lambda: current_host):
            host_catalog = self._mount_provider(_valid_resolver)
            (host_record,) = _inspect(host_catalog)
            current_host = _host_facts(host_principal_revision="sha256:" + "d" * 64)
            self._assert_challenge_unavailable(host_catalog, host_record)

        self.assertGreaterEqual(host_manager.close_count, 1)

    def test_challenge_prepare_revalidates_runtime_facet_identity(self) -> None:
        def mutate_provider_risk(facet: ComputerProviderRuntimeFacet) -> None:
            object.__setattr__(facet.provider, "risk_class", RiskClass.HIGH)

        def mutate_resolver(facet: ComputerProviderRuntimeFacet) -> None:
            object.__setattr__(
                facet.resource_resolver,
                "_provider_id",
                _provider_id("drifted"),
            )

        def mutate_sidecar(facet: ComputerProviderRuntimeFacet) -> None:
            object.__setattr__(
                facet.contract_sidecar,
                "contract_digest",
                "sha256:" + "d" * 64,
            )

        def mutate_artifact(facet: ComputerProviderRuntimeFacet) -> None:
            object.__setattr__(
                facet,
                "_runtime_artifact_revision",
                "sha256:" + "d" * 64,
            )

        def remove_handler(facet: ComputerProviderRuntimeFacet) -> None:
            object.__setattr__(facet, "_handler_registration", None)

        for name, mutate in (
            ("provider", mutate_provider_risk),
            ("resolver", mutate_resolver),
            ("sidecar", mutate_sidecar),
            ("artifact", mutate_artifact),
            ("handler", remove_handler),
        ):
            with self.subTest(name=name), ExitStack() as cleanup:
                manager = _FakeSupervisorManager()
                facet = _facet(resolver=_valid_resolver, with_handler=True)
                with _patched_supervisor(manager):
                    catalog = _mount((facet,))
                    cleanup.callback(catalog.stop)
                    (record,) = _inspect(catalog)
                    mutate(facet)
                    self._assert_challenge_unavailable(catalog, record)
                self.assertEqual(manager.leases, [])


if __name__ == "__main__":
    unittest.main()
