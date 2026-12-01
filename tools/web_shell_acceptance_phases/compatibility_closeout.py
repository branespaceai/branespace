"""Frozen compatibility and first-public recovery-selection closeout."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
    sha256_bytes,
)
from tools.web_shell.acceptance.phase_contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.first_stable_review import SCOPE_DIGEST, deferred_review
from tools.web_shell.accessibility.web_shell_accessibility_coordinates import (
    accessibility_review_coordinates,
)
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    validate_signed_accessibility_owner_review_bytes,
)
from tools.web_shell.distribution.web_shell_rollback_selection import (
    WebShellRollbackSelectionError,
    recovery_runbook_sha256,
    validate_web_shell_rollback_selection_bytes,
)

_INSTALLED_RELEASE_PROBE = "".join(
    (
        "from pathlib import Path;",
        "from branespace.app.runtime.web_shell.release_custody import ",
        "verify_web_shell_release;",
        "import sys;",
        "verify_web_shell_release(",
        "compatibility_record_path=Path(sys.argv[1]),",
        "expected_compatibility_record_sha256=sys.argv[2],",
        "compatibility_lock_path=Path(sys.argv[3]),",
        "shell_archive_path=Path(sys.argv[4]),",
        "core_wheel_path=Path(sys.argv[5]),",
        "integration_contract_path=Path(sys.argv[6]))",
    )
)
_PROBE_TIMEOUT_SECONDS = 120.0


def run(context: AcceptanceContext) -> Mapping[str, object]:
    """Revalidate the exact tuple and its honest first-release recovery record."""

    if context.installed_python is None:
        raise WebShellAcceptanceError("fresh installed Core custody is unavailable")
    captures = context.captures
    _require_installed_release(context)
    record = _compatibility_record(captures["compatibility_record"].contents)
    manifest_digest = _manifest_digest(record)
    _require_browser_coordinate(record, context)
    review_coordinates = accessibility_review_coordinates(context)
    if review_coordinates["artifact_manifest_sha256"] != manifest_digest:
        raise WebShellAcceptanceError("Web Shell artifact coordinate changed")
    if deferred_review(context.lock, captures):
        review_digests = {"independent_review_scope_sha256": SCOPE_DIGEST}
        review_observations = review_digests
    else:
        accessibility = validate_signed_accessibility_owner_review_bytes(
            captures["accessibility_review"].contents,
            captures["accessibility_review_signature"].contents,
            expected_coordinates=review_coordinates,
        )
        if accessibility.signature_sha256 != captures["accessibility_review_signature"].sha256:
            raise WebShellAcceptanceError("Web Shell accessibility signature changed")
        review_digests = {
            "accessibility_review_sha256": captures["accessibility_review"].sha256,
            "accessibility_review_signature_sha256": accessibility.signature_sha256,
        }
        review_observations = {
            **review_digests,
            "accessibility_reviewer_key_fingerprint": accessibility.reviewer_key_fingerprint,
        }
    try:
        validate_web_shell_rollback_selection_bytes(
            captures["rollback_record"].contents,
            compatibility_record_bytes=captures["compatibility_record"].contents,
            compatibility_lock_bytes=captures["compatibility_lock"].contents,
            shell_archive_bytes=captures["shell_archive"].contents,
            integration_contract_bytes=captures["integration_contract"].contents,
        )
    except WebShellRollbackSelectionError as exc:
        raise WebShellAcceptanceError("Web Shell rollback selection failed closed") from exc

    runtime = _coordinate(record, "runtime")
    tuple_digest = _digest(
        canonical_json_bytes(
            {
                **review_digests,
                "compatibility_record_sha256": captures["compatibility_record"].sha256,
                "core_compatibility_lock_sha256": captures["compatibility_lock"].sha256,
                "core_wheel_sha256": captures["core_wheel"].sha256,
                "integration_contract_sha256": captures["integration_contract"].sha256,
                "rollback_record_sha256": captures["rollback_record"].sha256,
                "shell_archive_sha256": captures["shell_archive"].sha256,
                "source_pins": dict(context.source_pins),
            }
        )
    )
    return phase_evidence(
        "compatibility_closeout",
        {
            **review_observations,
            "binary_rollback_available": False,
            "compatibility_record_sha256": captures["compatibility_record"].sha256,
            "complete_tuple_sha256": tuple_digest,
            "integration_contract_sha256": captures["integration_contract"].sha256,
            "recovery_runbook_sha256": recovery_runbook_sha256(),
            "rollback_record_sha256": captures["rollback_record"].sha256,
            "same_release_restore_required": True,
            "server_runtime_sha256": _digest(canonical_json_bytes(runtime)),
            "source_pin_set_sha256": _digest(canonical_json_bytes(dict(context.source_pins))),
            "tuple_revalidated_with_installed_core": True,
        },
    )


def _require_installed_release(context: AcceptanceContext) -> None:
    python = context.installed_python
    assert python is not None
    with tempfile.TemporaryDirectory(prefix="branespace-shell-closeout-") as raw:
        root = os.path.realpath(raw)
        environment = {
            "HOME": root,
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMPDIR": root,
        }
        try:
            completed = subprocess.run(
                (
                    str(python),
                    "-I",
                    "-B",
                    "-c",
                    _INSTALLED_RELEASE_PROBE,
                    str(context.spec.shell_compatibility),
                    context.spec.expected_shell_compatibility_sha256,
                    str(context.spec.compatibility_lock),
                    str(context.spec.shell_archive),
                    str(context.spec.core_wheel),
                    str(context.spec.integration_contract),
                ),
                check=False,
                close_fds=True,
                cwd="/",
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_PROBE_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WebShellAcceptanceError("installed Web Shell tuple revalidation failed") from exc
    if completed.returncode != 0:
        raise WebShellAcceptanceError("installed Web Shell tuple revalidation failed")


def _compatibility_record(raw: bytes) -> dict[str, object]:
    try:
        value = parse_json_object(raw, label="Web Shell compatibility record")
        if raw != canonical_json_bytes(value):
            raise CompatibilityLockError("compatibility record is not canonical")
        return value
    except CompatibilityLockError as exc:
        raise WebShellAcceptanceError("Web Shell compatibility record is invalid") from exc


def _coordinate(record: Mapping[str, object], name: str) -> dict[str, object]:
    envelope = record.get("envelope")
    value = envelope.get(name) if type(envelope) is dict else None
    if type(value) is not dict:
        raise WebShellAcceptanceError("Web Shell compatibility coordinate is invalid")
    return value


def _manifest_digest(record: Mapping[str, object]) -> str:
    shell = record.get("shell")
    artifact = shell.get("artifact") if type(shell) is dict else None
    value = artifact.get("manifest_sha256") if type(artifact) is dict else None
    if not _valid_digest(value):
        raise WebShellAcceptanceError("Web Shell manifest coordinate is invalid")
    return value


def _require_browser_coordinate(
    record: Mapping[str, object],
    context: AcceptanceContext,
) -> None:
    expected = {
        "name": "safari",
        "version": context.safari.safari_version,
        "build": context.safari.safari_build,
        "bundle_identifier": context.safari.safari_bundle_identifier,
        "safari_executable_sha256": context.safari.safari_executable_sha256,
        "safaridriver_version": context.safari.safaridriver_version,
        "safaridriver_binary_sha256": context.safari.safaridriver_binary_sha256,
        "safaridriver_version_output_sha256": (context.safari.safaridriver_version_output_sha256),
        "safari_info_plist_sha256": context.safari.safari_info_plist_sha256,
    }
    if _coordinate(record, "browser") != expected:
        raise WebShellAcceptanceError("Web Shell browser coordinate changed")


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _digest(contents: bytes) -> str:
    return f"sha256:{sha256_bytes(contents)}"


__all__ = ("run",)
