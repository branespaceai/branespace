from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.plugin_runtime.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.plugin_runtime.mount import (
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
    COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
)
from tests.support.computer.runtime_mounts import (
    ARTIFACT_REVISION,
    HOST_GENERATION_ONE,
    HOST_GENERATION_TWO,
    HOST_PRINCIPAL_REVISION,
    MANIFEST_DIGEST,
    PLUGIN_ID,
    PROVIDER_ID,
    RESOURCE_REFERENCE_ONE,
    RESOURCE_REFERENCE_TWO,
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _inspect,
    _loading_result,
    _mount,
    _patched_host_facts,
    _payload_evidence,
    _provider_id,
    _valid_resolver,
)


class _DeclarationSubclass(ComputerResourceDescriptorDeclaration):
    pass


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_empty_facets_are_lazy_and_never_read_host_facts(self) -> None:
        with patch(
            "branespace.app.services.plugin_runtime.computer_mount_state."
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

    def test_inspection_restarts_only_a_dead_unused_ready_worker(self) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.plugin_runtime.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (before,) = _inspect(catalog)
            manager.proxies[-1].alive = False

            (after,) = _inspect(catalog)

        self.assertTrue(before.execution_ready)
        self.assertTrue(after.execution_ready)
        self.assertEqual(before.descriptor, after.descriptor)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 1)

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
            "branespace.app.services.plugin_runtime.computer_mount_state."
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
                "branespace.app.services.plugin_runtime.computer_mount_state.uuid4",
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
                "branespace.app.services.plugin_runtime.computer_mount_state.uuid4",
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


if __name__ == "__main__":
    unittest.main()
