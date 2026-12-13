from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from branespace.app.runtime.storage.selection import close_selected_storage
from branespace.app.services.agents.chat_onboarding.commands import apply_chat_only
from branespace.app.services.agents.chat_onboarding.profile import chat_only_account
from branespace.app.services.agents.tools.native.provider_options import (
    list_available_agent_tool_provider_options,
)
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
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
from branespace.app.services.onboarding.storage import (
    OnboardingStorage,
    select_onboarding_storage,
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
    NativeToolCandidatePageProjection,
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
        storage_provider=None,
        storage_context: OnboardingStorage | None = None,
    ) -> None:
        if storage_provider is not None and storage_context is not None:
            raise ValueError("onboarding storage sources are mutually exclusive")
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._owns_storage_context = storage_context is None
        self._storage = (
            select_onboarding_storage(app_home, storage_provider)
            if storage_context is None
            else storage_context
        )
        self._storage_provider = self._storage.provider
        self._app_home = app_home
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)
        self._mounted_runtime = mounted_runtime
        from branespace.app.services.models.runtime_setup.service import RuntimeSetupService

        try:
            self._runtime_setup = RuntimeSetupService(
                home=app_home,
                source_roots=self._plugin_source_roots,
                storage_provider=self._storage_provider,
                mounted_runtime=mounted_runtime,
            )
        except BaseException as error:
            close_selected_storage(self, error=error)
            raise

    def close(self):
        if self._owns_storage_context:
            self._storage.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    def runtime_setup_status(self):
        return self._runtime_setup.status()

    def inspect_windows_shell(self):
        from .windows_shell import inspect_windows_shell

        return inspect_windows_shell(
            home=self._app_home,
            storage=self._storage,
            mounted_runtime=self._mounted_runtime,
        )

    def profile_shell_review(self, *, preset_id, preset_revision):
        from .windows_shell import profile_shell_review

        return profile_shell_review(
            home=self._app_home,
            storage=self._storage,
            mounted_runtime=self._mounted_runtime,
            profile={"preset_id": preset_id, "preset_revision": preset_revision},
        )

    def runtime_setup_plan(self, **request):
        return self._runtime_setup.plan(**request)

    def runtime_setup_approve(self, **request):
        return self._runtime_setup.approve(**request)

    def runtime_setup_cancel(self, **request):
        return self._runtime_setup.cancel(**request)

    def query_native_tool_options(
        self, *, cursor=None, include_evidence=False, selections=()
    ) -> NativeToolCandidatePageProjection:
        from branespace.app.services.agents.tools.native.discovery import (
            discover_native_tool_options,
        )

        self._require_native_tool_storage()
        if self._mounted_runtime is None:
            raise OnboardingReaderUnavailable
        page = discover_native_tool_options(
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            cursor=cursor,
            include_evidence=include_evidence and not selections,
            selections=selections,
        )
        return NativeToolCandidatePageProjection(
            options=tuple(NativeToolCandidateProjection(**asdict(item)) for item in page.options),
            catalog_digest=page.catalog_digest,
            next_cursor=page.next_cursor,
        )

    def review_function_model(self, *, provider_id, provider_plugin_id, model_id, contract_id):
        from branespace.app.services.agents.tools.native.model_checks import review_function_model

        self._require_native_tool_storage()
        if self._mounted_runtime is None:
            raise OnboardingReaderUnavailable
        return review_function_model(
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            model_id=model_id,
            contract_id=contract_id,
        )

    def check_native_tool_compatibility(self, **request) -> NativeToolCheckProjection:
        from branespace.app.services.agents.tools.native.compatibility_checks import (
            check_native_tool_compatibility,
        )

        self._require_native_tool_storage()
        if self._mounted_runtime is None:
            raise OnboardingReaderUnavailable
        state = check_native_tool_compatibility(
            storage_provider=self._storage_provider,
            app_home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            **request,
        )
        return NativeToolCheckProjection(operation_id=request["operation_id"], state=state)

    def list_native_tool_options(self) -> tuple[NativeToolOptionProjection, ...]:
        """Project current provider-owned targets; listing grants no tool authority."""
        self._require_native_tool_storage()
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

    def _require_native_tool_storage(self):
        try:
            self._storage.require_full_apply()
        except OnboardingCommandError:
            raise OnboardingReaderUnavailable from None

    def inspect(self) -> OnboardingProjection:
        try:
            result = inspect_onboarding(
                storage_provider=self._storage_provider,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loaded_plugin_ids=self._runtime_loaded_plugin_ids,
                mounted_runtime=self._mounted_runtime,
                chat_only_eligible=chat_only_account(
                    storage=self._storage,
                    home=self._app_home,
                    roots=self._plugin_source_roots,
                    mounted_runtime=self._mounted_runtime,
                ),
            )
        except OnboardingQueryError:
            raise OnboardingReaderUnavailable from None
        return OnboardingProjection(
            schema_version=result.schema_version,
            contribution_id=result.contribution_id,
            state=result.state,
            chat_only_state=result.chat_only_state,
            windows_setup_choice=result.windows_setup_choice,
            suggested_inference_provider_key=result.suggested_inference_provider_key,
            suggested_embedding_provider_key=result.suggested_embedding_provider_key,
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
        storage_context: OnboardingStorage,
    ) -> None:
        if storage_context is None:
            raise TypeError("Onboarding commands require a storage context.")
        self._storage = storage_context
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                app_home,
                storage_provider=self._storage.provider,
            ),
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
        result = self._change(
            prepare_onboarding_provider,
            provider_key=provider_key,
            settings=settings,
            secret_values=secret_values,
            runtime_loaded_plugin_ids=self._current_runtime_loaded_plugin_ids(),
        )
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
        result = self._change(
            apply_onboarding,
            inference_provider_key=inference_provider_key,
            inference_model_id=inference_model_id,
            inference_settings=inference_settings,
            inference_secret_values=inference_secret_values,
            embedding_provider_key=embedding_provider_key,
            embedding_model_id=embedding_model_id,
            embedding_settings=embedding_settings,
            embedding_secret_values=embedding_secret_values,
        )
        return OnboardingApplyProjection(
            schema_version=result.schema_version,
            state=result.state,
            completed_steps=result.completed_steps,
            inference_preset_id=result.inference_preset_id,
            embedding_preset_id=result.embedding_preset_id,
            restart_required=result.restart_required,
        )

    def apply_chat_only(self, *, provider_key: str, model_id: str) -> str:
        return self._change(apply_chat_only, provider_key=provider_key, model_id=model_id)

    def save_windows_shell(
        self, *, choice: str, review_token: str, expected_revision: int, profile=None
    ):
        from .windows_shell import save_windows_shell

        return save_windows_shell(
            home=self._app_home,
            storage=self._storage,
            mounted_runtime=self._mounted_runtime,
            choice=choice,
            review_token=review_token,
            expected_revision=expected_revision,
            profile=profile,
        )

    def _change(self, operation, **request):
        try:
            return self._lifecycle_admission.change_plugin(
                operation,
                storage_context=self._storage,
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                **request,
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

    def _current_runtime_loaded_plugin_ids(self) -> tuple[str, ...]:
        if self._mounted_runtime is None:
            return self._runtime_loaded_plugin_ids
        return tuple(
            result.plugin_id
            for result in self._mounted_runtime.loading_result.plugin_results
            if result.state is PluginRuntimeLoadState.LOADED
        )
