from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadState
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from tests.support.extensions.construction_operator_runtime import (
    EXTERNAL_METADATA_PLUGIN_ID,
    EXTERNAL_METADATA_PROVIDER_ID,
    FRONTEND_PLUGIN_ID,
    GEOMETRY_CONTRACT_DIGEST,
    GEOMETRY_CONTRACT_ID,
    GEOMETRY_PLUGIN_ID,
    GEOMETRY_PROVIDER_ID,
    METADATA_CONTRACT_DIGEST,
    METADATA_CONTRACT_ID,
    METADATA_PLUGIN_ID,
    METADATA_PROVIDER_ID,
    build_plugin_authored_construction_runtime,
    construction_operator_call_count,
)


class PluginAuthoredConstructionOperatorLoadingTests(unittest.TestCase):
    def test_typed_operator_registration_loads_two_subjects_but_not_plain_app(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_plugin_authored_construction_runtime(Path(tmpdir))
            try:
                runtime = fixture.runtime_snapshot
                states = {result.plugin_id: result.state for result in runtime.plugin_results}
                self.assertEqual(
                    states,
                    {
                        FRONTEND_PLUGIN_ID: (PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT),
                        METADATA_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
                        EXTERNAL_METADATA_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
                        GEOMETRY_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
                    },
                )

                descriptors = tuple(runtime.active_capabilities.descriptors())
                self.assertEqual(
                    {
                        (
                            descriptor.provider_id,
                            descriptor.provider_plugin_id,
                            descriptor.capability_name,
                            descriptor.risk_class,
                        )
                        for descriptor in descriptors
                    },
                    {
                        (
                            METADATA_PROVIDER_ID,
                            METADATA_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            RiskClass.HIGH,
                        ),
                        (
                            GEOMETRY_PROVIDER_ID,
                            GEOMETRY_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            RiskClass.HIGH,
                        ),
                        (
                            EXTERNAL_METADATA_PROVIDER_ID,
                            EXTERNAL_METADATA_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            RiskClass.HIGH,
                        ),
                    },
                )
                self.assertEqual(
                    {
                        (
                            sidecar.provider_id,
                            sidecar.provider_plugin_id,
                            sidecar.capability_name,
                            sidecar.steward_plugin_id,
                            sidecar.contract_id,
                            sidecar.contract_digest,
                        )
                        for sidecar in runtime.provider_contract_sidecars
                    },
                    {
                        (
                            METADATA_PROVIDER_ID,
                            METADATA_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            METADATA_PLUGIN_ID,
                            METADATA_CONTRACT_ID,
                            METADATA_CONTRACT_DIGEST,
                        ),
                        (
                            GEOMETRY_PROVIDER_ID,
                            GEOMETRY_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            GEOMETRY_PLUGIN_ID,
                            GEOMETRY_CONTRACT_ID,
                            GEOMETRY_CONTRACT_DIGEST,
                        ),
                        (
                            EXTERNAL_METADATA_PROVIDER_ID,
                            EXTERNAL_METADATA_PLUGIN_ID,
                            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
                            METADATA_PLUGIN_ID,
                            METADATA_CONTRACT_ID,
                            METADATA_CONTRACT_DIGEST,
                        ),
                    },
                )
                activated = {
                    identity.plugin_id: identity for identity in runtime.activated_manifest_digests
                }
                self.assertEqual(set(activated), set(states))
                for sidecar in runtime.provider_contract_sidecars:
                    identity = activated[sidecar.provider_plugin_id]
                    self.assertIsNotNone(identity.runtime_artifact_revision)
                    self.assertEqual(
                        sidecar.activated_manifest_digest,
                        identity.manifest_digest,
                    )
                    self.assertEqual(
                        sidecar.runtime_artifact_revision,
                        identity.runtime_artifact_revision,
                    )
                self.assertEqual(len(runtime.provider_handlers), 3)
                self.assertTrue(
                    all(not handler.accepts_context for handler in runtime.provider_handlers)
                )
                self.assertEqual(
                    construction_operator_call_count(fixture, METADATA_PROVIDER_ID),
                    0,
                )
                self.assertEqual(
                    construction_operator_call_count(fixture, GEOMETRY_PROVIDER_ID),
                    0,
                )
                self.assertEqual(
                    construction_operator_call_count(
                        fixture,
                        EXTERNAL_METADATA_PROVIDER_ID,
                    ),
                    0,
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()
