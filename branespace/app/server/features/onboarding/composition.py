from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.agents.tools.native.provider_options import (
    list_available_agent_tool_provider_options,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleAdmissionUnavailable,
    PluginLifecycleAgentActivity,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime, PluginRuntimeLoadState
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    OnboardingCommandOutcomeUnknown,
    OnboardingQueryError,
    apply_onboarding,
    inspect_onboarding,
    prepare_onboarding_provider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.plugins.agent_activity import (
    has_pending_agent_activity,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from branespace.surfaces.http.features.onboarding.contracts import (
    NativeToolCandidateProjection,
    NativeToolCheckProjection,
    NativeToolOptionProjection,
    OnboardingApplyProjection,
    OnboardingCommandRejected,
    OnboardingDefaultSelectionProjection,
    OnboardingPluginProjection,
    OnboardingProjection,
    OnboardingProviderPreparationProjection,
    OnboardingProviderProjection,
    OnboardingReaderUnavailable,
    OnboardingReadinessBlockerProjection,
)
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingCommandOutcomeUnknown as HttpOnboardingCommandOutcomeUnknown,
)


class AppOnboardingReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loaded_plugin_ids: Iterable[str] = (),
        mounted_runtime: MountedPluginRuntime | None = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)
        self._mounted_runtime = mounted_runtime

    def query_native_tool_options(self) -> tuple[NativeToolCandidateProjection, ...]:
        from branespace.app.services.agents.tools.native.discovery import (
            discover_native_tool_options,
        )

        if self._mounted_runtime is None:
            raise OnboardingReaderUnavailable
        return tuple(
            NativeToolCandidateProjection(**asdict(item))
            for item in discover_native_tool_options(
                app_home=self._app_home,
                source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
            )
        )

    def check_native_tool_compatibility(self, **request) -> NativeToolCheckProjection:
        from branespace.app.services.agents.tools.native.compatibility_checks import (
            check_native_tool_compatibility,
        )

        if self._mounted_runtime is None:
            raise OnboardingReaderUnavailable
        state = check_native_tool_compatibility(
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            **request,
        )
        return NativeToolCheckProjection(operation_id=request["operation_id"], state=state)

    def list_native_tool_options(self) -> tuple[NativeToolOptionProjection, ...]:
        """Project current provider-owned targets; listing grants no tool authority."""
        mounted = self._mounted_runtime
        if mounted is None:
            raise OnboardingReaderUnavailable
        runtime = mounted.loading_result_for_host(
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
        )
        if runtime is None:
            raise OnboardingReaderUnavailable
        options: list[NativeToolOptionProjection] = []
        for capability, contract_id, contract_digest in (
            ("image.generate", IMAGE_GENERATE_CONTRACT_ID, IMAGE_GENERATE_CONTRACT_DIGEST),
            ("web.search", WEB_SEARCH_CONTRACT_ID, WEB_SEARCH_CONTRACT_DIGEST),
        ):
            providers = runtime.active_capabilities.descriptors_for(capability)
            if len(providers) > 256:
                raise OnboardingReaderUnavailable
            for provider in providers:
                for resolved in list_available_agent_tool_provider_options(
                    home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    mounted_runtime=mounted,
                    capability_name=capability,
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                ):
                    if (resolved.contract.contract_id, resolved.contract.contract_digest) != (
                        contract_id,
                        contract_digest,
                    ):
                        continue
                    options.append(
                        NativeToolOptionProjection(
                            capability_name=capability,
                            provider_id=resolved.provider.provider_id,
                            provider_plugin_id=resolved.provider.provider_plugin_id,
                            model_id=resolved.option.model_id,
                        )
                    )
                    if len(options) > 256:
                        raise OnboardingReaderUnavailable
        if (
            mounted.loading_result_for_host(
                app_home=self._app_home,
                source_roots=self._plugin_source_roots,
            )
            is not runtime
        ):
            raise OnboardingReaderUnavailable
        return tuple(
            sorted(
                options,
                key=lambda option: (
                    option.capability_name,
                    option.provider_plugin_id,
                    option.provider_id,
                    option.model_id,
                ),
            )
        )

    def inspect(self) -> OnboardingProjection:
        try:
            result = inspect_onboarding(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loaded_plugin_ids=self._runtime_loaded_plugin_ids,
                mounted_runtime=self._mounted_runtime,
            )
        except OnboardingQueryError:
            raise OnboardingReaderUnavailable from None
        return OnboardingProjection(
            schema_version=result.schema_version,
            contribution_id=result.contribution_id,
            state=result.state,
            has_default_preset=result.has_default_preset,
            has_default_embedding_preset=result.has_default_embedding_preset,
            default_inference=(
                None
                if result.default_inference is None
                else OnboardingDefaultSelectionProjection(**asdict(result.default_inference))
            ),
            default_embedding=(
                None
                if result.default_embedding is None
                else OnboardingDefaultSelectionProjection(**asdict(result.default_embedding))
            ),
            readiness_state=result.readiness_state,
            readiness_blockers=tuple(
                OnboardingReadinessBlockerProjection(**asdict(item))
                for item in result.readiness_blockers
            ),
            restart_required=result.restart_required,
            agent_plugin_id=result.agent_plugin_id,
            agent_provider_id=result.agent_provider_id,
            ollama_cli_available=result.ollama_cli_available,
            ollama_download_url=result.ollama_download_url,
            foundations=tuple(
                OnboardingPluginProjection(**asdict(item)) for item in result.foundations
            ),
            providers=tuple(
                OnboardingProviderProjection(**asdict(item)) for item in result.providers
            ),
        )


class AppOnboardingCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loaded_plugin_ids: Iterable[str] = (),
        mounted_runtime: MountedPluginRuntime | None = None,
        lifecycle_admission: PluginLifecycleAdmission | None = None,
    ) -> None:
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission(
            has_pending_activity=lambda: has_pending_agent_activity(database_path(app_home)),
        )
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)
        self._mounted_runtime = mounted_runtime

    def prepare_provider(
        self,
        *,
        provider_key: str,
        settings: dict[str, object],
        secret_values: dict[str, str],
    ) -> OnboardingProviderPreparationProjection:
        try:
            result = self._lifecycle_admission.change_plugin(
                prepare_onboarding_provider,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                provider_key=provider_key,
                settings=settings,
                secret_values=secret_values,
                runtime_loaded_plugin_ids=self._current_runtime_loaded_plugin_ids(),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                mounted_runtime=self._mounted_runtime,
            )
        except PluginLifecycleAgentActivity:
            raise OnboardingCommandRejected(failure_code="plugin_agent_activity") from None
        except PluginLifecycleAdmissionUnavailable:
            raise OnboardingCommandRejected(failure_code="plugin_activity_unavailable") from None
        except OnboardingCommandError as exc:
            raise OnboardingCommandRejected(
                failure_code=exc.failure_code,
                completed_steps=exc.completed_steps,
                repair_plugin_ids=exc.repair_plugin_ids,
            ) from None
        return OnboardingProviderPreparationProjection(
            schema_version=result.schema_version,
            state=result.state,
            provider_key=result.provider_key,
            completed_steps=result.completed_steps,
            restart_required=result.restart_required,
        )

    def apply(
        self,
        *,
        inference_provider_key: str,
        inference_model_id: str,
        inference_settings: dict[str, object],
        inference_secret_values: dict[str, str],
        embedding_provider_key: str,
        embedding_model_id: str,
        embedding_settings: dict[str, object],
        embedding_secret_values: dict[str, str],
    ) -> OnboardingApplyProjection:
        try:
            result = self._lifecycle_admission.change_plugin(
                apply_onboarding,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                inference_provider_key=inference_provider_key,
                inference_model_id=inference_model_id,
                inference_settings=inference_settings,
                inference_secret_values=inference_secret_values,
                embedding_provider_key=embedding_provider_key,
                embedding_model_id=embedding_model_id,
                embedding_settings=embedding_settings,
                embedding_secret_values=embedding_secret_values,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                mounted_runtime=self._mounted_runtime,
            )
        except PluginLifecycleAgentActivity:
            raise OnboardingCommandRejected(failure_code="plugin_agent_activity") from None
        except PluginLifecycleAdmissionUnavailable:
            raise OnboardingCommandRejected(failure_code="plugin_activity_unavailable") from None
        except OnboardingCommandOutcomeUnknown as exc:
            raise HttpOnboardingCommandOutcomeUnknown(
                failure_code=exc.failure_code,
                completed_steps=exc.completed_steps,
                repair_plugin_ids=exc.repair_plugin_ids,
            ) from None
        except OnboardingCommandError as exc:
            raise OnboardingCommandRejected(
                failure_code=exc.failure_code,
                completed_steps=exc.completed_steps,
                repair_plugin_ids=exc.repair_plugin_ids,
            ) from None
        return OnboardingApplyProjection(
            schema_version=result.schema_version,
            state=result.state,
            completed_steps=result.completed_steps,
            inference_preset_id=result.inference_preset_id,
            embedding_preset_id=result.embedding_preset_id,
            restart_required=result.restart_required,
        )

    def _current_runtime_loaded_plugin_ids(self) -> tuple[str, ...]:
        if self._mounted_runtime is None:
            return self._runtime_loaded_plugin_ids
        return tuple(
            result.plugin_id
            for result in self._mounted_runtime.loading_result.plugin_results
            if result.state is PluginRuntimeLoadState.LOADED
        )
