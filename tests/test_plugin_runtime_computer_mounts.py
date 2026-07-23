from __future__ import annotations

import copy
import inspect
import pickle
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from branespace.app.runtime.computer_host import ComputerHostFacts
from branespace.app.services.plugin_runtime.commands import PluginRuntimeLoadingResult
from branespace.app.services.plugin_runtime.computer_facets import (
    ComputerExecutionHandlerRegistration,
    ComputerProviderRuntimeFacet,
    ComputerResourceResolverReference,
)
from branespace.app.services.plugin_runtime.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
    mount_computer_resources,
)
from branespace.app.services.plugin_runtime.dtos import ProviderContractSidecarResult
from branespace.app.services.plugin_runtime.mount import (
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_runtime.scopes import (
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

            self.assertEqual(catalog.inspection_records(), ())
            self.assertEqual(catalog.inspection_records(), ())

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
            first = catalog.inspection_records()
            second = catalog.inspection_records()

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

            self.assertEqual(len(mounted.computer_resources.inspection_records()), 1)
            self.assertEqual(
                len(loaded_and_mounted.computer_resources.inspection_records()),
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
            (record,) = catalog.inspection_records()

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
            (record,) = catalog.inspection_records()

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
        )

    def test_handler_identity_still_requires_the_unavailable_supervisor(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        with _patched_host_facts():
            (record,) = catalog.inspection_records()

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )

    def test_quarantine_has_precedence_over_handler_and_supervisor_state(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        with _patched_host_facts():
            (ordinary,) = catalog.inspection_records()
            (quarantined,) = catalog.inspection_records(
                quarantined_physical_resource_lock_ids=(computer_resource_physical_lock_id(),)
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
            records = catalog.inspection_records()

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
            (first_record,) = first_catalog.inspection_records()
            (first_record_again,) = first_catalog.inspection_records()
            (second_record,) = second_catalog.inspection_records()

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
            records = _mount(facets).inspection_records()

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
                    catalog.prepare_resource(resource_reference=value)  # type: ignore[arg-type]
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
                        quarantined_physical_resource_lock_ids=values  # type: ignore[arg-type]
                    )
                self.assertEqual(
                    str(raised.exception),
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
                )

    def test_prepare_is_unavailable_without_resolving_or_reading_host_facts(self) -> None:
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
            catalog.prepare_resource(resource_reference=str(RESOURCE_REFERENCE_ONE))

        self.assertEqual(
            str(raised.exception),
            MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
        )
        self.assertEqual(calls, 0)
        host_facts.assert_not_called()

    def test_prepare_after_inspection_does_not_reresolve_or_reread_host_facts(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        with _patched_host_facts() as host_facts:
            (record,) = catalog.inspection_records()
            before_host_calls = host_facts.call_count
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(resource_reference=record.descriptor.resource_reference)

        self.assertEqual(calls, 1)
        self.assertEqual(host_facts.call_count, before_host_calls)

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
                catalog.inspection_records()
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(resource_reference=str(RESOURCE_REFERENCE_ONE))

        self.assertEqual(calls, 0)
        host_facts.assert_not_called()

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

    def test_mount_api_has_no_supervisor_readiness_injection_escape_hatch(self) -> None:
        factory_parameters = set(inspect.signature(mount_computer_resources).parameters)
        constructor_parameters = set(inspect.signature(MountedComputerResourceCatalog).parameters)

        self.assertEqual(
            factory_parameters,
            {"facets", "operation_scope_registry"},
        )
        self.assertEqual(
            constructor_parameters,
            {"facets", "operation_scope_registry"},
        )
        for name in (
            "mark_supervisor_ready",
            "set_supervisor_readiness",
            "_mark_supervisor_ready",
            "_set_supervisor_readiness",
        ):
            self.assertFalse(hasattr(MountedComputerResourceCatalog, name))


def _mount(
    facets: tuple[ComputerProviderRuntimeFacet, ...],
) -> MountedComputerResourceCatalog:
    return mount_computer_resources(
        facets=facets,
        operation_scope_registry=PluginRuntimeOperationScopeRegistry(),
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
        handler_registration=(
            ComputerExecutionHandlerRegistration(
                provider_id=provider_id,
                provider_plugin_id=PLUGIN_ID,
                capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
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


def _host_facts() -> ComputerHostFacts:
    return ComputerHostFacts(
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        host_principal_revision=HOST_PRINCIPAL_REVISION,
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
