from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.onboarding import (
    OnboardingQueryError,
    inspect_onboarding,
)
from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingPluginProjection,
    OnboardingProjection,
    OnboardingProviderProjection,
    OnboardingReaderUnavailable,
)


class AppOnboardingReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loaded_plugin_ids: Iterable[str],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loaded_plugin_ids = tuple(runtime_loaded_plugin_ids)

    def inspect(self) -> OnboardingProjection:
        try:
            result = inspect_onboarding(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loaded_plugin_ids=self._runtime_loaded_plugin_ids,
            )
        except OnboardingQueryError:
            raise OnboardingReaderUnavailable from None
        return OnboardingProjection(
            schema_version=result.schema_version,
            contribution_id=result.contribution_id,
            state=result.state,
            has_default_preset=result.has_default_preset,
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
