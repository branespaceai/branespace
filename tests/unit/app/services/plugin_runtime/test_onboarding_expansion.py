from __future__ import annotations

import asyncio
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch, sentinel

from branespace.app.services.extensions.runtime import (
    APP_LIFECYCLE_READY_SIGNAL,
    ActivatedPluginManifestDigest,
    AppLifecycleHookDescriptor,
    OnboardingRuntimeExpansionError,
    OnboardingRuntimeExpansionResult,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    expand_mounted_onboarding_runtime,
    load_ephemeral_onboarding_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOptionsResolverReference,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _MountedRuntimeParticipantChanged,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeRestartRequired,
    _host_onboarding_plugin_ids,
    _require_approved_pre_import_releases,
    current_onboarding_runtime_plugin_ids,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.app.services.onboarding.provider_catalog import onboarding_provider_policy
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

EXPANSION = "branespace.app.services.extensions.runtime.mounted.onboarding_expansion"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
SCHEDULER_PLUGIN_ID = "ai.branespace.scheduler.local"
AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
INDEPENDENT_TOOL_PLUGIN_ID = "ai.branespace.search.fixture"
UNRELATED_BROKEN_PLUGIN_ID = "ai.branespace.unrelated.broken"
INDEPENDENT_TOOL_PROVIDER_ID = "ai.branespace.search.fixture.web_search"
INDEPENDENT_TOOL_CONNECTION_TYPE_ID = "ai.branespace.search.fixture.connection.account"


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

    def test_foreign_storage_or_history_candidate_does_not_replace_runtime(self):
        for field, value in (
            ("storage_provider", sentinel.other_storage),
            ("native_stats_repository", sentinel.other_statistics),
            ("memory_native_vector_layouts", sentinel.other_memory_vector_layouts),
            ("history", None),
            (
                "history",
                CoreHistoryAdmission(
                    replace(_IDENTITY, store_id="00000000-0000-0000-0000-000000000004"),
                    _IDENTITY.history_id,
                ),
            ),
        ):
            with self.subTest(field=field), TemporaryDirectory() as directory:
                home = Path(directory) / "home"
                roots = (Path(directory) / "plugins",)
                current = runtime_with_loaded_plugins((), digest_character="a")
                mounted = mount_plugin_runtime(
                    home=home, loading_result=current, source_roots=roots
                )
                candidate = replace(
                    runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID),
                    _publication_metadata=replace(_PUBLICATION, **{field: value}),
                )
                with (
                    patch(f"{EXPANSION}.load_plugin_runtime_providers", return_value=candidate),
                    self.assertRaises(OnboardingRuntimeExpansionError),
                ):
                    expand_mounted_onboarding_runtime(
                        home=home,
                        plugin_source_roots=roots,
                        mounted_runtime=mounted,
                        required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                    )
                self.assertIs(mounted.loading_result, current)
                asyncio.run(mounted.stop())

    def test_ephemeral_runtime_requires_supplied_storage(self):
        for arguments in ({}, {"storage_provider": None}):
            with (
                self.subTest(arguments=arguments),
                patch(f"{EXPANSION}.load_plugin_runtime_providers") as loader,
            ):
                with self.assertRaises(TypeError):
                    load_ephemeral_onboarding_runtime(
                        home=Path("unused"),
                        plugin_source_roots=(),
                        required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                        **arguments,
                    )
                loader.assert_not_called()

    def test_noop_rejects_changed_release_without_loading_replacement(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)
            mounted = mount_plugin_runtime(home=home, loading_result=current, source_roots=roots)
            self.currentness.side_effect = _MountedRuntimeParticipantChanged
            with patch(f"{EXPANSION}.load_plugin_runtime_providers") as load:
                with self.assertRaises(OnboardingRuntimeRestartRequired):
                    expand_mounted_onboarding_runtime(
                        home=home,
                        plugin_source_roots=roots,
                        mounted_runtime=mounted,
                        required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                    )
                self.assertEqual(
                    current_onboarding_runtime_plugin_ids(
                        home=home,
                        plugin_source_roots=roots,
                        mounted_runtime=mounted,
                    ),
                    (),
                )
            load.assert_not_called()
            self.assertIs(mounted.loading_result, current)

    def test_unreadable_currentness_is_unavailable_not_restart_or_ready(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)
            mounted = mount_plugin_runtime(home=home, loading_result=current, source_roots=roots)
            self.currentness.side_effect = ValueError("canonical read unavailable")
            with self.assertRaises(OnboardingRuntimeExpansionError) as raised:
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )
            self.assertNotIsInstance(raised.exception, OnboardingRuntimeRestartRequired)
            with self.assertRaises(OnboardingRuntimeExpansionError):
                current_onboarding_runtime_plugin_ids(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                )
            self.assertIs(mounted.loading_result, current)

    def test_publishes_validated_candidate_once_and_then_is_idempotent(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugins((), digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ) as load:
                first = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )
                second = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertTrue(first.changed)
            self.assertEqual(first.expanded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            self.assertFalse(second.changed)
            self.assertIs(mounted.loading_result, candidate)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 1)
            load.assert_called_once_with(
                review_selection=_require_approved_pre_import_releases,
                home=home,
                plugin_source_roots=roots,
                included_plugin_ids=frozenset({SCHEDULER_PLUGIN_ID}),
                storage_provider=sentinel.storage,
                native_stats_repository=sentinel.statistics,
                memory_native_vector_layouts=sentinel.memory_vector_layouts,
                expected_history=_PUBLICATION.history,
            )

    def test_noop_does_not_fail_for_an_unrelated_broken_onboarding_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=SCHEDULER_PLUGIN_ID,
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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertFalse(result.changed)
            self.assertEqual(result.loaded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            self.assertEqual(result.expanded_plugin_ids, ())
            self.assertIs(mounted.loading_result, current)
            load.assert_not_called()

    def test_ephemeral_load_ignores_unrelated_broken_onboarding_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            candidate = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=SCHEDULER_PLUGIN_ID,
                failed_plugin_id=AGENT_PLUGIN_ID,
            )

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ) as load:
                result = load_ephemeral_onboarding_runtime(
                    storage_provider=sentinel.storage,
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertTrue(result.changed)
            self.assertEqual(result.loaded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            self.assertEqual(result.expanded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            load.assert_called_once_with(
                review_selection=_require_approved_pre_import_releases,
                home=home,
                plugin_source_roots=roots,
                included_plugin_ids=_host_onboarding_plugin_ids(),
                storage_provider=sentinel.storage,
            )

    def test_ephemeral_load_rejects_failure_of_required_plugin(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            candidate = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=AGENT_PLUGIN_ID,
                failed_plugin_id=SCHEDULER_PLUGIN_ID,
            )

            with (
                patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=candidate,
                ),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                load_ephemeral_onboarding_runtime(
                    storage_provider=sentinel.storage,
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

    def test_concurrent_identical_expansions_publish_once_and_both_succeed(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=runtime_with_loaded_plugins((), digest_character="a"),
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)
            both_candidates_ready = Barrier(2)

            def load_candidate(**_kwargs: object) -> PluginRuntimeLoadingResult:
                both_candidates_ready.wait(timeout=2)
                return candidate

            def expand(_index: int) -> OnboardingRuntimeExpansionResult:
                return expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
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
                all(result.loaded_plugin_ids == (SCHEDULER_PLUGIN_ID,) for result in results)
            )
            self.assertIs(mounted.loading_result, candidate)

    def test_concurrent_expansion_tolerates_same_unrelated_failure(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
                failed_plugin_id=UNRELATED_BROKEN_PLUGIN_ID,
            )
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            loaded_candidate = runtime_with_loaded_plugins(
                (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
                digest_character="a",
            )
            candidate = replace(
                loaded_candidate,
                plugin_results=(
                    *loaded_candidate.plugin_results,
                    PluginRuntimeLoadResult(
                        plugin_id=UNRELATED_BROKEN_PLUGIN_ID,
                        state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                        detail="unrelated provider validation failed",
                    ),
                ),
            )
            both_candidates_ready = Barrier(2)

            def load_candidate(**_kwargs: object) -> PluginRuntimeLoadingResult:
                both_candidates_ready.wait(timeout=2)
                return candidate

            def expand(_index: int) -> OnboardingRuntimeExpansionResult:
                return expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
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
                all(
                    result.loaded_plugin_ids
                    == tuple(sorted((INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID)))
                    for result in results
                )
            )
            self.assertIs(mounted.loading_result, candidate)

    def test_rejects_candidate_that_requires_startup_and_preserves_generation(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugins((), digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(
                SCHEDULER_PLUGIN_ID,
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="not-admitted",
                        hook_plugin_id=SCHEDULER_PLUGIN_ID,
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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 0)

    def test_rejects_replacement_of_already_loaded_artifact(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID, digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (SCHEDULER_PLUGIN_ID, AGENT_PLUGIN_ID),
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

    def test_retains_exact_unrelated_runtime_while_adding_requested_runtime(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(INDEPENDENT_TOOL_PLUGIN_ID)
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
                digest_character="a",
            )

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ) as load:
                result = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertTrue(result.changed)
            self.assertEqual(result.expanded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            self.assertIs(mounted.loading_result, candidate)
            retained = next(
                identity
                for identity in candidate.activated_manifest_digests
                if identity.plugin_id == INDEPENDENT_TOOL_PLUGIN_ID
            )
            self.assertEqual(retained, current.activated_manifest_digests[0])
            load.assert_called_once_with(
                review_selection=_require_approved_pre_import_releases,
                home=home,
                plugin_source_roots=roots,
                included_plugin_ids=frozenset({INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID}),
                storage_provider=sentinel.storage,
                native_stats_repository=sentinel.statistics,
                memory_native_vector_layouts=sentinel.memory_vector_layouts,
                expected_history=_PUBLICATION.history,
            )

    def test_unrelated_failed_plugin_does_not_block_requested_runtime_addition(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_and_failed_plugin(
                loaded_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
                failed_plugin_id=UNRELATED_BROKEN_PLUGIN_ID,
            )
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            loaded_candidate = runtime_with_loaded_plugins(
                (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
                digest_character="a",
            )
            candidate = replace(
                loaded_candidate,
                plugin_results=(
                    *loaded_candidate.plugin_results,
                    PluginRuntimeLoadResult(
                        plugin_id=UNRELATED_BROKEN_PLUGIN_ID,
                        state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                        detail="unrelated provider validation failed",
                    ),
                ),
            )

            with patch(
                f"{EXPANSION}.load_plugin_runtime_providers",
                return_value=candidate,
            ):
                result = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertTrue(result.changed)
            self.assertEqual(result.expanded_plugin_ids, (SCHEDULER_PLUGIN_ID,))
            self.assertIs(mounted.loading_result, candidate)

    def test_rejects_unrequested_runtime_addition(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugins((), digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (SCHEDULER_PLUGIN_ID, INDEPENDENT_TOOL_PLUGIN_ID),
                digest_character="a",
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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)

    def test_rejects_replacement_of_retained_unrelated_runtime(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugin(
                INDEPENDENT_TOOL_PLUGIN_ID,
                digest_character="a",
            )
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)

    def test_rejects_contribution_drift_from_retained_unrelated_runtime(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            baseline = runtime_with_loaded_plugin(INDEPENDENT_TOOL_PLUGIN_ID)
            current = replace(
                baseline,
                plugin_results=(
                    replace(
                        baseline.plugin_results[0],
                        provider_ids=("ai.branespace.search.fixture.web",),
                    ),
                ),
            )
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugins(
                (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
                digest_character="a",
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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)

    def test_rejects_retained_agent_tool_contribution_drift(self) -> None:
        drifted_provider_id = "ai.branespace.search.fixture.alternate"
        drift_cases: tuple[tuple[str, dict[str, object]], ...] = (
            ("provider route", {"provider_id": drifted_provider_id}),
            ("provider risk", {"risk_class": RiskClass.CRITICAL}),
            ("handler route", {"handler_provider_id": drifted_provider_id}),
            ("handler context", {"handler": agent_tool_handler_without_context}),
            ("sidecar", {"contract_digest": "sha256:" + "b" * 64}),
            (
                "authority",
                {"connection_type_id": "ai.branespace.search.fixture.connection.other"},
            ),
            ("resolver route", {"resolver_provider_id": drifted_provider_id}),
            ("resolver presence", {"include_resolver": False}),
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            roots = (root / "plugins",)
            for index, (name, overrides) in enumerate(drift_cases):
                with self.subTest(name=name):
                    home = root / f"home-{index}"
                    current = runtime_with_agent_tool_route(
                        (INDEPENDENT_TOOL_PLUGIN_ID,),
                    )
                    mounted = mount_plugin_runtime(
                        home=home,
                        loading_result=current,
                        source_roots=roots,
                    )
                    candidate = runtime_with_agent_tool_route(
                        (INDEPENDENT_TOOL_PLUGIN_ID, SCHEDULER_PLUGIN_ID),
                        **overrides,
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
                            required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                        )

                    self.assertIs(mounted.loading_result, current)

    def test_shutdown_wins_over_candidate_publication(self) -> None:
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            current = runtime_with_loaded_plugins((), digest_character="a")
            mounted = mount_plugin_runtime(
                home=home,
                loading_result=current,
                source_roots=roots,
            )
            candidate = runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID)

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
                    required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                )

            self.assertIs(mounted.loading_result, current)

    def test_rejects_policy_provider_with_mismatched_loaded_model_registration(self) -> None:
        approved = onboarding_provider_policy().by_plugin_id[OPENAI_PLUGIN_ID]
        invalid = replace(
            runtime_with_loaded_plugin(OPENAI_PLUGIN_ID),
            activated_manifest_digests=(
                ActivatedPluginManifestDigest(
                    plugin_id=OPENAI_PLUGIN_ID,
                    manifest_digest=approved.manifest_contract_digest,
                    runtime_artifact_revision=approved.runtime_artifact_revision,
                ),
            ),
        )
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            roots = (Path(directory) / "plugins",)
            empty_mounted = mount_plugin_runtime(
                home=home,
                loading_result=runtime_with_loaded_plugins((), digest_character="a"),
                source_roots=roots,
            )
            with (
                patch(f"{EXPANSION}.load_plugin_runtime_providers", return_value=invalid),
                self.assertRaises(OnboardingRuntimeExpansionError),
            ):
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=empty_mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )
            warm_mounted = mount_plugin_runtime(
                home=home, loading_result=invalid, source_roots=roots
            )
            self.assertEqual(
                current_onboarding_runtime_plugin_ids(
                    home=home, plugin_source_roots=roots, mounted_runtime=warm_mounted
                ),
                (),
            )
            with self.assertRaises(OnboardingRuntimeExpansionError):
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=warm_mounted,
                    required_plugin_ids=(OPENAI_PLUGIN_ID,),
                )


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


def agent_tool_handler(_request: object, _context: object) -> dict[str, object]:
    return {}


def agent_tool_handler_without_context(_request: object) -> dict[str, object]:
    return {}


def agent_tool_options_resolver(_query: object, _context: object) -> dict[str, object]:
    return {}


def runtime_with_agent_tool_route(
    plugin_ids: tuple[str, ...],
    *,
    provider_id: str = INDEPENDENT_TOOL_PROVIDER_ID,
    risk_class: RiskClass = RiskClass.HIGH,
    handler: Callable[..., object] = agent_tool_handler,
    handler_provider_id: str | None = None,
    contract_digest: str = WEB_SEARCH_CONTRACT_DIGEST,
    connection_type_id: str = INDEPENDENT_TOOL_CONNECTION_TYPE_ID,
    resolver_provider_id: str | None = None,
    include_resolver: bool = True,
) -> PluginRuntimeLoadingResult:
    baseline = runtime_with_loaded_plugins(plugin_ids, digest_character="a")
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        risk_class=risk_class,
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=(provider,),
    )
    registry.seal()
    exact_handler = ProviderHandlerReference(
        provider_id=handler_provider_id or provider_id,
        provider_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        handler=handler,
    )
    sidecar = ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        activated_manifest_digest="sha256:" + "a" * 64,
        runtime_artifact_revision="sha256:" + "a" * 64,
        steward_plugin_id=WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=WEB_SEARCH_CONTRACT_ID,
        contract_digest=contract_digest,
    )
    authority = AgentToolProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        provider_class="cloud_api",
        data_egress_class="external_provider",
        connection_type_id=connection_type_id,
    )
    resolvers = (
        (
            AgentToolProviderOptionsResolverReference(
                provider_id=resolver_provider_id or provider_id,
                provider_plugin_id=INDEPENDENT_TOOL_PLUGIN_ID,
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                resolver=agent_tool_options_resolver,
            ),
        )
        if include_resolver
        else ()
    )
    plugin_results = tuple(
        replace(
            result,
            provider_ids=(provider_id,),
            provider_handler_ids=(exact_handler.provider_id,),
            provider_contract_sidecars=(sidecar,),
            _agent_tool_authorities=(authority,),
            _agent_tool_provider_option_resolvers=resolvers,
        )
        if result.plugin_id == INDEPENDENT_TOOL_PLUGIN_ID
        else result
        for result in baseline.plugin_results
    )
    return replace(
        baseline,
        plugin_results=plugin_results,
        active_capabilities=registry,
        provider_handlers=(exact_handler,),
        provider_contract_sidecars=(sidecar,),
        agent_tool_authorities=(authority,),
        agent_tool_provider_option_resolvers=resolvers,
    )


def runtime_with_loaded_and_failed_plugin(
    *,
    loaded_plugin_id: str,
    failed_plugin_id: str,
) -> PluginRuntimeLoadingResult:
    loaded = runtime_with_loaded_plugin(loaded_plugin_id)
    return PluginRuntimeLoadingResult(
        _publication_metadata=_PUBLICATION,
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
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(plugin_id) for plugin_id in plugin_ids),
        providers=(),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(
        _publication_metadata=_PUBLICATION,
        plugin_results=tuple(
            PluginRuntimeLoadResult(
                plugin_id=plugin_id,
                state=PluginRuntimeLoadState.LOADED,
                detail="loaded",
            )
            for plugin_id in plugin_ids
        ),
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
