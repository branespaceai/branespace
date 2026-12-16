"""Prove which parts of a record-owning plugin changed before renewing settings."""

from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.services.extensions.registry_acquisition.sources import (
    previous_manifest_path,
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
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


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
        if manifest_contract_digest(prior) == saved.manifest_digest:
            return True

        # A new read-only result view can also change the tool's output contract.
        # Neither the old contract nor its request schema is in the activation event.
        if revision is None or not any(v.tool_result_access for v in manifest.view_types):
            return False
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            path = previous_manifest_path(home, session, activation, manifest.version)
        if path is None:
            return False
        original = load_plugin_manifest(path)
        if manifest_contract_digest(original) != saved.manifest_digest:
            return False
        old_ids = {v.view_type_id for v in original.view_types}
        added = tuple(v for v in prior.view_types if v.view_type_id not in old_ids)
        tools = {v.tool_result_access.capability_name for v in added if v.tool_result_access}
        if not tools or not all(v.tool_result_access for v in added):
            return False
        prior = replace(
            prior, view_types=tuple(v for v in prior.view_types if v.view_type_id in old_ids)
        )
        return _settings_contract(original, tools) == _settings_contract(prior, tools)
    except KeyError, ValueError, OSError, PluginRuntimeArtifactError:
        return False


def _settings_contract(manifest: PluginManifest, tools: set[str]) -> bytes:
    # Preserve settings, authority, existing views, requests, risk and dependencies.
    # Only the single self-owned output contract of each added result view may vary.
    payload = manifest_contract_payload(manifest)
    capabilities = payload["capabilities"]
    for capability in capabilities["provides"]:
        if capability["name"] not in tools:
            continue
        (reference,) = capability["contract_references"]
        if reference["steward_plugin_id"] != manifest.id:
            raise ValueError("A result contract must belong to this plugin.")
        (contract,) = (
            c for c in capabilities["contracts"] if c["capability_name"] == capability["name"]
        )
        if reference["contract_id"] != contract["contract_id"]:
            raise ValueError("The provided result contract changed owner.")
        del reference["contract_id"], reference["contract_digest"]
        del contract["contract_id"], contract["semantic_profile"], contract["response_schema"]
    return canonical_json_bytes(payload)
