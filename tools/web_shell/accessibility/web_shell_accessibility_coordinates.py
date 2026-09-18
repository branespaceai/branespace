"""Derive the exact release tuple bound by the accessibility review."""

from __future__ import annotations

from pathlib import Path

from tools.compatibility.compatibility_primitives import CompatibilityLockError
from tools.release_support.identity import (
    QUALIFIED_MACHINE,
    QUALIFIED_MACOS_BUILD,
    QUALIFIED_MACOS_VERSION,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.web_shell_accessibility_probe_sources import (
    accessibility_probe_source_sha256,
)
from tools.web_shell.artifact.web_shell_artifact import (
    WebShellArtifactError,
    validate_manifest_bytes,
)
from tools.web_shell_acceptance_phases.contracts import AcceptanceContext

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def accessibility_review_coordinates(
    context: AcceptanceContext,
) -> dict[str, str]:
    """Re-derive all exact artifact, compatibility, host, and Safari coordinates."""

    captures = context.captures
    workspace = context.artifact_workspace
    if workspace is None:
        raise WebShellAcceptanceError("Web Shell artifact workspace is unavailable")
    try:
        identity = workspace.validate_selected_artifact(captures["shell_archive"].contents)
        manifest = validate_manifest_bytes(identity.manifest_bytes)
        probe_source_sha256 = accessibility_probe_source_sha256(_REPOSITORY_ROOT)
    except (CompatibilityLockError, WebShellArtifactError) as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility artifact coordinates are invalid"
        ) from exc
    build = manifest.get("build")
    receipt = build.get("qualified_build_receipt") if type(build) is dict else None
    receipt_digest = receipt.get("sha256") if type(receipt) is dict else None
    if type(receipt_digest) is not str:
        raise WebShellAcceptanceError(
            "Web Shell accessibility artifact lacks its qualified build receipt"
        )
    safari = context.safari
    return {
        "accessibility_probe_source_sha256": probe_source_sha256,
        "shell_archive_sha256": captures["shell_archive"].sha256,
        "artifact_manifest_sha256": identity.manifest_sha256,
        "qualified_build_receipt_sha256": receipt_digest,
        "compatibility_record_sha256": captures["compatibility_record"].sha256,
        "core_compatibility_lock_sha256": captures["compatibility_lock"].sha256,
        "core_wheel_sha256": captures["core_wheel"].sha256,
        "integration_contract_sha256": captures["integration_contract"].sha256,
        "operating_system": "macos",
        "operating_system_version": QUALIFIED_MACOS_VERSION,
        "operating_system_build": QUALIFIED_MACOS_BUILD,
        "architecture": QUALIFIED_MACHINE,
        "safari_version": safari.safari_version,
        "safari_build": safari.safari_build,
        "safari_bundle_identifier": safari.safari_bundle_identifier,
        "safari_executable_sha256": safari.safari_executable_sha256,
        "safaridriver_version": safari.safaridriver_version,
        "safaridriver_binary_sha256": safari.safaridriver_binary_sha256,
        "safaridriver_version_output_sha256": (safari.safaridriver_version_output_sha256),
        "safari_info_plist_sha256": safari.safari_info_plist_sha256,
    }


__all__ = ("accessibility_review_coordinates",)
