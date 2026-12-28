from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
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
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    derive_computer_selection_id,
)
from tests.support.computer.resources.mounts import (
    ARTIFACT_REVISION,
    HOST_PRINCIPAL_REVISION,
    MANIFEST_DIGEST,
    PLUGIN_ID,
    PROVIDER_ID,
    RESOURCE_REFERENCE_ONE,
    RESOURCE_REFERENCE_TWO,
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _host_facts,
    _inspect,
    _loading_result,
    _mount,
    _patched_host_facts,
    _patched_supervisor,
    _payload_evidence,
    _provider_id,
    _valid_resolver,
)


class _DeclarationSubclass(ComputerResourceDescriptorDeclaration):
    pass


def _counted_resolver(calls: list[str], name: str = PROVIDER_ID, resolve=_valid_resolver):
    def resolver() -> object:
        calls.append(name)
        return resolve()

    return resolver


def _resource_references(*references):
    return patch(
        "branespace.app.services.extensions.runtime.computer.computer_mount_state.uuid4",
        side_effect=references,
    )


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_linux_host_mounts_only_matching_platform_and_posix_contract(self) -> None:
        catalog = _mount(
            (
                _facet(
                    provider_id=_provider_id("linux"),
                    resolver=lambda: _declaration(platform_family="linux"),
                ),
                _facet(provider_id=_provider_id("macos"), resolver=_valid_resolver),
                _facet(
                    provider_id=_provider_id("wrong_contract"),
                    resolver=lambda: _declaration(platform_family="linux"),
                    windows_contract=True,
                ),
            )
        )
        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts",
            return_value=_host_facts(platform_family="linux"),
        ):
            (record,) = _inspect(catalog)
        self.assertEqual(record.descriptor.platform_family, "linux")
        self.assertEqual(record.descriptor.argument_transport_id, "posix_argv")
        self.assertEqual(record.descriptor.platform_release, "6.12")

    def test_linux_mount_rejects_host_principal_drift_during_provider_resolution(self) -> None:
        catalog = _mount((_facet(resolver=lambda: _declaration(platform_family="linux")),))
        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts",
            side_effect=(
                _host_facts(platform_family="linux"),
                _host_facts(platform_family="linux", host_principal_revision="sha256:" + "d" * 64),
            ),
        ):
            self.assertEqual(_inspect(catalog), ())

    def test_empty_facets_are_lazy_and_never_read_host_facts(self) -> None:
        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts"
        ) as host_facts:
            catalog = _mount(())
            self.assertEqual(_inspect(catalog), ())
            self.assertEqual(_inspect(catalog), ())
        host_facts.assert_not_called()

    def test_first_inspection_resolves_once_and_later_listing_is_projection_only(
        self,
    ) -> None:
        calls: list[str] = []
        catalog = _mount((_facet(resolver=_counted_resolver(calls)),))
        with _patched_host_facts() as host_facts:
            first = _inspect(catalog)
            second = _inspect(catalog)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(host_facts.call_count, 2)

    def test_inspection_restarts_only_a_dead_unused_ready_worker(self) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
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
        calls: list[str] = []
        facet = _facet(resolver=_counted_resolver(calls))
        loading_result = _loading_result(facet)
        with (
            _patched_host_facts() as host_facts,
            patch(
                "branespace.app.services.extensions.runtime.mounted.mount.load_plugin_runtime_providers",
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
            self.assertEqual(len(calls), 0)
            host_facts.assert_not_called()
            loader.assert_called_once()
            self.assertEqual(len(_inspect(mounted.computer_resources)), 1)
            self.assertEqual(
                len(_inspect(loaded_and_mounted.computer_resources)),
                1,
            )
        self.assertEqual(len(calls), 2)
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
        calls: list[str] = []

        def fail() -> object:
            raise RuntimeError("private provider failure")

        good = _declaration(display_label="Valid local computer")
        subclass = _declaration(
            display_label="Subclass declaration",
            declaration_type=_DeclarationSubclass,
        )
        linux = _declaration(display_label="Wrong host platform", platform_family="linux")
        sidecar = _declaration()
        arbitrary = object()
        facets = tuple(
            _facet(
                provider_id=_provider_id(name),
                resolver=_counted_resolver(calls, name, resolve),
                windows_contract=windows,
            )
            for name, resolve, windows in (
                ("good", lambda: good, False),
                ("object", lambda: arbitrary, False),
                ("subclass", lambda: subclass, False),
                ("exception", fail, False),
                ("platform", lambda: linux, False),
                ("sidecar", lambda: sidecar, True),
            )
        )

        catalog = _mount(facets)
        with _patched_host_facts():
            records = _inspect(catalog)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].descriptor.display_label, "Valid local computer")
        self.assertCountEqual(
            calls, ("good", "object", "subclass", "exception", "platform", "sidecar")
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
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts"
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
        calls: list[str] = []
        facet = _facet(resolver=_counted_resolver(calls))
        with (
            _resource_references(RESOURCE_REFERENCE_ONE, RESOURCE_REFERENCE_TWO),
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
        self.assertEqual(len(calls), 2)

    def _assert_unavailable(self, operation, *, quarantine=(), **selection) -> None:
        with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
            operation(durable_quarantined_physical_resource_lock_ids=quarantine, **selection)
        self.assertEqual(str(raised.exception), MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

    def test_selection_is_stable_across_mounts_and_resolves_each_fresh_reference(
        self,
    ) -> None:
        facet = _facet(resolver=_valid_resolver, with_handler=True)
        with (
            _patched_supervisor(),
            _resource_references(RESOURCE_REFERENCE_ONE, RESOURCE_REFERENCE_TWO),
        ):
            catalogs = (_mount((facet,)), _mount((facet,)))
            references = []
            for catalog in catalogs:
                (record,) = _inspect(catalog)
                references.append(record.descriptor.resource_reference)
            self.assertNotEqual(references[0], references[1])
            first_selection, second_selection = (
                catalog.resolve_current_selection_id_for_resource_reference(
                    resource_reference=reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
                for catalog, reference in zip(catalogs, references, strict=True)
            )
            self.assertEqual(first_selection, second_selection)
            for catalog, expected in zip(
                catalogs, (RESOURCE_REFERENCE_ONE, RESOURCE_REFERENCE_TWO), strict=True
            ):
                self.assertEqual(
                    catalog.resolve_current_resource_reference_for_selection(
                        selection_id=first_selection,
                        durable_quarantined_physical_resource_lock_ids=(),
                    ),
                    str(expected),
                )
            self._assert_unavailable(
                catalogs[1].resolve_current_selection_id_for_resource_reference,
                resource_reference=references[0],
            )

    def test_selection_resolution_rejects_unknown_unready_and_quarantined_resources(
        self,
    ) -> None:
        with _patched_supervisor() as manager:
            ready = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(ready)
            reference = record.descriptor.resource_reference
            selection_for = ready.resolve_current_selection_id_for_resource_reference
            reference_for = ready.resolve_current_resource_reference_for_selection
            selection_id = selection_for(
                resource_reference=reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            observed, descriptor, binding = ready.inspect_ready_selection(
                resource_reference=reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            self.assertEqual(observed, selection_id)
            self.assertEqual(descriptor, record.descriptor)
            self.assertEqual(binding.resource_descriptor_digest, descriptor.descriptor_digest)
            self.assertEqual(binding.activated_manifest_digest, MANIFEST_DIGEST)
            self.assertFalse(manager.leases)

            quarantine = (computer_resource_physical_lock_id(),)
            self._assert_unavailable(
                ready.inspect_ready_selection, resource_reference=reference, quarantine=quarantine
            )
            for candidate in (ComputerSelectionId("sha256:" + "f" * 64), selection_id.value):
                with self.subTest(candidate=candidate):
                    self._assert_unavailable(reference_for, selection_id=candidate)
            self._assert_unavailable(
                selection_for, resource_reference=reference, quarantine=quarantine
            )
            self._assert_unavailable(
                reference_for, selection_id=selection_id, quarantine=quarantine
            )
            self._assert_unavailable(
                ready.prepare_resource_for_challenge, resource_reference=selection_id.value
            )

            unready = _mount((_facet(resolver=_valid_resolver),))
            (unready_record,) = _inspect(unready)
            expected_selection = derive_computer_selection_id(
                provider_plugin_id=PLUGIN_ID,
                provider_id=PROVIDER_ID,
                provider_resource_id=_valid_resolver().provider_resource_id,
            )
            self._assert_unavailable(
                unready.resolve_current_selection_id_for_resource_reference,
                resource_reference=unready_record.descriptor.resource_reference,
            )
            self._assert_unavailable(
                unready.resolve_current_resource_reference_for_selection,
                selection_id=expected_selection,
            )

    def test_selection_resolution_rejects_multiple_exact_matches(self) -> None:
        collision = ComputerSelectionId("sha256:" + "e" * 64)
        facets = tuple(
            _facet(provider_id=_provider_id(name), resolver=_valid_resolver, with_handler=True)
            for name in ("selection_a", "selection_b")
        )
        with (
            _patched_supervisor(),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "derive_computer_selection_id",
                return_value=collision,
            ),
        ):
            catalog = _mount(facets)
            records = _inspect(catalog)
            self.assertEqual(len(records), 2)
            self._assert_unavailable(
                catalog.resolve_current_resource_reference_for_selection, selection_id=collision
            )
            for record in records:
                self._assert_unavailable(
                    catalog.resolve_current_selection_id_for_resource_reference,
                    resource_reference=record.descriptor.resource_reference,
                )

    def test_duplicate_generated_resource_reference_omits_the_later_alias(self) -> None:
        calls: list[str] = []
        facets = tuple(
            _facet(
                provider_id=_provider_id(name),
                resolver=_counted_resolver(calls, name, resolve),
            )
            for name, resolve in (
                ("a", lambda: _declaration(display_label="First local computer")),
                ("b", lambda: _declaration(display_label="Second local computer")),
            )
        )
        with (
            _resource_references(RESOURCE_REFERENCE_ONE, RESOURCE_REFERENCE_ONE),
            _patched_host_facts(),
        ):
            records = _inspect(_mount(facets))

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].descriptor.display_label, "First local computer")
        self.assertCountEqual(calls, ("a", "b"))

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
                self._assert_unavailable(
                    catalog.prepare_resource, resource_reference=value, identity=object()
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
                self._assert_unavailable(catalog.inspection_records, quarantine=values)


if __name__ == "__main__":
    unittest.main()
