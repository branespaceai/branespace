"""Validate the exact providing and steward packages from a mounted tool runtime."""

from __future__ import annotations

from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest


class FunctionToolAdmissionError(RuntimeError):
    """Fixed, content-free evidence of no admission; never evidence of no effect."""


def _exact_manifest(evidence, plugin_id, manifest_digest, artifact_revision):
    matches = [item for item in evidence.activated_manifests if item.plugin_id == plugin_id]
    activations = [
        item for item in evidence.runtime.activated_manifest_digests if item.plugin_id == plugin_id
    ]
    if (
        len(matches) != 1
        or len(activations) != 1
        or not evidence.runtime.active_capabilities.has_plugin(plugin_id)
        or runtime_admission_unavailable_reason(evidence.runtime, caller_plugin_id=plugin_id)
        is not None
    ):
        raise FunctionToolAdmissionError("tool_source_unavailable")
    record, activation = matches[0], activations[0]
    if (
        record.manifest.id != plugin_id
        or record.manifest.version != record.version
        or manifest_contract_digest(record.manifest) != manifest_digest
        or (record.manifest_digest, record.runtime_artifact_revision)
        != (manifest_digest, artifact_revision)
        or (activation.manifest_digest, activation.runtime_artifact_revision)
        != (manifest_digest, artifact_revision)
    ):
        raise FunctionToolAdmissionError("tool_source_stale")
    return record


def _exact_provider(runtime, capability, provider_id, plugin_id):
    matches = [
        item
        for item in runtime.active_capabilities.descriptors_for(capability)
        if (item.provider_id, item.provider_plugin_id) == (provider_id, plugin_id)
    ]
    if len(matches) != 1:
        raise FunctionToolAdmissionError("tool_provider_unavailable")
    return matches[0]


def _require_provided_package(
    activated, *, capability, steward, contract_id, contract_digest, risk
):
    provided = [
        item for item in activated.manifest.capabilities.provides if item.name == capability
    ]
    if (
        len(provided) != 1
        or provided[0].risk_class != risk
        or (steward, contract_id, contract_digest)
        not in {
            (item.steward_plugin_id, item.contract_id, item.contract_digest)
            for item in provided[0].contract_references
        }
    ):
        raise FunctionToolAdmissionError("tool_provider_package_unavailable")


def _require_sidecar(runtime, binding, prefix, capability):
    matches = [
        item
        for item in runtime.provider_contract_sidecars
        if (item.provider_id, item.provider_plugin_id, item.capability_name, item.contract_id)
        == (
            binding[prefix + "_provider_id"],
            binding[prefix + "_provider_plugin_id"],
            capability,
            binding[prefix + "_contract_id"],
        )
    ]
    if len(matches) != 1 or (
        matches[0].activated_manifest_digest,
        matches[0].runtime_artifact_revision,
        matches[0].steward_plugin_id,
        matches[0].contract_digest,
    ) != (
        binding[prefix + "_manifest_digest"],
        binding[prefix + "_runtime_artifact_revision"],
        binding[prefix + "_contract_steward_plugin_id"],
        binding[prefix + "_contract_digest"],
    ):
        raise FunctionToolAdmissionError("tool_provider_sidecar_unavailable")
