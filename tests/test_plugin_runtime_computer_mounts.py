from __future__ import annotations

import copy
import inspect
import pickle
import unittest
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from uuid import UUID

from branespace.app.runtime.computer_host import (
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
)
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.app.runtime.computer_supervisor_recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.services.plugin_runtime.commands import PluginRuntimeLoadingResult
from branespace.app.services.plugin_runtime.computer_facets import (
    ComputerProviderRuntimeFacet,
    ComputerResourceResolverReference,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    ComputerResourceOperationHandoff,
    ComputerResourceOperationOutcomeUnknown,
    ComputerResourcePreparationIdentity,
    MountedComputerResourceCatalog,
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
    mount_computer_resources,
)
from branespace.app.services.plugin_runtime.dtos import ProviderContractSidecarResult
from branespace.app.services.plugin_runtime.mount import (
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_runtime.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
    COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

PLUGIN_ID = "ai.branespace.fixture.computer_mount_provider"
PROVIDER_ID = "ai.branespace.fixture.computer_mount_provider.local"
MANIFEST_DIGEST = "sha256:" + "a" * 64
ARTIFACT_REVISION = "sha256:" + "b" * 64
HOST_PRINCIPAL_REVISION = "sha256:" + "c" * 64

HOST_GENERATION_ONE = UUID("00000000-0000-4000-8000-000000000001")
HOST_GENERATION_TWO = UUID("00000000-0000-4000-8000-000000000002")
RESOURCE_REFERENCE_ONE = UUID("00000000-0000-4000-8000-000000000011")
RESOURCE_REFERENCE_TWO = UUID("00000000-0000-4000-8000-000000000012")


class _DeclarationSubclass(ComputerResourceDescriptorDeclaration):
    pass


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_empty_facets_are_lazy_and_never_read_host_facts(self) -> None:
        with patch(
            "branespace.app.services.plugin_runtime.computer_mounts."
            "resolve_local_macos_computer_host_facts"
        ) as host_facts:
            catalog = _mount(())

            self.assertEqual(_inspect(catalog), ())
            self.assertEqual(_inspect(catalog), ())

        host_facts.assert_not_called()

    def test_first_inspection_resolves_once_and_later_listing_is_projection_only(
        self,
    ) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = _mount((_facet(resolver=resolver),))
        with _patched_host_facts() as host_facts:
            first = _inspect(catalog)
            second = _inspect(catalog)

        self.assertEqual(first, second)
        self.assertEqual(calls, 1)
        self.assertEqual(host_facts.call_count, 2)

    def test_runtime_mount_and_loader_composition_do_not_eagerly_resolve_resources(
        self,
    ) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        facet = _facet(resolver=resolver)
        loading_result = _loading_result(facet)
        with (
            _patched_host_facts() as host_facts,
            patch(
                "branespace.app.services.plugin_runtime.mount.load_plugin_runtime_providers",
                return_value=loading_result,
            ) as loader,
        ):
            mounted = mount_plugin_runtime(
                home=Path("/fixture/.branespace"),
                loading_result=loading_result,
                source_roots=(),
            )
            loaded_and_mounted = load_and_mount_plugin_runtime(
                home=Path("/fixture/.branespace"),
                plugin_source_roots=(),
            )

            self.assertEqual(calls, 0)
            host_facts.assert_not_called()
            loader.assert_called_once()

            self.assertEqual(len(_inspect(mounted.computer_resources)), 1)
            self.assertEqual(
                len(_inspect(loaded_and_mounted.computer_resources)),
                1,
            )

        self.assertEqual(calls, 2)
        self.assertEqual(host_facts.call_count, 4)

    def test_safe_inspection_omits_provider_plugin_and_private_binding_identity(
        self,
    ) -> None:
        private_resource_id = "private.local_resource"
        private_principal_revision = "private-provider-principal-revision"

        def resolver() -> ComputerResourceDescriptorDeclaration:
            return _declaration(
                provider_resource_id=private_resource_id,
                provider_principal_revision=private_principal_revision,
            )

        catalog = _mount((_facet(resolver=resolver),))
        with _patched_host_facts():
            (record,) = _inspect(catalog)

        payload = record.payload
        descriptor_payload = payload["descriptor"]
        self.assertEqual(
            set(descriptor_payload),
            {
                "schema_id",
                "resource_reference",
                "descriptor_revision",
                "descriptor_digest",
                "display_label",
                "target_kind",
                "platform_family",
                "platform_release",
                "platform_build",
                "architecture",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "argument_transport_id",
                "shell_profiles",
                "principal_class",
                "trust_class",
                "containment",
                "affordances",
                "limits",
            },
        )
        keys, scalar_values = _payload_evidence(payload)
        self.assertTrue(
            {
                "provider_id",
                "provider_plugin_id",
                "provider_resource_id",
                "provider_principal_revision",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "host_generation_id",
                "physical_resource_lock_id",
                "principal_digest",
                "policy_digest",
                "binding_digest",
                "resolver",
                "handler",
            }.isdisjoint(keys)
        )
        self.assertTrue(
            {
                PROVIDER_ID,
                PLUGIN_ID,
                MANIFEST_DIGEST,
                ARTIFACT_REVISION,
                HOST_PRINCIPAL_REVISION,
                private_resource_id,
                private_principal_revision,
            }.isdisjoint(scalar_values)
        )

    def test_resolver_only_provider_is_inspectable_as_handler_missing(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver),))
        with _patched_host_facts():
            (record,) = _inspect(catalog)

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
        )

    def test_handler_identity_still_requires_the_unavailable_supervisor(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        with _patched_host_facts():
            (record,) = _inspect(catalog)

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )

    def test_quarantine_has_precedence_over_handler_and_supervisor_state(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        with _patched_host_facts():
            (ordinary,) = _inspect(catalog)
            (quarantined,) = _inspect(
                catalog,
                durable_quarantine_ids=(computer_resource_physical_lock_id(),),
            )

        self.assertEqual(
            ordinary.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertFalse(quarantined.execution_ready)
        self.assertEqual(
            quarantined.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
        )

    def test_invalid_resolver_contributions_are_omitted_without_hiding_valid_resource(
        self,
    ) -> None:
        resolver_calls: dict[str, int] = {}

        def counted(name: str, result: object = None, *, raises: bool = False):
            def resolver() -> object:
                resolver_calls[name] = resolver_calls.get(name, 0) + 1
                if raises:
                    raise RuntimeError("private provider failure")
                return result

            return resolver

        good = _declaration(display_label="Valid local computer")
        subclass = _declaration(
            display_label="Subclass declaration",
            declaration_type=_DeclarationSubclass,
        )
        linux = _declaration(
            display_label="Wrong host platform",
            platform_family="linux",
        )
        facets = (
            _facet(
                provider_id=_provider_id("good"),
                resolver=counted("good", good),
            ),
            _facet(
                provider_id=_provider_id("object"),
                resolver=counted("object", object()),
            ),
            _facet(
                provider_id=_provider_id("subclass"),
                resolver=counted("subclass", subclass),
            ),
            _facet(
                provider_id=_provider_id("exception"),
                resolver=counted("exception", raises=True),
            ),
            _facet(
                provider_id=_provider_id("platform"),
                resolver=counted("platform", linux),
            ),
            _facet(
                provider_id=_provider_id("sidecar"),
                resolver=counted("sidecar", _declaration()),
                windows_contract=True,
            ),
        )

        catalog = _mount(facets)
        with _patched_host_facts():
            records = _inspect(catalog)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].descriptor.display_label, "Valid local computer")
        self.assertEqual(
            resolver_calls,
            {
                "good": 1,
                "object": 1,
                "subclass": 1,
                "exception": 1,
                "platform": 1,
                "sidecar": 1,
            },
        )

    def test_descriptor_ceiling_is_checked_before_host_or_provider_callbacks(self) -> None:
        callback_count = 0

        def must_not_run() -> ComputerResourceDescriptorDeclaration:
            nonlocal callback_count
            callback_count += 1
            return _declaration()

        facets = tuple(
            _facet(
                provider_id=_provider_id(f"resource_{index}"),
                resolver=must_not_run,
            )
            for index in range(COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS + 1)
        )
        with patch(
            "branespace.app.services.plugin_runtime.computer_mounts."
            "resolve_local_macos_computer_host_facts"
        ) as host_facts:
            accepted = _mount(facets[:COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS])
            self.assertEqual(callback_count, 0)
            self.assertIsInstance(accepted, MountedComputerResourceCatalog)
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                _mount(facets)

        self.assertEqual(
            str(raised.exception),
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
        )
        self.assertEqual(callback_count, 0)
        host_facts.assert_not_called()

    def test_records_are_stable_per_catalog_and_rotate_across_mounts(self) -> None:
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return _declaration()

        facet = _facet(resolver=resolver)
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts.uuid4",
                side_effect=(
                    HOST_GENERATION_ONE,
                    HOST_GENERATION_TWO,
                    RESOURCE_REFERENCE_ONE,
                    RESOURCE_REFERENCE_TWO,
                ),
            ),
            _patched_host_facts(),
        ):
            first_catalog = _mount((facet,))
            second_catalog = _mount((facet,))
            (first_record,) = _inspect(first_catalog)
            (first_record_again,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)

        self.assertEqual(first_record, first_record_again)
        self.assertEqual(
            first_record.descriptor.resource_reference,
            str(RESOURCE_REFERENCE_ONE),
        )
        self.assertEqual(
            second_record.descriptor.resource_reference,
            str(RESOURCE_REFERENCE_TWO),
        )
        self.assertNotEqual(
            first_catalog.host_generation_id,
            second_catalog.host_generation_id,
        )
        self.assertNotEqual(first_record, second_record)
        self.assertEqual(resolver_calls, 2)

    def test_duplicate_generated_resource_reference_omits_the_later_alias(self) -> None:
        first_calls = 0
        second_calls = 0

        def first_resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal first_calls
            first_calls += 1
            return _declaration(display_label="First local computer")

        def second_resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal second_calls
            second_calls += 1
            return _declaration(display_label="Second local computer")

        facets = (
            _facet(provider_id=_provider_id("a"), resolver=first_resolver),
            _facet(provider_id=_provider_id("b"), resolver=second_resolver),
        )
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts.uuid4",
                side_effect=(
                    HOST_GENERATION_ONE,
                    RESOURCE_REFERENCE_ONE,
                    RESOURCE_REFERENCE_ONE,
                ),
            ),
            _patched_host_facts(),
        ):
            records = _inspect(_mount(facets))

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].descriptor.display_label, "First local computer")
        self.assertEqual(first_calls, 1)
        self.assertEqual(second_calls, 1)

    def test_noncanonical_resource_references_and_quarantine_ids_fail_closed(self) -> None:
        catalog = _mount(())
        invalid_references: tuple[object, ...] = (
            object(),
            b"00000000-0000-4000-8000-000000000011",
            "not-a-uuid",
            "00000000-0000-4000-8000-00000000001A",
            "{00000000-0000-4000-8000-000000000011}",
        )
        for value in invalid_references:
            with self.subTest(resource_reference=value):
                with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                    catalog.prepare_resource(  # type: ignore[arg-type]
                        resource_reference=value,
                        identity=object(),
                        durable_quarantined_physical_resource_lock_ids=(),
                    )
                self.assertEqual(
                    str(raised.exception),
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
                )

        invalid_quarantine_values: tuple[object, ...] = (
            "sha256:" + "a" * 64,
            (b"sha256:" + b"a" * 64,),
            ("sha256:" + "A" * 64,),
            ("sha256:" + "a" * 63,),
            (object(),),
        )
        for values in invalid_quarantine_values:
            with self.subTest(quarantine_values=values):
                with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                    catalog.inspection_records(
                        durable_quarantined_physical_resource_lock_ids=values  # type: ignore[arg-type]
                    )
                self.assertEqual(
                    str(raised.exception),
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
                )

    def test_quarantined_prepare_denies_before_resolver_or_host_facts(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "resolve_local_macos_computer_host_facts"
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

        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        with _patched_host_facts() as host_facts:
            (record,) = _inspect(catalog)
            before_host_calls = host_facts.call_count
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(
                        catalog,
                        record.descriptor.resource_reference,
                    ),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(calls, 2)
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
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts() as host_facts,
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            before_host_calls = host_facts.call_count
            preparation = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )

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
            },
        )
        self.assertTrue(
            all(parameter.default is inspect.Parameter.empty for parameter in parameters.values())
        )

    def test_challenge_preparation_is_redacted_process_local_and_nonserializable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )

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
                "branespace.app.services.plugin_runtime.computer_mounts.uuid4",
                side_effect=(
                    HOST_GENERATION_ONE,
                    HOST_GENERATION_TWO,
                    RESOURCE_REFERENCE_ONE,
                    RESOURCE_REFERENCE_TWO,
                ),
            ),
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            second_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (first_record,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)
            with self.assertRaises(MountedComputerResourcesUnavailable) as stale:
                first_catalog.prepare_resource_for_challenge(
                    resource_reference=second_record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(stale.exception), MountedComputerResourcesUnavailable)
            preparation = first_catalog.prepare_resource_for_challenge(
                resource_reference=first_record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                second_catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000124",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            fork_handoff = ComputerResourceOperationHandoff()
            with (
                patch(
                    "branespace.app.services.plugin_runtime.computer_mounts._CURRENT_PROCESS_ID",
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
            with self.assertRaises(MountedComputerResourcesUnavailable):
                first_catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000127",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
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
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount(facets)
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

            quarantine_source = catalog.prepare_resource_for_challenge(
                resource_reference=records["Alias A"].descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            self.assertEqual(resolver_calls, {"a": 2, "b": 1})
            catalog.retain_process_local_quarantine(quarantine_source)
            with self.assertRaises(MountedComputerResourcesUnavailable) as local:
                catalog.prepare_resource_for_challenge(
                    resource_reference=records["Alias B"].descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(local.exception), MountedComputerResourcesUnavailable)

        self.assertEqual(resolver_calls, {"a": 2, "b": 1})
        self.assertEqual(manager.leases, [])
        self.assertGreaterEqual(manager.close_count, 1)

    def test_challenge_prepare_requires_handler_and_rebuilds_exact_dead_readiness(
        self,
    ) -> None:
        resolver_only_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=resolver_only_manager,
            ),
            _patched_host_facts(),
        ):
            resolver_only_catalog = _mount((_facet(resolver=_valid_resolver),))
            (resolver_only_record,) = _inspect(resolver_only_catalog)
            with self.assertRaises(MountedComputerResourcesUnavailable) as missing:
                resolver_only_catalog.prepare_resource_for_challenge(
                    resource_reference=(resolver_only_record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(missing.exception), MountedComputerResourcesUnavailable)
        self.assertEqual(resolver_only_manager.launch_count, 0)

        ready_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=ready_manager,
            ),
            _patched_host_facts(),
        ):
            ready_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (ready_record,) = _inspect(ready_catalog)
            ready_manager.proxies[-1].alive = False
            preparation = ready_catalog.prepare_resource_for_challenge(
                resource_reference=ready_record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )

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

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "resolve_local_macos_computer_host_facts",
                side_effect=lambda: current_host,
            ),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            current_declaration = _declaration(display_label="Drifted")
            with self.assertRaises(MountedComputerResourcesUnavailable) as resolver_drift:
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(resolver_drift.exception),
                MountedComputerResourcesUnavailable,
            )

        policy_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=policy_manager,
            ),
            _patched_host_facts(),
        ):
            policy_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (policy_record,) = _inspect(policy_catalog)
            policy_resource = policy_catalog._resources_by_reference[
                policy_record.descriptor.resource_reference
            ]
            object.__setattr__(
                policy_resource.policy,
                "challenge_lifetime_seconds",
                301,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable) as policy_drift:
                policy_catalog.prepare_resource_for_challenge(
                    resource_reference=policy_record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(policy_drift.exception),
                MountedComputerResourcesUnavailable,
            )

        limits_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=limits_manager,
            ),
            _patched_host_facts(),
        ):
            limits_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (limits_record,) = _inspect(limits_catalog)
            limits_resource = limits_catalog._resources_by_reference[
                limits_record.descriptor.resource_reference
            ]
            object.__setattr__(
                limits_resource.mounted_resource.descriptor.limits,
                "deadline_milliseconds",
                119_999,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable) as limits_drift:
                limits_catalog.prepare_resource_for_challenge(
                    resource_reference=limits_record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(limits_drift.exception),
                MountedComputerResourcesUnavailable,
            )

        host_manager = _FakeSupervisorManager()
        current_host = _host_facts()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=host_manager,
            ),
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "resolve_local_macos_computer_host_facts",
                side_effect=lambda: current_host,
            ),
        ):
            host_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (host_record,) = _inspect(host_catalog)
            current_host = _host_facts(host_principal_revision="sha256:" + "d" * 64)
            with self.assertRaises(MountedComputerResourcesUnavailable) as host_drift:
                host_catalog.prepare_resource_for_challenge(
                    resource_reference=host_record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(host_drift.exception),
                MountedComputerResourcesUnavailable,
            )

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
            with self.subTest(name=name):
                manager = _FakeSupervisorManager()
                facet = _facet(resolver=_valid_resolver, with_handler=True)
                with (
                    patch(
                        "branespace.app.services.plugin_runtime.computer_mounts."
                        "ComputerProviderSupervisorManager",
                        return_value=manager,
                    ),
                    _patched_host_facts(),
                ):
                    catalog = _mount((facet,))
                    (record,) = _inspect(catalog)
                    mutate(facet)
                    with self.assertRaises(MountedComputerResourcesUnavailable) as drift:
                        catalog.prepare_resource_for_challenge(
                            resource_reference=record.descriptor.resource_reference,
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                    self.assertIs(
                        type(drift.exception),
                        MountedComputerResourcesUnavailable,
                    )
                self.assertEqual(manager.leases, [])

    def test_challenge_prepare_registration_is_compatible_with_exact_execution(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            challenge_preparation = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            execution_preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=challenge_preparation,
                    operation_id="00000000-0000-4000-8000-000000000128",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            handoff = _freeze_resource(
                catalog,
                preparation=execution_preparation,
                operation_id="00000000-0000-4000-8000-000000000129",
            )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_repeated_challenge_prepare_keeps_only_latest_exact_proxy_custody(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            second = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=first,
                    operation_id="00000000-0000-4000-8000-000000000131",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            handoff = _freeze_resource(
                catalog,
                preparation=second,
                operation_id="00000000-0000-4000-8000-000000000132",
            )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_challenge_prepare_concurrent_stop_during_worker_rebuild_fences_result(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        restart_started = Event()
        release_restart = Event()
        stop_started = Event()
        original_restart = manager.restart_readiness

        def blocking_restart(proxy):
            restart_started.set()
            if not release_restart.wait(timeout=2):
                raise AssertionError("test did not release supervisor rebuild")
            return original_restart(proxy)

        prepared: list[object] = []
        failures: list[BaseException] = []

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            manager.proxies[-1].alive = False

            def prepare() -> None:
                try:
                    prepared.append(
                        catalog.prepare_resource_for_challenge(
                            resource_reference=(record.descriptor.resource_reference),
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                    )
                except BaseException as exception:
                    failures.append(exception)

            def stop() -> None:
                stop_started.set()
                catalog.stop()

            with patch.object(
                manager,
                "restart_readiness",
                side_effect=blocking_restart,
            ):
                prepare_thread = Thread(target=prepare)
                prepare_thread.start()
                self.assertTrue(restart_started.wait(timeout=2))
                stop_thread = Thread(target=stop)
                stop_thread.start()
                self.assertTrue(stop_started.wait(timeout=2))
                release_restart.set()
                prepare_thread.join(timeout=2)
                stop_thread.join(timeout=2)

            self.assertFalse(prepare_thread.is_alive())
            self.assertFalse(stop_thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(prepared), 1)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=prepared[0],  # type: ignore[arg-type]
                    operation_id="00000000-0000-4000-8000-000000000130",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )

        self.assertEqual(manager.restart_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_challenge_prepare_base_exception_after_registration_fences_publication(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_replace = MountedComputerResourceCatalog._replace_preparation_locked

        def replace_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            preparation,
        ) -> None:
            original_replace(catalog, preparation)
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "_replace_preparation_locked",
                    new=replace_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable) as interrupted,
            ):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(interrupted.exception),
                MountedComputerResourcesUnavailable,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertGreaterEqual(manager.close_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_challenge_prepare_scope_base_exception_after_work_fences_publication(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_run = PluginRuntimeOperationScope._run_while_active

        def run_then_interrupt(
            scope: PluginRuntimeOperationScope,
            work,
        ) -> None:
            original_run(scope, work)
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "_run_while_active",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable) as interrupted,
            ):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(interrupted.exception),
                MountedComputerResourcesUnavailable,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertGreaterEqual(manager.close_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_preparation_identity_drift_is_classified_in_normative_order(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            baseline = _identity(catalog, record.descriptor.resource_reference)
            cases = (
                (
                    replace(
                        baseline,
                        host_generation_id=str(HOST_GENERATION_TWO),
                        binding_digest="sha256:" + "4" * 64,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        binding_digest="sha256:" + "4" * 64,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.POLICY_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED,
                ),
            )
            for identity, expected_code in cases:
                with (
                    self.subTest(expected_code=expected_code),
                    self.assertRaises(MountedComputerResourceIdentityDrift) as raised,
                ):
                    catalog.prepare_resource(
                        resource_reference=record.descriptor.resource_reference,
                        identity=identity,
                        durable_quarantined_physical_resource_lock_ids=(),
                    )
                self.assertIs(raised.exception.code, expected_code)
                self.assertEqual(
                    str(raised.exception),
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
                )
                self.assertEqual(
                    repr(raised.exception),
                    "<mounted computer resource identity drift>",
                )
                with self.assertRaises(AttributeError):
                    raised.exception.code = expected_code  # type: ignore[misc]

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)

    def test_stop_is_idempotent_and_prevents_listing_and_prepare(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = _mount((_facet(resolver=resolver),))
        catalog.stop()
        catalog.stop()

        with patch(
            "branespace.app.services.plugin_runtime.computer_mounts."
            "resolve_local_macos_computer_host_facts"
        ) as host_facts:
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _inspect(catalog)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=str(RESOURCE_REFERENCE_ONE),
                    identity=_synthetic_identity(catalog),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(calls, 0)
        host_facts.assert_not_called()

    def test_stop_interruption_still_detaches_and_closes_then_later_retries(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_preparation_invalidation(_catalog) -> None:
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            self.assertTrue(record.execution_ready)
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "_invalidate_all_preparations_locked",
                    new=interrupt_preparation_invalidation,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                catalog.stop()
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _inspect(catalog)
            catalog.stop()

        self.assertEqual(manager.close_count, 2)
        self.assertEqual(manager.proxies[0].state, "closed")

    def test_catalog_representation_copy_and_pickle_do_not_expose_private_state(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))

        self.assertEqual(repr(catalog), "<mounted computer resource catalog>")
        self.assertNotIn(PROVIDER_ID, repr(catalog))
        self.assertNotIn(PLUGIN_ID, repr(catalog))
        self.assertNotIn(catalog.host_generation_id, repr(catalog))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(catalog)

    def test_catalog_constructs_exactly_one_owned_supervisor_manager(self) -> None:
        manager = _FakeSupervisorManager()
        with patch(
            "branespace.app.services.plugin_runtime.computer_mounts."
            "ComputerProviderSupervisorManager",
            return_value=manager,
        ) as constructor:
            catalog = _mount(())

        constructor.assert_called_once_with(app_home=Path("/fixture/.branespace"))
        catalog.stop()
        catalog.stop()
        self.assertEqual(manager.close_count, 2)

    def test_owned_supervisor_readiness_is_observed_without_relaunch(self) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (first,) = _inspect(catalog)
            (second,) = _inspect(catalog)

        self.assertTrue(first.execution_ready)
        self.assertTrue(second.execution_ready)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)

    def test_launch_failure_preserves_descriptor_and_allows_manager_fenced_retry(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        manager.launch_unavailable = True
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return _declaration()

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            manager.launch_unavailable = False
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(resolver_calls, 2)

    def test_interruption_after_manager_launch_before_slot_store_fences_relaunch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_ready_proxy_store(resource, name: str, value: object) -> None:
            if name == "ready_proxy" and value is not None:
                raise KeyboardInterrupt
            object.__setattr__(resource, name, value)

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000105",
            )
            with (
                patch(
                    "branespace.app.services.plugin_runtime.computer_mounts."
                    "_MountedComputerResource.__setattr__",
                    new=interrupt_ready_proxy_store,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(len(manager.proxies), 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertGreaterEqual(manager.close_count, 2)

    def test_false_final_ready_recognition_retains_proxy_for_exact_restart(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000109",
            )
            manager.reject_ready_recognition_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            manager.proxies[-1].alive = False
            recovered = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            recovered.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)

    def test_only_prepare_restarts_one_dead_ready_worker_after_fresh_validation(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (ready,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            (dead,) = _inspect(catalog)
            restart_count_before_prepare = manager.restart_count
            preparation = catalog.prepare_resource(
                resource_reference=ready.descriptor.resource_reference,
                identity=_identity(catalog, ready.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertTrue(ready.execution_ready)
        self.assertFalse(dead.execution_ready)
        self.assertEqual(
            dead.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(restart_count_before_prepare, 0)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(preparation.resource_reference, ready.descriptor.resource_reference)

    def test_failed_dead_worker_restart_falls_back_to_manager_fenced_launch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            manager.restart_unavailable = True
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(manager.close_count, 0)

    def test_fresh_resolver_failure_is_untyped_operational_and_retryable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        resolver_fails = False

        def resolver() -> ComputerResourceDescriptorDeclaration:
            if resolver_fails:
                raise RuntimeError("private provider failure")
            return _declaration()

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            resolver_fails = True
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            resolver_fails = False
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.close_count, 0)

    def test_fresh_host_probe_failure_is_untyped_and_fences_supervisor(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        host_unavailable = False

        def host_facts() -> ComputerHostFacts:
            if host_unavailable:
                raise ComputerHostFactsUnavailable
            return _host_facts()

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "resolve_local_macos_computer_host_facts",
                side_effect=host_facts,
            ),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            host_unavailable = True
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            host_unavailable = False
            with self.assertRaises(MountedComputerResourcesUnavailable) as fenced:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(fenced.exception), MountedComputerResourcesUnavailable)

        self.assertGreaterEqual(manager.close_count, 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))

    def test_malformed_fresh_declaration_latches_only_its_contribution_unavailable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current: object = _declaration()
        resolver_calls = 0

        def resolver() -> object:
            nonlocal resolver_calls
            resolver_calls += 1
            return current

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            current = object()
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            calls_after_malformed = resolver_calls
            current = _declaration()
            with self.assertRaises(MountedComputerResourcesUnavailable) as latched:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(latched.exception), MountedComputerResourcesUnavailable)
            (inspection,) = _inspect(catalog)

        self.assertEqual(resolver_calls, calls_after_malformed)
        self.assertFalse(inspection.execution_ready)
        self.assertEqual(
            inspection.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(manager.close_count, 0)

    def test_same_generation_declaration_drift_latches_resource_unavailable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current = _declaration()
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return current

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            stale_preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current = _declaration(display_label="Drifted computer")
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            calls_after_drift = resolver_calls
            current = _declaration()
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=stale_preparation,
                    operation_id="00000000-0000-4000-8000-000000000104",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            (latched,) = _inspect(catalog)

        self.assertEqual(resolver_calls, calls_after_drift)
        self.assertEqual(manager.restart_count, 0)
        self.assertFalse(latched.execution_ready)
        self.assertEqual(
            latched.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )

    def test_provider_declaration_drift_does_not_disable_an_unrelated_provider(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current_first = _declaration(display_label="Alias A")

        def first_resolver() -> ComputerResourceDescriptorDeclaration:
            return current_first

        def second_resolver() -> ComputerResourceDescriptorDeclaration:
            return _declaration(display_label="Alias B")

        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=first_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=second_resolver,
                with_handler=True,
            ),
        )
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount(facets)
            records = {record.descriptor.display_label: record for record in _inspect(catalog)}
            second_preparation = catalog.prepare_resource(
                resource_reference=records["Alias B"].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records["Alias B"].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current_first = _declaration(display_label="Alias A drifted")
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=records["Alias A"].descriptor.resource_reference,
                    identity=_identity(
                        catalog,
                        records["Alias A"].descriptor.resource_reference,
                    ),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            handoff = _freeze_resource(
                catalog,
                preparation=second_preparation,
                operation_id="00000000-0000-4000-8000-000000000106",
            )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertIsNotNone(manager.leases[-1])
        self.assertEqual(manager.close_count, 0)

    def test_host_principal_drift_fences_prepared_alias_before_provider_drift(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current_first = _declaration(display_label="Alias A")
        current_host = _host_facts()

        def first_resolver() -> ComputerResourceDescriptorDeclaration:
            return current_first

        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=first_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=lambda: _declaration(display_label="Alias B"),
                with_handler=True,
            ),
        )
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "resolve_local_macos_computer_host_facts",
                side_effect=lambda: current_host,
            ),
        ):
            catalog = _mount(facets)
            records = {record.descriptor.display_label: record for record in _inspect(catalog)}
            second_preparation = catalog.prepare_resource(
                resource_reference=records["Alias B"].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records["Alias B"].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current_first = _declaration(display_label="Alias A drifted")
            current_host = _host_facts(
                host_principal_revision="sha256:" + "d" * 64,
            )
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=records["Alias A"].descriptor.resource_reference,
                    identity=_identity(
                        catalog,
                        records["Alias A"].descriptor.resource_reference,
                    ),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            with self.assertRaises(MountedComputerResourceIdentityDrift) as stale:
                catalog.freeze_prepared_resource(
                    preparation=second_preparation,
                    operation_id="00000000-0000-4000-8000-000000000107",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            self.assertIs(
                stale.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )

        self.assertGreaterEqual(manager.close_count, 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))

    def test_preparation_is_linear_and_freezes_only_the_current_exact_proxy(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000101"
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            second = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=first,
                    operation_id=operation_id,
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            self.assertEqual(manager.proxies[-1].state, "ready")
            handoff = _freeze_resource(
                catalog,
                preparation=second,
                operation_id=operation_id,
            )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertIsNotNone(manager.leases[-1])
        self.assertEqual(manager.proxies[-1].state, "frozen")
        self.assertEqual(manager.restart_count, 0)

    def test_freeze_publishes_only_into_one_claimed_caller_owned_handoff(self) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            returned = catalog.freeze_prepared_resource(
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000114",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )

            self.assertIsNone(returned)
            self.assertIsNone(handoff.claim())
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()
            self.assertIsNotNone(
                handoff.invoke(
                    request=object(),
                    deadline_monotonic_ns=1,
                    limits=preparation.mounted_resource.descriptor.limits,
                )
            )
            with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
                handoff.invoke(
                    request=object(),
                    deadline_monotonic_ns=1,
                    limits=preparation.mounted_resource.descriptor.limits,
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.close_proven_pre_t1()
            catalog.stop()

        self.assertEqual(manager.leases[-1].close_count, 0)
        self.assertEqual(manager.leases[-1].proxy.state, "closed")
        self.assertEqual(manager.leases[-1].invocation_count, 1)
        self.assertEqual(
            repr(handoff),
            "<computer resource operation handoff redacted>",
        )
        self.assertFalse(hasattr(handoff, "lease"))
        self.assertFalse(hasattr(handoff, "payload"))
        self.assertFalse(hasattr(handoff, "close"))
        self.assertFalse(hasattr(handoff, "__dict__"))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(handoff)

    def test_caller_boundary_interruption_can_close_previously_stored_handoff(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_freeze = MountedComputerResourceCatalog.freeze_prepared_resource

        def freeze_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            *,
            preparation,
            operation_id: str,
            durable_quarantined_physical_resource_lock_ids,
            handoff: ComputerResourceOperationHandoff,
        ) -> None:
            original_freeze(
                catalog,
                preparation=preparation,
                operation_id=operation_id,
                durable_quarantined_physical_resource_lock_ids=(
                    durable_quarantined_physical_resource_lock_ids
                ),
                handoff=handoff,
            )
            raise KeyboardInterrupt("injected after publication before caller store")

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "freeze_prepared_resource",
                    new=freeze_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                try:
                    catalog.freeze_prepared_resource(
                        preparation=preparation,
                        operation_id="00000000-0000-4000-8000-000000000115",
                        durable_quarantined_physical_resource_lock_ids=(),
                        handoff=handoff,
                    )
                finally:
                    handoff.close_proven_pre_t1()
            handoff.close_proven_pre_t1()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].close_count, 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_handoff_does_not_swallow_base_exception_after_invocation_claim(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000123",
            )
            handoff.claim()
            manager.leases[-1].interrupt_invoke_once = True
            with self.assertRaises(KeyboardInterrupt):
                handoff.invoke(
                    request=object(),
                    deadline_monotonic_ns=1,
                    limits=preparation.mounted_resource.descriptor.limits,
                )
            with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
                handoff.invoke(
                    request=object(),
                    deadline_monotonic_ns=1,
                    limits=preparation.mounted_resource.descriptor.limits,
                )
            catalog.retain_process_local_quarantine(preparation)

        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")

    def test_handoff_is_one_freeze_only_and_cannot_cross_catalogs(self) -> None:
        first_manager = _FakeSupervisorManager()
        second_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            second_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (first_record,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)
            first_preparation = first_catalog.prepare_resource(
                resource_reference=first_record.descriptor.resource_reference,
                identity=_identity(
                    first_catalog,
                    first_record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            second_preparation = second_catalog.prepare_resource(
                resource_reference=second_record.descriptor.resource_reference,
                identity=_identity(
                    second_catalog,
                    second_record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            first_catalog.freeze_prepared_resource(
                preparation=first_preparation,
                operation_id="00000000-0000-4000-8000-000000000119",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                second_catalog.freeze_prepared_resource(
                    preparation=second_preparation,
                    operation_id="00000000-0000-4000-8000-000000000120",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=handoff,
                )
            self.assertEqual(second_manager.proxies[-1].state, "ready")
            self.assertEqual(second_manager.leases, [])
            handoff.close_proven_pre_t1()

        self.assertTrue(first_manager.leases[-1].closed)
        self.assertEqual(first_manager.leases[-1].close_count, 1)
        self.assertEqual(first_manager.leases[-1].invocation_count, 0)
        self.assertEqual(second_manager.close_count, 0)

    def test_handoff_is_not_claimable_until_operation_scope_revocation_finishes(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        revoke_entered = Event()
        allow_revoke = Event()
        original_revoke = PluginRuntimeOperationScope.revoke

        def blocking_revoke(scope: PluginRuntimeOperationScope) -> None:
            revoke_entered.set()
            if not allow_revoke.wait(2):
                raise RuntimeError("test did not release scope revocation")
            original_revoke(scope)

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            failures: list[BaseException] = []

            def freeze() -> None:
                try:
                    catalog.freeze_prepared_resource(
                        preparation=preparation,
                        operation_id="00000000-0000-4000-8000-000000000122",
                        durable_quarantined_physical_resource_lock_ids=(),
                        handoff=handoff,
                    )
                except BaseException as exception:
                    failures.append(exception)

            with patch.object(
                PluginRuntimeOperationScope,
                "revoke",
                new=blocking_revoke,
            ):
                thread = Thread(target=freeze)
                thread.start()
                self.assertTrue(revoke_entered.wait(2))
                with self.assertRaises(MountedComputerResourcesUnavailable):
                    handoff.claim()
                allow_revoke.set()
                thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(failures, [])
            self.assertIsNone(handoff.claim())
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.close_proven_pre_t1()
            catalog.stop()

        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")

    def test_handoff_publication_interruption_fences_and_never_claims_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_publish = ComputerResourceOperationHandoff._deposit_catalog_lease

        def publish_then_interrupt(
            handoff: ComputerResourceOperationHandoff,
            **arguments,
        ) -> None:
            original_publish(handoff, **arguments)
            raise KeyboardInterrupt("injected immediately after handoff publication")

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    ComputerResourceOperationHandoff,
                    "_deposit_catalog_lease",
                    new=publish_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000116",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=handoff,
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertGreaterEqual(manager.close_count, 1)

    def test_ordinary_exception_after_supervisor_freeze_return_fences_lost_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_freeze = _FakeSupervisorProxy.freeze_for_operation

        def freeze_then_raise(
            proxy: _FakeSupervisorProxy,
            operation_id: str,
        ) -> None:
            original_freeze(proxy, operation_id)
            raise RuntimeError("injected after effectful freeze return")

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    _FakeSupervisorProxy,
                    "freeze_for_operation",
                    new=freeze_then_raise,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000121",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=handoff,
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()

        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.proxies[-1].state, "closed")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertGreaterEqual(manager.fence_count, 1)

    def test_handoff_close_failure_fences_the_catalog(self) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000117",
            )
            manager.leases[-1].interrupt_close_once = True
            manager.interrupt_fence_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.close_proven_pre_t1()
            self.assertEqual(manager.proxies[-1].state, "frozen")
            handoff.close_proven_pre_t1()
            handoff.close_proven_pre_t1()

        self.assertEqual(manager.fence_count, 0)
        self.assertEqual(manager.close_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")
        self.assertEqual(manager.leases[-1].close_count, 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_handoff_rejects_forked_claim_without_touching_an_inherited_lock(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            catalog.freeze_prepared_resource(
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000118",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )
            with (
                patch(
                    "branespace.app.services.plugin_runtime.computer_mounts._CURRENT_PROCESS_ID",
                    return_value=9_999_999,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                handoff.claim()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_freeze_ready_recognition_interruption_fences_the_catalog(self) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000103"
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            manager.interrupt_ready_recognition = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id=operation_id,
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            manager.interrupt_ready_recognition = False
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertEqual(manager.proxies[0].state, "closed")
        self.assertGreaterEqual(manager.close_count, 2)

    def test_scope_revocation_interruption_after_freeze_fences_unpublished_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_revoke = PluginRuntimeOperationScope.revoke

        def revoke_then_interrupt(scope: PluginRuntimeOperationScope) -> None:
            original_revoke(scope)
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "revoke",
                    new=revoke_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000111",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_scope_runner_post_freeze_interruption_fences_unpublished_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_run = PluginRuntimeOperationScope._run_while_active

        def run_then_interrupt(
            scope: PluginRuntimeOperationScope,
            work,
        ) -> None:
            original_run(scope, work)
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "_run_while_active",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000112",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_catalog_runner_wrapper_post_freeze_interruption_is_outer_fenced(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_run = MountedComputerResourceCatalog._run_in_operation_scope

        def run_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            work,
            *,
            publication=None,
        ) -> None:
            original_run(
                catalog,
                work,
                publication=publication,
            )
            raise KeyboardInterrupt

        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "_run_in_operation_scope",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000113",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_quarantine_between_prepare_and_freeze_denies_and_local_union_is_alias_wide(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000102"
        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=_valid_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=_valid_resolver,
                with_handler=True,
            ),
        )
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount(facets)
            records = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=records[0].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[0].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=first,
                    operation_id=operation_id,
                    durable_quarantined_physical_resource_lock_ids=(
                        computer_resource_physical_lock_id(),
                    ),
                    handoff=ComputerResourceOperationHandoff(),
                )
            quarantine_source = catalog.prepare_resource(
                resource_reference=records[0].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[0].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            quarantine_handoff = _freeze_resource(
                catalog,
                preparation=quarantine_source,
                operation_id=operation_id,
            )
            pre_frozen_alias = catalog.prepare_resource(
                resource_reference=records[1].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[1].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            alias_handoff = _freeze_resource(
                catalog,
                preparation=pre_frozen_alias,
                operation_id="00000000-0000-4000-8000-000000000108",
            )
            catalog.retain_process_local_quarantine(quarantine_source)
            quarantined = _inspect(catalog)

        self.assertEqual(len(quarantined), 2)
        self.assertTrue(all(not record.execution_ready for record in quarantined))
        self.assertTrue(
            all(
                record.unavailable_code == COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED
                for record in quarantined
            )
        )
        with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
            alias_handoff.invoke(
                request=None,  # type: ignore[arg-type]
                deadline_monotonic_ns=1,
                limits=None,  # type: ignore[arg-type]
            )
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertIsInstance(quarantine_handoff, ComputerResourceOperationHandoff)
        self.assertGreaterEqual(manager.close_count, 2)

    def test_quarantine_close_interruption_cannot_report_success_and_retry_fences_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000110",
            )
            manager.interrupt_close_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.retain_process_local_quarantine(preparation)
            self.assertEqual(manager.leases[-1].proxy.state, "frozen")
            catalog.retain_process_local_quarantine(preparation)

        with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
            handoff.invoke(
                request=None,  # type: ignore[arg-type]
                deadline_monotonic_ns=1,
                limits=None,  # type: ignore[arg-type]
            )
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.close_count, 1)

    def test_preparation_is_redacted_nonserializable_and_not_cross_catalog(
        self,
    ) -> None:
        first_manager = _FakeSupervisorManager()
        second_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mounts."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            second_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(first_catalog)
            preparation = first_catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(
                    first_catalog,
                    record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                second_catalog.retain_process_local_quarantine(preparation)

        self.assertEqual(repr(preparation), "<prepared computer resource redacted>")
        self.assertFalse(hasattr(preparation, "__dict__"))
        self.assertFalse(hasattr(preparation, "payload"))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(preparation)

    def test_mount_api_has_no_supervisor_readiness_injection_escape_hatch(self) -> None:
        factory_parameters = set(inspect.signature(mount_computer_resources).parameters)
        constructor_parameters = set(inspect.signature(MountedComputerResourceCatalog).parameters)
        prepare_parameters = inspect.signature(
            MountedComputerResourceCatalog.prepare_resource
        ).parameters

        self.assertEqual(
            factory_parameters,
            {"app_home", "facets", "operation_scope_registry"},
        )
        self.assertEqual(
            constructor_parameters,
            {"app_home", "facets", "operation_scope_registry"},
        )
        self.assertEqual(
            set(prepare_parameters),
            {
                "self",
                "resource_reference",
                "identity",
                "durable_quarantined_physical_resource_lock_ids",
            },
        )
        self.assertTrue(
            all(
                parameter.default is inspect.Parameter.empty
                for parameter in prepare_parameters.values()
            )
        )
        for callable_value in (
            mount_computer_resources,
            MountedComputerResourceCatalog,
        ):
            signature = inspect.signature(callable_value)
            self.assertTrue(
                all(
                    parameter.default is inspect.Parameter.empty
                    for parameter in signature.parameters.values()
                )
            )
        for name in (
            "mark_supervisor_ready",
            "set_supervisor_readiness",
            "_mark_supervisor_ready",
            "_set_supervisor_readiness",
        ):
            self.assertFalse(hasattr(MountedComputerResourceCatalog, name))


class _FakeSupervisorLease:
    def __init__(
        self,
        *,
        manager: _FakeSupervisorManager,
        proxy: _FakeSupervisorProxy,
        operation_id: str,
    ) -> None:
        self.manager = manager
        self.proxy = proxy
        self.operation_id = operation_id
        self.closed = False
        self.close_count = 0
        self.interrupt_close_once = False
        self.interrupt_invoke_once = False
        self.invocation_count = 0

    def invoke(
        self,
        *,
        request=None,
        deadline_monotonic_ns: int = 0,
        limits=None,
    ) -> object:
        del request, deadline_monotonic_ns, limits
        if self.interrupt_invoke_once:
            self.interrupt_invoke_once = False
            raise KeyboardInterrupt
        if self.closed or self.proxy.state != "frozen" or not self.proxy.alive:
            raise ComputerProviderSupervisorOutcomeUnknownError
        self.invocation_count += 1
        return object()

    def close(self) -> None:
        if self.interrupt_close_once:
            self.interrupt_close_once = False
            raise KeyboardInterrupt
        self.close_count += 1
        self.closed = True
        self.proxy.state = "closed"


class _FakeSupervisorProxy:
    def __init__(
        self,
        *,
        manager: _FakeSupervisorManager,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> None:
        self.manager = manager
        self.recipe = recipe
        self.mounted_resource = mounted_resource
        self.binding = binding
        self.declaration = declaration
        self.alive = True
        self.state = "ready"

    def freeze_for_operation(self, operation_id: str) -> _FakeSupervisorLease:
        if self.state != "ready" or not self.alive:
            raise ComputerProviderSupervisorUnavailableError
        self.state = "frozen"
        lease = _FakeSupervisorLease(
            manager=self.manager,
            proxy=self,
            operation_id=operation_id,
        )
        self.manager.leases.append(lease)
        return lease

    def close(self) -> None:
        self.state = "closed"
        self.alive = False


class _FakeSupervisorManager:
    def __init__(self) -> None:
        self.close_count = 0
        self.fence_count = 0
        self.interrupt_fence_once = False
        self.launch_count = 0
        self.launch_unavailable = False
        self.interrupt_close_once = False
        self.interrupt_ready_recognition = False
        self.leases: list[_FakeSupervisorLease] = []
        self.proxies: list[_FakeSupervisorProxy] = []
        self.reject_ready_recognition_once = False
        self.restart_count = 0
        self.restart_unavailable = False

    def launch(
        self,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> _FakeSupervisorProxy:
        self.launch_count += 1
        if self.launch_unavailable:
            raise ComputerProviderSupervisorUnavailableError
        proxy = _FakeSupervisorProxy(
            manager=self,
            recipe=recipe,
            mounted_resource=mounted_resource,
            binding=binding,
            declaration=declaration,
        )
        self.proxies.append(proxy)
        return proxy

    def restart_readiness(
        self,
        proxy: _FakeSupervisorProxy,
    ) -> _FakeSupervisorProxy:
        self.restart_count += 1
        if (
            proxy not in self.proxies
            or proxy.state != "ready"
            or self.launch_unavailable
            or self.restart_unavailable
        ):
            raise ComputerProviderSupervisorUnavailableError
        proxy.close()
        replacement = _FakeSupervisorProxy(
            manager=self,
            recipe=proxy.recipe,
            mounted_resource=proxy.mounted_resource,
            binding=proxy.binding,
            declaration=proxy.declaration,
        )
        self.proxies.append(replacement)
        return replacement

    def recognizes_exact_ready_proxy(
        self,
        proxy: object,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        if self.interrupt_ready_recognition:
            raise KeyboardInterrupt
        if self.reject_ready_recognition_once:
            self.reject_ready_recognition_once = False
            return False
        return (
            type(proxy) is _FakeSupervisorProxy
            and proxy in self.proxies
            and proxy.manager is self
            and proxy.recipe is recipe
            and proxy.mounted_resource is mounted_resource
            and proxy.binding is binding
            and proxy.declaration == declaration
            and proxy.state == "ready"
            and proxy.alive
        )

    def recognizes_exact_frozen_lease(
        self,
        lease: object,
        *,
        operation_id: str,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: object,
        binding: object,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        return (
            type(lease) is _FakeSupervisorLease
            and lease in self.leases
            and not lease.closed
            and lease.operation_id == operation_id
            and lease.proxy.state == "frozen"
            and lease.proxy.recipe is recipe
            and lease.proxy.mounted_resource is mounted_resource
            and lease.proxy.binding is binding
            and lease.proxy.declaration == declaration
        )

    def close(self) -> None:
        if self.interrupt_close_once:
            self.interrupt_close_once = False
            raise KeyboardInterrupt
        self.close_count += 1
        self.fence_invocation_admission()

    def fence_invocation_admission(self) -> None:
        if self.interrupt_fence_once:
            self.interrupt_fence_once = False
            raise KeyboardInterrupt
        self.fence_count += 1
        for proxy in self.proxies:
            proxy.close()


def _mount(
    facets: tuple[ComputerProviderRuntimeFacet, ...],
) -> MountedComputerResourceCatalog:
    return mount_computer_resources(
        app_home=Path("/fixture/.branespace"),
        facets=facets,
        operation_scope_registry=PluginRuntimeOperationScopeRegistry(),
    )


def _freeze_resource(
    catalog: MountedComputerResourceCatalog,
    *,
    preparation,
    operation_id: str,
) -> ComputerResourceOperationHandoff:
    handoff = ComputerResourceOperationHandoff()
    catalog.freeze_prepared_resource(
        preparation=preparation,
        operation_id=operation_id,
        durable_quarantined_physical_resource_lock_ids=(),
        handoff=handoff,
    )
    return handoff


def _inspect(
    catalog: MountedComputerResourceCatalog,
    *,
    durable_quarantine_ids: tuple[str, ...] = (),
):
    return catalog.inspection_records(
        durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids
    )


def _identity(
    catalog: MountedComputerResourceCatalog,
    resource_reference: str,
) -> ComputerResourcePreparationIdentity:
    resource = catalog._resources_by_reference[resource_reference]
    return ComputerResourcePreparationIdentity(
        host_generation_id=catalog.host_generation_id,
        resource_reference=resource_reference,
        physical_resource_lock_id=resource.binding.physical_resource_lock_id,
        binding_digest=resource.binding.binding_digest,
        policy_digest=resource.policy.digest,
        limits_digest=resource.mounted_resource.descriptor.limits.digest,
    )


def _synthetic_identity(
    catalog: MountedComputerResourceCatalog,
    *,
    resource_reference: str = str(RESOURCE_REFERENCE_ONE),
) -> ComputerResourcePreparationIdentity:
    return ComputerResourcePreparationIdentity(
        host_generation_id=catalog.host_generation_id,
        resource_reference=resource_reference,
        physical_resource_lock_id=computer_resource_physical_lock_id(),
        binding_digest="sha256:" + "1" * 64,
        policy_digest="sha256:" + "2" * 64,
        limits_digest="sha256:" + "3" * 64,
    )


def _provider_id(suffix: str) -> str:
    return f"{PROVIDER_ID}.{suffix}"


def _facet(
    *,
    resolver,
    provider_id: str = PROVIDER_ID,
    with_handler: bool = False,
    windows_contract: bool = False,
) -> ComputerProviderRuntimeFacet:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=RiskClass.CRITICAL,
    )
    sidecar = ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            if windows_contract
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        ),
        contract_digest=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            if windows_contract
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
        ),
    )
    return ComputerProviderRuntimeFacet(
        provider=provider,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        contract_sidecar=sidecar,
        resource_resolver=ComputerResourceResolverReference(
            provider_id=provider_id,
            provider_plugin_id=PLUGIN_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            resolver=resolver,
        ),
        supervisor_launch_recipe=(
            ComputerSupervisorLaunchRecipe(
                provider_id=provider_id,
                provider_plugin_id=PLUGIN_ID,
                capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=ARTIFACT_REVISION,
                runtime_artifact_paths=("runtime.py",),
                runtime_entrypoint="runtime:register",
                steward_plugin_id=sidecar.steward_plugin_id,
                contract_id=sidecar.contract_id,
                contract_digest=sidecar.contract_digest,
            )
            if with_handler
            else None
        ),
    )


def _valid_resolver() -> ComputerResourceDescriptorDeclaration:
    return _declaration()


def _declaration(
    *,
    provider_resource_id: str = "private.local_resource",
    provider_principal_revision: str = "private-provider-principal-revision",
    display_label: str = "Local macOS computer",
    platform_family: str = "macos",
    declaration_type: type[ComputerResourceDescriptorDeclaration] = (
        ComputerResourceDescriptorDeclaration
    ),
) -> ComputerResourceDescriptorDeclaration:
    return declaration_type(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=provider_resource_id,
        provider_principal_revision=provider_principal_revision,
        display_label=display_label,
        target_kind="local_current_host",
        platform_family=platform_family,
        platform_release="15.5" if platform_family == "macos" else "6.12",
        platform_build="24F74" if platform_family == "macos" else "fixture-linux",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.posix.sh.v1",
                executable="/bin/sh",
                executable_revision="fixture-shell-revision",
                dialect_id="shell.posix.v1",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
        ),
        limits=ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120_000,
            stdout_bytes=786_432,
            stderr_bytes=786_432,
            argument_count=128,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=None,
            command_line_unit="none",
            concurrency=1,
        ),
    )


def _host_facts(
    *,
    host_principal_revision: str = HOST_PRINCIPAL_REVISION,
) -> ComputerHostFacts:
    return ComputerHostFacts(
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        host_principal_revision=host_principal_revision,
    )


def _patched_host_facts():
    return patch(
        "branespace.app.services.plugin_runtime.computer_mounts."
        "resolve_local_macos_computer_host_facts",
        return_value=_host_facts(),
    )


def _loading_result(facet: ComputerProviderRuntimeFacet) -> PluginRuntimeLoadingResult:
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(PLUGIN_ID),),
        providers=(facet.provider,),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        computer_provider_runtime_facets=(facet,),
    )


def _payload_evidence(value: object) -> tuple[set[str], set[object]]:
    keys: set[str] = set()
    scalar_values: set[object] = set()

    def visit(item: object) -> None:
        if isinstance(item, Mapping):
            for key, child in item.items():
                if isinstance(key, str):
                    keys.add(key)
                visit(child)
            return
        if isinstance(item, tuple | list):
            for child in item:
                visit(child)
            return
        if isinstance(item, str | int | bool) or item is None:
            scalar_values.add(item)

    visit(value)
    return keys, scalar_values


if __name__ == "__main__":
    unittest.main()
