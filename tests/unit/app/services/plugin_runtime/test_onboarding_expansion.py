from __future__ import annotations

import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch, sentinel

from branespace.app.services.extensions.runtime import (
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
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeRestartRequired,
    current_onboarding_runtime_plugin_ids,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

EXPANSION = "branespace.app.services.extensions.runtime.mounted.onboarding_expansion"
LOADER = f"{EXPANSION}.load_plugin_runtime_providers"
SCHEDULER_PLUGIN_ID = "ai.branespace.scheduler.local"
INDEPENDENT_TOOL_PLUGIN_ID = "ai.branespace.search.fixture"
UNRELATED_BROKEN_PLUGIN_ID = "ai.branespace.unrelated.broken"


# Synthetic publication for projection/concurrency tests; the selected native
# storage contract exercises real history, loading and activation.
_IDENTITY = CoreStoreIdentity(
    "00000000-0000-0000-0000-000000000001",
    "00000000-0000-0000-0000-000000000002",
    "00000000-0000-0000-0000-000000000003",
    "0" * 64,
)
_PUBLICATION = RuntimePublicationMetadata(
    cursor=ProfilePreparationChangeCursor(
        _IDENTITY.store_id, _IDENTITY.history_id, 0, None, None, None
    ),
    home=Path("synthetic"),
    storage_provider=sentinel.storage,
    native_stats_repository=sentinel.statistics,
    memory_native_vector_layouts=sentinel.memory_vector_layouts,
    history=CoreHistoryAdmission(_IDENTITY, _IDENTITY.history_id),
    source_records=(),
    source_errors=(),
    source_conflicts=(),
    releases=(),
    activation_namespace=(),
    activation_candidates=(),
)


def _mount(mounts: ExitStack, directory: str, current: PluginRuntimeLoadingResult):
    home = Path(directory) / "home"
    roots = (Path(directory) / "plugins",)
    mounted = mount_plugin_runtime(home=home, loading_result=current, source_roots=roots)
    mounts.callback(_stop, mounted)
    return home, roots, mounted


def _stop(mounted):
    asyncio.run(mounted.stop())


def _expand(home, roots, mounted, plugin_id) -> OnboardingRuntimeExpansionResult:
    return expand_mounted_onboarding_runtime(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        required_plugin_ids=(plugin_id,),
    )


def _expand_concurrently(home, roots, mounted, candidate):
    both_candidates_ready = Barrier(2)

    def load_candidate(**_kwargs: object) -> PluginRuntimeLoadingResult:
        both_candidates_ready.wait(timeout=2)
        return candidate

    def expand(_index: int) -> OnboardingRuntimeExpansionResult:
        return _expand(home, roots, mounted, SCHEDULER_PLUGIN_ID)

    with (
        patch(LOADER, side_effect=load_candidate),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        return tuple(executor.map(expand, range(2)))


class OnboardingRuntimeExpansionTests(unittest.TestCase):
    def setUp(self) -> None:
        # These synthetic runtime fixtures have no canonical event database.
        # Real release transitions are covered by the HTTP upgrade rehearsal.
        currentness = patch(
            f"{EXPANSION}._require_mounted_runtime_current",
            side_effect=lambda **kwargs: kwargs["mounted_runtime"].loading_result,
        )
        self.currentness = currentness.start()
        self.addCleanup(currentness.stop)

    def _assert_rejected(self, home, roots, mounted, plugin_id, candidate):
        with (
            patch(LOADER, return_value=candidate),
            self.assertRaises(OnboardingRuntimeExpansionError),
        ):
            _expand(home, roots, mounted, plugin_id)

    def test_ephemeral_runtime_requires_supplied_storage(self):
        for arguments in ({}, {"storage_provider": None}):
            with (
                self.subTest(arguments=arguments),
                patch(LOADER) as loader,
            ):
                with self.assertRaises(TypeError):
                    load_ephemeral_onboarding_runtime(
                        home=Path("unused"),
                        plugin_source_roots=(),
                        required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                        **arguments,
                    )
                loader.assert_not_called()

    def test_unreadable_currentness_is_unavailable_not_restart_or_ready(self) -> None:
        with TemporaryDirectory() as directory, ExitStack() as mounts:
            current = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)
            home, roots, mounted = _mount(mounts, directory, current)
            self.currentness.side_effect = ValueError("canonical read unavailable")
            with self.assertRaises(OnboardingRuntimeExpansionError) as raised:
                _expand(home, roots, mounted, SCHEDULER_PLUGIN_ID)
            self.assertNotIsInstance(raised.exception, OnboardingRuntimeRestartRequired)
            with self.assertRaises(OnboardingRuntimeExpansionError):
                current_onboarding_runtime_plugin_ids(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                )
            self.assertIs(mounted.loading_result, current)

    def test_concurrent_expansions_publish_once(self) -> None:
        for retained, failure in (
            ((), None),
            ((INDEPENDENT_TOOL_PLUGIN_ID,), UNRELATED_BROKEN_PLUGIN_ID),
        ):
            with (
                self.subTest(retained=retained, failure=failure),
                TemporaryDirectory() as directory,
                ExitStack() as mounts,
            ):
                current = runtime_with_loaded_plugins(retained, failed_plugin_id=failure)
                home, roots, mounted = _mount(mounts, directory, current)
                ids = (*retained, SCHEDULER_PLUGIN_ID)
                candidate = runtime_with_loaded_plugins(ids, failed_plugin_id=failure)
                results = _expand_concurrently(home, roots, mounted, candidate)

                self.assertEqual(sorted(result.changed for result in results), [False, True])
                for result in results:
                    self.assertEqual(result.loaded_plugin_ids, tuple(sorted(ids)))
                self.assertIs(mounted.loading_result, candidate)

    def test_shutdown_wins_over_candidate_publication(self) -> None:
        with TemporaryDirectory() as directory, ExitStack() as mounts:
            current = runtime_with_loaded_plugins(())
            home, roots, mounted = _mount(mounts, directory, current)
            candidate = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)

            def stop_before_returning_candidate(**_kwargs: object):
                mounts.close()
                return candidate

            with (
                patch(LOADER, side_effect=stop_before_returning_candidate),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                _expand(home, roots, mounted, SCHEDULER_PLUGIN_ID)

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


def runtime_with_loaded_plugins(
    plugin_ids: tuple[str, ...],
    *,
    digest_character: str = "a",
    failed_plugin_id: str | None = None,
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...] = (),
) -> PluginRuntimeLoadingResult:
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=(),
    )
    registry.seal()
    results = [
        PluginRuntimeLoadResult(
            plugin_id=plugin_id, state=PluginRuntimeLoadState.LOADED, detail="loaded"
        )
        for plugin_id in plugin_ids
    ]
    if failed_plugin_id is not None:
        results.append(
            PluginRuntimeLoadResult(
                plugin_id=failed_plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail="unrelated provider validation failed",
            )
        )
    return PluginRuntimeLoadingResult(
        _publication_metadata=_PUBLICATION,
        plugin_results=tuple(results),
        active_capabilities=registry,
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
