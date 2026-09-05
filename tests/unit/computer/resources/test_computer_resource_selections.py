from __future__ import annotations

import unittest

from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    derive_computer_selection_id,
    parse_computer_selection_id,
    revalidate_computer_selection_id,
)


class _StringSubclass(str):
    pass


class ComputerResourceSelectionTests(unittest.TestCase):
    def test_selection_id_has_fixed_domain_separated_vector(self) -> None:
        selection_id = derive_computer_selection_id(
            provider_plugin_id="ai.branespace.provider.computer.local_macos",
            provider_id="ai.branespace.provider.computer.local_macos.current_user",
            provider_resource_id="local_macos.current_user",
        )

        self.assertEqual(
            selection_id.value,
            "sha256:823fde4df081e008e64793cea982cf7541103a7c529bf7f0d49a6fef5f02cd5d",
        )
        self.assertEqual(str(selection_id), selection_id.value)
        self.assertEqual(repr(selection_id), "<computer selection id>")
        self.assertNotIn("local_macos", repr(selection_id))
        self.assertIs(revalidate_computer_selection_id(selection_id), selection_id)
        self.assertEqual(parse_computer_selection_id(selection_id.value), selection_id)

    def test_every_provider_owned_identity_part_changes_the_selection(self) -> None:
        base = {
            "provider_plugin_id": "provider.plugin.alpha",
            "provider_id": "provider.plugin.alpha.local",
            "provider_resource_id": "local.current_user",
        }
        original = derive_computer_selection_id(**base)

        variants = (
            {**base, "provider_plugin_id": "provider.plugin.beta"},
            {**base, "provider_id": "provider.plugin.alpha.other"},
            {**base, "provider_resource_id": "local.other_user"},
        )
        for variant in variants:
            with self.subTest(variant=variant):
                self.assertNotEqual(derive_computer_selection_id(**variant), original)

    def test_selection_id_parsing_and_revalidation_are_exact(self) -> None:
        digest = "sha256:" + "a" * 64
        invalid_values: tuple[object, ...] = (
            object(),
            _StringSubclass(digest),
            "sha256:" + "A" * 64,
            "sha256:" + "a" * 63,
            digest + " ",
        )
        for value in invalid_values:
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                parse_computer_selection_id(value)

        selection_id = ComputerSelectionId(digest)
        object.__setattr__(selection_id, "value", "sha256:" + "b" * 63)
        with self.assertRaises(ComputerResourceBindingValidationError):
            revalidate_computer_selection_id(selection_id)
        with self.assertRaises(ComputerResourceBindingValidationError):
            revalidate_computer_selection_id(digest)

    def test_derivation_rejects_noncanonical_provider_identity(self) -> None:
        with self.assertRaises(ComputerResourceBindingValidationError):
            derive_computer_selection_id(
                provider_plugin_id="provider.plugin",
                provider_id="Provider.Plugin.Local",
                provider_resource_id="local.current_user",
            )


if __name__ == "__main__":
    unittest.main()
