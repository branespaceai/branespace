from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    manifest_contract_digest,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)


@dataclass(frozen=True)
class ActivatedPluginManifest:
    plugin_id: str
    name: str
    version: str
    manifest_path: str
    manifest_digest: str
    manifest: PluginManifest
    runtime_artifact_revision: str | None = None


def currently_activated_plugin_manifests(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    activation_candidates: Iterable[ActivationManifestCandidate],
    activation_statuses: Mapping[str, PluginActivationStatus],
) -> tuple[ActivatedPluginManifest, ...]:
    candidates_by_plugin_id = {
        candidate.plugin_id: candidate
        for candidate in activation_candidates
        if candidate.manifest is not None and candidate.manifest_path is not None
    }

    activated: list[ActivatedPluginManifest] = []
    for lifecycle_record in lifecycle_records:
        candidate = candidates_by_plugin_id.get(lifecycle_record.plugin_id)
        if candidate is None or candidate.manifest is None or candidate.manifest_path is None:
            continue
        if candidate.manifest.id != lifecycle_record.plugin_id:
            continue
        if candidate.manifest.version != lifecycle_record.version:
            continue
        if candidate.manifest_path != lifecycle_record.manifest_path:
            continue
        if not plugin_is_currently_activated(
            lifecycle_record=lifecycle_record,
            manifest_path=candidate.manifest_path,
            manifest=candidate.manifest,
            statuses=activation_statuses,
        ):
            continue
        activated.append(
            ActivatedPluginManifest(
                plugin_id=lifecycle_record.plugin_id,
                name=lifecycle_record.name,
                version=lifecycle_record.version,
                manifest_path=candidate.manifest_path,
                manifest_digest=manifest_contract_digest(candidate.manifest),
                manifest=candidate.manifest,
                runtime_artifact_revision=activation_statuses[
                    lifecycle_record.plugin_id
                ].runtime_artifact_revision,
            )
        )

    return tuple(sorted(activated, key=lambda record: record.plugin_id))
