from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
    ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
    PluginRuntimeArtifactPhaseResult,
    manifest_contract_digest,
)
from tests.support.extensions.runtime_artifacts import (
    PLUGIN_ID,
    REVISION_A,
    activate_with_service,
    artifact_phase,
    plugin_manifest,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin


class RuntimeArtifactActivationFixtureTests(unittest.TestCase):
    def test_fixture_record_preparation_preserves_exact_single_retry(self):
        from contextlib import nullcontext

        from branespace.app.services.extensions.management.lifecycle import record_preparation
        from branespace.bootstrap.storage import runtime
        from branespace.kernel.services.extensions.plugins.activation import (
            ACTIVATION_RECORD_SCHEMA_REQUIRED,
        )
        from tests.support.plugins import lifecycle

        for activated in (True, False):
            with self.subTest(activated=activated):
                required = SimpleNamespace(
                    activated=False, failure_code=ACTIVATION_RECORD_SCHEMA_REQUIRED
                )
                completed = SimpleNamespace(
                    activated=activated,
                    failure_code=None if activated else ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED,
                    failure_detail=None if activated else "fixture retry failed",
                )
                custody = object()
                with (
                    patch.object(lifecycle, "install_plugin") as install,
                    patch.object(lifecycle, "enable_plugin") as enable,
                    patch.object(
                        lifecycle, "activate_plugin", side_effect=(required, completed)
                    ) as activate,
                    patch.object(
                        runtime, "personal_storage_maintenance", return_value=nullcontext(custody)
                    ) as maintenance,
                    patch.object(
                        record_preparation, "prepare_record_schema_under_maintenance"
                    ) as prepare,
                ):
                    expected = (
                        nullcontext()
                        if activated
                        else self.assertRaisesRegex(
                            AssertionError, ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED
                        )
                    )
                    with expected:
                        install_enable_activate_plugin(
                            Path("/fixture/home"), PLUGIN_ID, Path("/fixture/plugins")
                        )
                install.assert_called_once()
                enable.assert_called_once()
                maintenance.assert_called_once_with(Path("/fixture/home"))
                prepare.assert_called_once_with(
                    home=Path("/fixture/home"),
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=(Path("/fixture/plugins"),),
                    custody=custody,
                )
                self.assertEqual(activate.call_count, 2)
                self.assertEqual(activate.call_args_list[0], activate.call_args_list[1])


class RuntimeArtifactManifestTests(unittest.TestCase):
    def test_manifest_rejects_invalid_provider_runtime_artifacts(self) -> None:
        valid = {
            "provider_id": "ai.branespace.fixture.embedding",
            "capability_name": "model.embed",
            "artifact_paths": ["runtime.py"],
        }
        cases = (
            ("not a list", {}, "must be a list"),
            ("item not an object", [7], "items must be objects"),
            (
                "missing field",
                [{"provider_id": valid["provider_id"], "capability_name": "model.embed"}],
                "missing fields: artifact_paths",
            ),
            (
                "unknown field",
                [valid | {"extra": True}],
                "unknown fields: extra",
            ),
            (
                "unsupported capability",
                [valid | {"capability_name": "model.infer"}],
                "capability_name is not supported",
            ),
            (
                "empty subset",
                [valid | {"artifact_paths": []}],
                "artifact_paths must not be empty",
            ),
            (
                "path outside whole runtime",
                [valid | {"artifact_paths": ["other.py"]}],
                "must be a subset",
            ),
            (
                "duplicate identity",
                [valid, dict(valid)],
                "duplicate provider and capability identities",
            ),
        )
        for label, declarations, expected in cases:
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    expected,
                ),
            ):
                plugin_manifest(
                    runtime_artifacts=["runtime.py"],
                    provider_runtime_artifacts=declarations,
                    provided_capabilities=[{"name": "model.embed", "risk_class": "high"}],
                )

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "must reference a capability provided",
        ):
            plugin_manifest(
                runtime_artifacts=["runtime.py"],
                provider_runtime_artifacts=[valid],
            )


class RuntimeArtifactActivationServiceTests(unittest.TestCase):
    def test_stale_or_foreign_runtime_artifact_phase_is_not_current(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])
        digest = manifest_contract_digest(manifest)
        phases = (
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id="ai.branespace.fixture.other",
                manifest_digest=digest,
                artifact_paths=manifest.runtime_artifacts,
                runtime_artifact_revision=REVISION_A,
            ),
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id=PLUGIN_ID,
                manifest_digest="sha256:" + "c" * 64,
                artifact_paths=manifest.runtime_artifacts,
                runtime_artifact_revision=REVISION_A,
            ),
            PluginRuntimeArtifactPhaseResult.completed(
                plugin_id=PLUGIN_ID,
                manifest_digest=digest,
                artifact_paths=("different.py",),
                runtime_artifact_revision=REVISION_A,
            ),
        )

        for phase in phases:
            with self.subTest(phase=phase):
                result, events = activate_with_service(
                    manifest=manifest,
                    runtime_artifact_phase_result=phase,
                )

                self.assertFalse(result.activated)
                self.assertEqual(
                    result.failure_code,
                    ACTIVATION_RUNTIME_ARTIFACT_PHASE_REQUIRED,
                )
                self.assertEqual(len(events), 1)

    def test_final_host_stage_verification_is_required_before_success(self) -> None:
        manifest = plugin_manifest(runtime_artifacts=["runtime.py"])

        result, events = activate_with_service(
            manifest=manifest,
            runtime_artifact_phase_result=artifact_phase(manifest, REVISION_A),
            runtime_artifact_phase_valid=False,
        )

        self.assertFalse(result.activated)
        self.assertEqual(result.failure_code, ACTIVATION_RUNTIME_ARTIFACT_PHASE_FAILED)
        self.assertEqual(events[0].event_type, PLUGIN_ACTIVATION_FAILED_EVENT_TYPE)


if __name__ == "__main__":
    unittest.main()
