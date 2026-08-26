from __future__ import annotations

import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from branespace.app.services.plugin_runtime import (
    APP_LIFECYCLE_READY_SIGNAL,
    ActivatedPluginManifestDigest,
    AppLifecycleHookDescriptor,
    OnboardingRuntimeExpansionError,
    OnboardingRuntimeExpansionResult,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    expand_mounted_onboarding_runtime,
    load_ephemeral_onboarding_runtime,
    mount_plugin_runtime,
)

EXPANSION = "branespace.app.services.plugin_runtime.onboarding_expansion"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"


class OnboardingRuntimeExpansionTests(unittest.TestCase):
    def test_publishes_validated_candidate_once_and_then_is_idempotent(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = PluginRuntimeLoadingResult.empty()
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(OPENAI_PLUGIN_ID)

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ) as load:
                first = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )
                second = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            self.assertTrue(first.changed)
            self.assertEqual(first.expanded_plugin_ids, (OPENAI_PLUGIN_ID,))
            self.assertFalse(second.changed)
            self.assertIs(mounted.loading_result, candidate)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 1)
            load.assert_called_once()

    def test_noop_does_not_fail_for_an_unrelated_broken_onboarding_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=OPENAI_PLUGIN_ID,
                failed_plugin_id=AGENT_PLUGIN_ID,
            )
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )

            with patch(f"{EXPANSION}.load_plugin_runtime_providers") as load:
                result = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            self.assertFalse(result.changed)
            self.assertEqual(result.loaded_plugin_ids, (OPENAI_PLUGIN_ID,))
            self.assertEqual(result.expanded_plugin_ids, ())
            self.assertIs(mounted.loading_result, current)
            load.assert_not_called()

    def test_ephemeral_load_ignores_unrelated_broken_onboarding_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            candidate = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=OPENAI_PLUGIN_ID,
                failed_plugin_id=AGENT_PLUGIN_ID,
            )

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ):
                result = load_ephemeral_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            self.assertTrue(result.changed)
            self.assertEqual(result.loaded_plugin_ids, (OPENAI_PLUGIN_ID,))
            self.assertEqual(result.expanded_plugin_ids, (OPENAI_PLUGIN_ID,))

    def test_ephemeral_load_rejects_failure_of_required_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            candidate = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=AGENT_PLUGIN_ID,
                failed_plugin_id=OPENAI_PLUGIN_ID,
            )

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=candidate,
                ),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                load_ephemeral_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

    def test_concurrent_identical_expansions_publish_once_and_both_succeed(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=PluginRuntimeLoadingResult.empty(),
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(OPENAI_PLUGIN_ID)
            both_candidates_ready = Barrier(2)

            def load_candidate(**_kwargs: object) -> PluginRuntimeLoadingResult:
                both_candidates_ready.wait(timeout=2)
                return candidate

            def expand(_index: int) -> OnboardingRuntimeExpansionResult:
                return expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    side_effect=load_candidate,
                ),
                ThreadPoolExecutor(max_workers=2) as executor,
            ):
                results = tuple(executor.map(expand, range(2)))

            self.assertEqual(sorted(result.changed for result in results), [False, True])
            self.assertTrue(
                all(result.loaded_plugin_ids == (OPENAI_PLUGIN_ID,) for result in results)
            )
            self.assertIs(mounted.loading_result, candidate)

    def test_rejects_candidate_that_requires_startup_and_preserves_generation(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = PluginRuntimeLoadingResult.empty()
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(
                OPENAI_PLUGIN_ID,
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="not-admitted",
                        hook_plugin_id=OPENAI_PLUGIN_ID,
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
            )

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=candidate,
                ),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 0)

    def test_rejects_replacement_of_already_loaded_artifact(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(OPENAI_PLUGIN_ID, digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (OPENAI_PLUGIN_ID, AGENT_PLUGIN_ID),
                digest_character="b",
            )

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=candidate,
                ),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(AGENT_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)

    def test_shutdown_wins_over_candidate_publication(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = PluginRuntimeLoadingResult.empty()
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(OPENAI_PLUGIN_ID)

            def stop_before_returning_candidate(**_kwargs: object):
                asyncio.run(mounted.stop())
                return candidate

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    side_effect=stop_before_returning_candidate,
                ),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)


def runtime_with_loaded_plugin(
    plugin_id: str,
    *,
    digest_character: str = "a",
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...] = (),
) -> PluginRuntimeLoadingResult:
    return runtime_with_loaded_plugins(
        (plugin_id,),
        digest_character=digest_character,
        app_lifecycle_hooks=app_lifecycle_hooks,
    )


def runtime_with_loaded_and_failed_plugin(
    *,
    loaded_plugin_id: str,
    failed_plugin_id: str,
) -> PluginRuntimeLoadingResult:
    loaded = runtime_with_loaded_plugin(loaded_plugin_id)
    return PluginRuntimeLoadingResult(
        plugin_results=(
            *loaded.plugin_results,
            PluginRuntimeLoadResult(
                plugin_id=failed_plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail="unrelated provider validation failed",
            ),
        ),
        active_capabilities=loaded.active_capabilities,
        activated_manifest_digests=loaded.activated_manifest_digests,
    )


def runtime_with_loaded_plugins(
    plugin_ids: tuple[str, ...],
    *,
    digest_character: str,
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...] = (),
) -> PluginRuntimeLoadingResult:
    empty = PluginRuntimeLoadingResult.empty()
    return PluginRuntimeLoadingResult(
        plugin_results=tuple(
            PluginRuntimeLoadResult(
                plugin_id=plugin_id,
                state=PluginRuntimeLoadState.LOADED,
                detail="loaded",
            )
            for plugin_id in plugin_ids
        ),
        active_capabilities=empty.active_capabilities,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(
                plugin_id=plugin_id,
                manifest_digest="sha256:" + digest_character * 64,
                runtime_artifact_revision="sha256:" + digest_character * 64,
            )
            for plugin_id in plugin_ids
        ),
        app_lifecycle_hooks=app_lifecycle_hooks,
    )


if __name__ == "__main__":
    unittest.main()
