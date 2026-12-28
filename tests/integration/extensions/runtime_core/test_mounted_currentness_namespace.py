"""Strict callers preserve full observation when mounted namespace evidence is insufficient."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness as currentness
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

_SELECTED = "fixture.selected"
_DIGEST = "sha256:" + "1" * 64
_ARTIFACT = "sha256:" + "2" * 64


def _activation(plugin_id, *, executable=True, pinned=True):
    return SimpleNamespace(
        plugin_id=plugin_id,
        manifest_digest=_DIGEST,
        runtime_artifact_revision=_ARTIFACT if pinned and executable else None,
        manifest=SimpleNamespace(
            runtime_artifacts=("runtime.py",) if pinned and executable else (),
            entrypoints={"python": "runtime:register"} if executable else {},
            capabilities=SimpleNamespace(requires=()),
        ),
    )


def _loading(activated):
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(ActivePluginDescriptor(item.plugin_id) for item in activated),
        providers=(),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(
        plugin_results=tuple(
            PluginRuntimeLoadResult(
                item.plugin_id,
                PluginRuntimeLoadState.LOADED
                if item.manifest.entrypoints
                else PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                "fixture",
            )
            for item in activated
        ),
        active_capabilities=registry,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(
                item.plugin_id, item.manifest_digest, item.runtime_artifact_revision
            )
            for item in activated
        ),
    )


class MountedCurrentnessNamespaceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path("/fixture/mounted-currentness")
        self.activated = [_activation(_SELECTED)]
        self.loading = _loading(self.activated)
        self.discovery = SimpleNamespace(records=(), errors=(), conflicts=())
        self.enterContext(
            patch.object(currentness, "discover_source_plugins", return_value=self.discovery)
        )
        self.enterContext(
            patch.object(
                currentness, "configuration_facts_for_home", return_value=(((), None), ((), None))
            )
        )
        self.enterContext(
            patch.object(currentness, "discover_activation_manifest_candidates", return_value=())
        )
        self.observation = self.enterContext(
            patch.object(
                currentness,
                "currently_activated_plugin_manifests",
                side_effect=lambda **kwargs: tuple(self.activated),
            )
        )
        self.enterContext(
            patch.object(
                currentness, "validate_providers_against_activated_contracts", return_value=None
            )
        )
        self.sidecars = self.enterContext(
            patch.object(currentness, "provider_contract_sidecars_for", return_value=((), None))
        )
        self.stage = self.enterContext(
            patch.object(
                currentness,
                "verify_plugin_runtime_artifact_stage",
                return_value=SimpleNamespace(artifacts=(SimpleNamespace(path="runtime.py"),)),
            )
        )

    def mount(self, loading=None):
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=loading or self.loading, source_roots=()
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        return mounted

    def inspect(self, mounted, *, strict=True):
        return currentness._require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            selected_plugin_ids=(_SELECTED,),
            require_unchanged_activation_namespace=strict,
        )

    def test_recoverable_python_contribution_requires_full_observation(self):
        self.activated.append(_activation("fixture.recoverable"))
        loading = _loading(self.activated)
        selected, other = loading.plugin_results
        for results in (
            (selected,),
            (selected, other, other),
            (selected, replace(other, state=PluginRuntimeLoadState.FAILED_IMPORT)),
            (selected, replace(other, state=PluginRuntimeLoadState.FAILED_ENTRYPOINT)),
            (selected, replace(other, state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)),
        ):
            with self.subTest(results=results):
                mounted = self.mount(replace(loading, plugin_results=results))
                with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
                    self.inspect(mounted)
        self.stage.assert_not_called()

    def test_unchanged_source_only_caller_does_not_require_executable_readiness(self):
        self.activated.append(_activation("fixture.declarative", executable=False))
        loading = _loading(self.activated)
        self.assertIs(self.inspect(self.mount(loading)), loading)

    def test_historical_loading_uncertainty_can_recover_only_through_full_observation(self):
        for changes in (
            {"source_error_count": 1},
            {"source_conflict_count": 1},
            {"lifecycle_error": "fixture historical lifecycle error"},
            {"activation_error": "fixture historical activation error"},
        ):
            with self.subTest(changes=changes):
                mounted = self.mount(replace(self.loading, **changes))
                with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
                    self.inspect(mounted)
                with self.assertRaises(ValueError) as caught:
                    self.inspect(mounted, strict=False)
                self.assertNotIsInstance(
                    caught.exception, currentness._MountedRuntimeNamespaceChanged
                )

    def test_selected_contract_reconstruction_failure_defers_to_original_loader_classification(
        self,
    ):
        mounted = self.mount()
        self.sidecars.return_value = (), "fixture changed package"
        with self.assertRaises(currentness._MountedRuntimeNamespaceChanged):
            self.inspect(mounted)
        with self.assertRaises(ValueError) as caught:
            self.inspect(mounted, strict=False)
        self.assertNotIsInstance(caught.exception, currentness._MountedRuntimeNamespaceChanged)
