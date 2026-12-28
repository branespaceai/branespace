from __future__ import annotations

import unittest

from branespace.kernel.domain.computer.resources.resource_descriptors import (
    computer_resource_physical_lock_id,
    computer_resource_principal_digest,
)
from tests.support.computer.resources.bindings import (
    _binding,
)
from tests.support.computer.resources.descriptors import (
    _declaration,
)


class ComputerResourceBindingDomainTests(unittest.TestCase):
    def test_principal_and_physical_lock_fixed_vectors(self) -> None:
        self.assertEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
            "sha256:987db4bd6e0a32594bb7135f1ce54d3459ee44211b567d7f1b5d15c29b5633e3",
        )
        self.assertEqual(
            computer_resource_physical_lock_id(),
            "sha256:336d08b0ecda9beed8477b4d8a0bd5374641d407e4ae9e36b0846d75e06675cc",
        )
        self.assertNotEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-502",
            ),
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
        )

    def test_provider_aliases_share_one_physical_lock_but_not_one_binding(self) -> None:
        alpha = _binding()
        beta_declaration = _declaration(provider_resource_id="alternative.current_host")
        beta = _binding(
            declaration=beta_declaration,
            provider_id="provider.local.beta",
            provider_plugin_id="ai.branespace.computer.alternative",
        )
        changed_principal = _binding(host_principal_revision="host-user-502")

        self.assertEqual(alpha.physical_resource_lock_id, beta.physical_resource_lock_id)
        self.assertEqual(
            alpha.physical_resource_lock_id,
            changed_principal.physical_resource_lock_id,
        )
        self.assertNotEqual(alpha.binding_digest, beta.binding_digest)
        self.assertEqual(beta.provider_resource_id, beta_declaration.provider_resource_id)
        self.assertNotEqual(alpha.principal_digest, changed_principal.principal_digest)
        self.assertNotEqual(alpha.binding_digest, changed_principal.binding_digest)


if __name__ == "__main__":
    unittest.main()
