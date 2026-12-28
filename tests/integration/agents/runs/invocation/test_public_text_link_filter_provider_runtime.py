from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.plugins.catalog import (
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.substrate.home import initialized_home

PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"


class PublicTextLinkFilterProviderRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.app_home = initialized_home(root)
        install_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        enable_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        activation = activate_plugin(
            home=cls.app_home,
            plugin_id=PLUGIN_ID,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id="test-user",
        )
        if not activation.activated:
            raise AssertionError(
                f"public text link-filter activation failed: {activation.failure_detail}"
            )
        cls.runtime = cls.enterClassContext(
            load_plugin_runtime_providers(
                home=cls.app_home, plugin_source_roots=PLUGIN_SOURCE_ROOTS
            )
        )
        cls.provider = _only(
            cls.runtime.active_capabilities.descriptors(),
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.handler_reference = _only(
            cls.runtime.provider_handlers,
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.provider_error_type = inspect.unwrap(cls.handler_reference.handler).__globals__[
            "PublicTextLinkFilterProviderError"
        ]
        cls.sidecar = _only(
            cls.runtime.provider_contract_sidecars,
            lambda value: value.provider_id == PROVIDER_ID,
        )
        cls.runtime_identity = _only(
            cls.runtime.activated_manifest_digests,
            lambda value: value.plugin_id == PLUGIN_ID,
        )
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        cls.source_record = _only(
            discovery.records,
            lambda value: value.manifest.id == PLUGIN_ID,
        )
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        cls.package = _only(
            catalog.packages(),
            lambda value: (
                value.declared_steward_plugin_id
                == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
                and value.contract_id == AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
            ),
        )

    def test_provider_explicitly_exposes_no_semantic_safety_guarantee(self) -> None:
        globals_ = inspect.unwrap(self.handler_reference.handler).__globals__

        self.assertIs(
            globals_["PUBLIC_TEXT_LINK_FILTER_PROVIDES_SEMANTIC_SAFETY_GUARANTEE"],
            False,
        )
        self.assertEqual(
            globals_["PUBLIC_TEXT_LINK_FILTER_REPLACEMENT"],
            "[link removed]",
        )


def _only(values, predicate):
    matches = tuple(value for value in values if predicate(value))
    if len(matches) != 1:
        raise AssertionError(f"expected exactly one matching value, got {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
