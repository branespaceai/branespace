from __future__ import annotations

import re
from dataclasses import dataclass, field

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
)
from branespace.kernel.domain.extensions.plugin_views import (
    MAX_PLUGIN_VIEW_APPLICATION_SCRIPT_BYTES,
    MAX_PLUGIN_VIEW_RESOURCE_BYTES,
    MAX_PLUGIN_VIEW_SCRIPT_BYTES,
    MAX_PLUGIN_VIEW_STYLE_BYTES,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest

_JAVASCRIPT_EXTERNAL_SOURCE_PATTERN = re.compile(
    r"(?m)^\s*(?:import(?:\s|[\"'{*])|export(?:\s|[{*]))"
    r"|\b(?:import|importScripts|require)\s*\("
    r"|[#@]\s*(?:sourceMappingURL|sourceURL)\s*="
)
_CSS_IMPORT_PATTERN = re.compile(r"(?i)@import(?:\s|url\s*\()")
_CSS_URL_PATTERN = re.compile(r"(?is)url\s*\(\s*(['\"]?)(.*?)\1\s*\)")


class PluginViewAssetValidationError(ValueError):
    """Raised when selected staged view assets do not match ADR-153."""


@dataclass(frozen=True, slots=True)
class VerifiedPluginViewAsset:
    role: str
    path: str
    size_bytes: int
    content_digest: str
    content: bytes = field(repr=False)
    resource_id: str | None = None


def validate_plugin_view_artifact_snapshot(
    *,
    manifest: PluginManifest,
    snapshot: PluginRuntimeArtifactSnapshot,
) -> dict[tuple[str, str, str | None], VerifiedPluginViewAsset]:
    if snapshot.plugin_id != manifest.id:
        raise PluginViewAssetValidationError(
            "Plugin view artifact snapshot has the wrong plugin identity."
        )
    expected_paths = tuple(manifest.runtime_artifacts)
    actual_paths = tuple(artifact.path for artifact in snapshot.artifacts)
    content_by_path = dict(snapshot.contents)
    if actual_paths != expected_paths or set(content_by_path) != set(expected_paths):
        raise PluginViewAssetValidationError(
            "Plugin view artifact snapshot does not match the manifest artifact set."
        )
    artifact_by_path = {artifact.path: artifact for artifact in snapshot.artifacts}
    verified: dict[tuple[str, str, str | None], VerifiedPluginViewAsset] = {}
    for declaration in manifest.view_types:
        script_artifact = artifact_by_path.get(declaration.script_path)
        script_content = content_by_path.get(declaration.script_path)
        if script_artifact is None or script_content is None:
            raise PluginViewAssetValidationError(
                "Plugin view script asset is missing from the verified stage."
            )
        verified[(declaration.view_type_id, "script", None)] = _validate_asset(
            role="script",
            path=declaration.script_path,
            maximum_bytes=(
                MAX_PLUGIN_VIEW_APPLICATION_SCRIPT_BYTES
                if declaration.bridge_version in (5, 6)
                else MAX_PLUGIN_VIEW_SCRIPT_BYTES
            ),
            artifact=script_artifact,
            content=script_content,
        )
        if declaration.style_path is not None:
            style_artifact = artifact_by_path.get(declaration.style_path)
            style_content = content_by_path.get(declaration.style_path)
            if style_artifact is None or style_content is None:
                raise PluginViewAssetValidationError(
                    "Plugin view stylesheet asset is missing from the verified stage."
                )
            verified[(declaration.view_type_id, "style", None)] = _validate_asset(
                role="style",
                path=declaration.style_path,
                maximum_bytes=MAX_PLUGIN_VIEW_STYLE_BYTES,
                artifact=style_artifact,
                content=style_content,
            )
        for resource in declaration.resources:
            artifact = artifact_by_path.get(resource.path)
            content = content_by_path.get(resource.path)
            if artifact is None or content is None:
                raise PluginViewAssetValidationError(
                    "Plugin view resource is missing from the verified stage."
                )
            verified[(declaration.view_type_id, resource.kind, resource.resource_id)] = (
                _validate_asset(
                    role=resource.kind,
                    resource_id=resource.resource_id,
                    path=resource.path,
                    maximum_bytes=MAX_PLUGIN_VIEW_RESOURCE_BYTES,
                    artifact=artifact,
                    content=content,
                )
            )
    return verified


def _validate_asset(
    *,
    role: str,
    path: str,
    maximum_bytes: int,
    artifact: object,
    content: bytes,
    resource_id: str | None = None,
) -> VerifiedPluginViewAsset:
    size_bytes = getattr(artifact, "size_bytes", None)
    content_digest = getattr(artifact, "content_digest", None)
    if (
        type(size_bytes) is not int
        or size_bytes != len(content)
        or size_bytes < (0 if role == "data" else 1)
        or size_bytes > maximum_bytes
    ):
        raise PluginViewAssetValidationError(
            f"Plugin view {role} asset exceeds its exact byte bound."
        )
    if type(content_digest) is not str:
        raise PluginViewAssetValidationError(
            f"Plugin view {role} asset has no verified content digest."
        )
    if role not in ("script", "style", "worker", "data"):
        raise PluginViewAssetValidationError("Plugin view asset role is invalid.")
    if role != "data":
        try:
            text = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise PluginViewAssetValidationError(
                f"Plugin view {role} asset must be UTF-8."
            ) from exc
        if "\x00" in text:
            raise PluginViewAssetValidationError(f"Plugin view {role} asset must not contain NUL.")
        if role in ("script", "worker"):
            _validate_classic_script(text)
        else:
            _validate_self_contained_style(text)
    return VerifiedPluginViewAsset(
        role=role,
        path=path,
        size_bytes=size_bytes,
        content_digest=content_digest,
        content=content,
        resource_id=resource_id,
    )


def _validate_classic_script(text: str) -> None:
    if _JAVASCRIPT_EXTERNAL_SOURCE_PATTERN.search(text) is not None:
        raise PluginViewAssetValidationError(
            "Plugin view script must be one self-contained classic-JavaScript bundle."
        )


def _validate_self_contained_style(text: str) -> None:
    if _CSS_IMPORT_PATTERN.search(text) is not None:
        raise PluginViewAssetValidationError(
            "Plugin view stylesheet must not import another resource."
        )
    for match in _CSS_URL_PATTERN.finditer(text):
        reference = match.group(2).strip()
        if not reference.startswith(("data:", "#")):
            raise PluginViewAssetValidationError(
                "Plugin view stylesheet must not refer to another resource."
            )
