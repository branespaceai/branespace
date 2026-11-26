"""Prove which parts of a record-owning plugin changed before renewing settings."""

from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    verify_plugin_runtime_artifact_stage,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    ValidatedPluginSettingsDocument,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginManifest,
    validate_provider_runtime_artifacts,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


def settings_release_matches(
    manifest: PluginManifest,
    saved: PluginSettingsSnapshot,
    document: ValidatedPluginSettingsDocument,
    *,
    reviewed_digest: str | None,
    home: Path,
    storage_provider: PluginConfigurationProvider,
) -> bool:
    prior = replace(manifest, version=saved.plugin_version)
    if manifest_contract_digest(prior) == saved.manifest_digest:
        return True
    if (
        manifest.version == saved.plugin_version
        or reviewed_digest != manifest_contract_digest(manifest)
        or canonical_json_bytes(document.settings) != canonical_json_bytes(saved.settings)
    ):
        return False

    # Only a cross-release review needs history. Release validation and revision
    # CAS still run in the writer after this read-only proof.
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        history = session.events.list_events_by_type(
            event_types=(PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,)
        )
    activation = next(
        (
            event.payload
            for event in reversed(history)
            if event.source == PLUGIN_EVENT_SOURCE
            and event.payload.get("plugin_id") == saved.plugin_id
            and event.payload.get("version") == saved.plugin_version
            and event.payload.get("manifest_digest") == saved.manifest_digest
        ),
        None,
    )
    if activation is None:
        return False
    try:
        paths = ()
        revision = activation.get("runtime_artifact_revision")
        if revision is not None:
            stage = verify_plugin_runtime_artifact_stage(
                app_home=home, plugin_id=saved.plugin_id, runtime_artifact_revision=revision
            )
            paths = tuple(item.path for item in stage.artifacts)
        subsets = validate_provider_runtime_artifacts(
            activation["provider_runtime_artifacts"],
            capabilities=manifest.capabilities,
            runtime_artifacts=paths,
        )
        prior = replace(prior, runtime_artifacts=paths, provider_runtime_artifacts=subsets)
        return manifest_contract_digest(prior) == saved.manifest_digest
    except KeyError, ValueError, PluginRuntimeArtifactError:
        return False
