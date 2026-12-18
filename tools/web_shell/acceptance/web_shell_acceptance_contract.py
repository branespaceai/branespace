"""Closed, path-free result contract for Web Shell production acceptance."""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import TypeGuard

from tools.compatibility.compatibility_primitives import (
    SHA256_PATTERN,
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
    read_regular_file,
    sha256_bytes,
    validate_schema_value,
)
from tools.compatibility.schema_documents import load_release_schema
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_file_no_replace
from tools.release_foundation.source_coordinates import SourcePin
from tools.web_shell.accessibility.first_stable_review import DEFERRED_OBSERVATIONS, SCOPE_DIGEST

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RESULT_SCHEMA_PATH = (
    REPOSITORY_ROOT / "docs/release/schemas/0.1.0/web-shell-acceptance-result-v1.schema.json"
)
RESULT_SCHEMA_ID = "branespace.web_shell_acceptance_result.v1"
DETAILS_SCHEMA_ID = "branespace.release_web_shell_gate_details.v1"
RESULT_PUBLICATION_PROFILE = "branespace.atomic_no_replace.v1"
MAX_RESULT_BYTES = 4 * 1024 * 1024
CHROME_HISTORY_CONTROL = "playwright_chromium_cdp"

ROW_IDS = (
    "artifact_custody",
    "static_server_and_proxy",
    "initial_authority",
    "reattachment",
    "onboarding",
    "system",
    "durable_sessions",
    "history_and_attachments",
    "live_activity",
    "spatial_semantics",
    "accessibility",
    "privacy_and_recovery",
    "compatibility_closeout",
)

SOURCE_PIN_IDS = (
    "core",
    "ollama_provider",
    "openai_provider",
    "public_text_link_filter",
    "spatial_local_lexical",
    "agentic_engine",
    "memory",
    "macos_computer_resource",
)

INPUT_DIGEST_IDS = (
    "compatibility_record_sha256",
    "shell_archive_sha256",
    "artifact_manifest_sha256",
    "qualified_build_receipt_sha256",
    "core_compatibility_lock_sha256",
    "core_wheel_sha256",
    "integration_contract_sha256",
    "accessibility_owner_review_sha256",
    "accessibility_owner_review_signature_sha256",
    "accessibility_probe_source_sha256",
    "rollback_record_sha256",
)


class WebShellAcceptanceError(ReleaseValidationError):
    """One Web Shell acceptance input, phase, or result failed closed."""


def sha256_digest(raw: bytes) -> str:
    return f"sha256:{sha256_bytes(raw)}"


def valid_digest(value: object, *, nonzero: bool = False) -> TypeGuard[str]:
    return (
        type(value) is str
        and (not nonzero or value != "sha256:" + "0" * 64)
        and SHA256_PATTERN.fullmatch(value) is not None
    )


def require_digest(value: object, *, label: str) -> str:
    if not valid_digest(value):
        raise WebShellAcceptanceError(f"Web Shell {label} digest is invalid")
    return value


def validate_web_shell_acceptance_result_bytes(raw: bytes) -> dict[str, object]:
    """Validate one exact canonical, closed, content-sanitized result object."""

    if type(raw) is not bytes or not raw or len(raw) > MAX_RESULT_BYTES:
        raise WebShellAcceptanceError("Web Shell acceptance result bytes are invalid")
    try:
        value = parse_json_object(raw, label="Web Shell acceptance result")
        if raw != canonical_json_bytes(value):
            raise CompatibilityLockError("result is not canonical JSON")
        schema = load_release_schema(RESULT_SCHEMA_PATH)
        validate_schema_value(value, schema=schema, root=schema, path="$", depth=0)
    except CompatibilityLockError as exc:
        raise WebShellAcceptanceError("Web Shell acceptance result is invalid") from exc
    _validate_correlations(value)
    _reject_path_or_payload_disclosure(value)
    return value


def load_web_shell_acceptance_result(path: Path) -> tuple[dict[str, object], bytes]:
    """Capture and validate one result without following aliases."""

    try:
        raw = read_regular_file(path, label="Web Shell acceptance result")
    except CompatibilityLockError as exc:
        raise WebShellAcceptanceError("Web Shell acceptance result is unavailable") from exc
    return validate_web_shell_acceptance_result_bytes(raw), raw


def publish_web_shell_acceptance_result(output: Path, value: Mapping[str, object]) -> Path:
    """Publish a new private result atomically without recovery or replacement."""

    destination = _new_result_path(output)
    raw = canonical_json_bytes(dict(value))
    validate_web_shell_acceptance_result_bytes(raw)
    stage = destination.with_name(f".{destination.name}.stage")
    descriptor = -1
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(stage, flags, 0o600)
        os.fchmod(descriptor, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WebShellAcceptanceError("Web Shell result write made no progress")
            view = view[written:]
        os.fsync(descriptor)
        observed = os.fstat(descriptor)
        if (
            not stat.S_ISREG(observed.st_mode)
            or observed.st_nlink != 1
            or observed.st_uid != os.geteuid()
            or stat.S_IMODE(observed.st_mode) != 0o600
            or observed.st_size != len(raw)
        ):
            raise WebShellAcceptanceError("Web Shell result stage is unsafe")
        os.close(descriptor)
        descriptor = -1
        publish_file_no_replace(stage, destination)
        found, found_raw = load_web_shell_acceptance_result(destination)
        if found != value or found_raw != raw or stage.exists() or stage.is_symlink():
            raise WebShellAcceptanceError("published Web Shell result differs")
        return destination
    except FileExistsError as exc:
        raise WebShellAcceptanceError("Web Shell result publication reuse is forbidden") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if stage.exists() and not stage.is_symlink():
            try:
                named = stage.lstat()
                if stat.S_ISREG(named.st_mode) and named.st_nlink == 1:
                    stage.unlink()
            except OSError:
                pass


def result_sha256(raw: bytes) -> str:
    """Return the canonical prefixed digest for an already validated result."""

    validate_web_shell_acceptance_result_bytes(raw)
    return sha256_digest(raw)


def web_shell_details(
    result: Mapping[str, object],
    *,
    raw: bytes,
) -> dict[str, object]:
    """Derive the public, path-free evidence summary from the full private result."""

    validated = validate_web_shell_acceptance_result_bytes(raw)
    if dict(result) != validated:
        raise WebShellAcceptanceError("Web Shell result changed before evidence derivation")
    inputs = validated["inputs"]
    builds = validated["builds"]
    assert type(inputs) is dict
    assert type(builds) is dict
    return {
        "schema_id": DETAILS_SCHEMA_ID,
        "result_sha256": sha256_digest(raw),
        **inputs,
        "build_a_record_sha256": sha256_digest(canonical_json_bytes(builds["a"])),
        "build_b_record_sha256": sha256_digest(canonical_json_bytes(builds["b"])),
        "builds_equal": True,
        "source_pins": validated["source_pins"],
        "host": validated["host"],
        "rows": validated["rows"],
        "diagnostic_tree_sha256": validated["diagnostic_tree_sha256"],
        "privacy_scan_sha256": validated["privacy_scan_sha256"],
        "lifecycle": validated["lifecycle"],
    }


def source_pins_from_lock(lock: Mapping[str, object]) -> dict[str, object]:
    """Copy the exact eight source identities from the compatibility lock."""

    raw = lock.get("source_pins")
    if type(raw) is not dict or set(raw) != set(SOURCE_PIN_IDS):
        raise WebShellAcceptanceError("Web Shell acceptance source-pin inventory is invalid")
    try:
        return {role: SourcePin.parse(role, raw[role]).as_dict() for role in SOURCE_PIN_IDS}
    except ReleaseValidationError as exc:
        raise WebShellAcceptanceError("Web Shell acceptance source pin is invalid") from exc


def _validate_correlations(result: Mapping[str, object]) -> None:
    rows = result.get("rows")
    if type(rows) is not dict or set(rows) != set(ROW_IDS):
        raise WebShellAcceptanceError("Web Shell acceptance row inventory is invalid")
    inputs = result.get("inputs")
    if type(inputs) is not dict:
        raise WebShellAcceptanceError("Web Shell acceptance input tuple is invalid")
    pending = rows["accessibility"].get("status") == "machine_verified"
    expected = set(INPUT_DIGEST_IDS)
    if pending:
        expected -= {
            "accessibility_owner_review_sha256",
            "accessibility_owner_review_signature_sha256",
        }
        expected.add("independent_accessibility_review_scope_sha256")
        if (
            inputs.get("independent_accessibility_review_scope_sha256") != SCOPE_DIGEST
            or rows["accessibility"].get("independent_owner_observations") != DEFERRED_OBSERVATIONS
        ):
            raise WebShellAcceptanceError("first stable independent review scope changed")
    if set(inputs) != expected:
        raise WebShellAcceptanceError("Web Shell acceptance input tuple is invalid")
    pins = result.get("source_pins")
    if type(pins) is not dict or set(pins) != set(SOURCE_PIN_IDS):
        raise WebShellAcceptanceError("Web Shell acceptance source pins are invalid")
    builds = result.get("builds")
    if type(builds) is not dict:
        raise WebShellAcceptanceError("Web Shell acceptance build records are invalid")
    first = builds.get("a")
    second = builds.get("b")
    equality = builds.get("equality")
    if type(first) is not dict or type(second) is not dict or type(equality) is not dict:
        raise WebShellAcceptanceError("Web Shell acceptance build records are invalid")
    compared = {
        "source": first.get("source_commit") == second.get("source_commit"),
        "package_json": first.get("package_json_sha256") == second.get("package_json_sha256"),
        "lock": first.get("package_lock_sha256") == second.get("package_lock_sha256"),
        "authenticated_inventory": first.get("authenticated_cache_inventory_sha256")
        == second.get("authenticated_cache_inventory_sha256"),
        "installed_closure": first.get("installed_lock_closure_tree_sha256")
        == second.get("installed_lock_closure_tree_sha256"),
        "dist": first.get("dist_tree_sha256") == second.get("dist_tree_sha256"),
        "legal_bundle": first.get("legal_bundle_manifest_sha256")
        == second.get("legal_bundle_manifest_sha256"),
        "build_receipt": first.get("qualified_build_receipt_sha256")
        == second.get("qualified_build_receipt_sha256"),
        "archive": first.get("archive_sha256") == second.get("archive_sha256"),
        "manifest": first.get("manifest_sha256") == second.get("manifest_sha256"),
    }
    if not all(compared.values()) or any(
        equality.get(key) is not value for key, value in compared.items()
    ):
        raise WebShellAcceptanceError("Web Shell A/B build equality is invalid")
    if equality.get("all_equal") is not True:
        raise WebShellAcceptanceError("Web Shell A/B build equality did not pass")
    if (
        inputs.get("shell_archive_sha256") != first.get("archive_sha256")
        or inputs.get("artifact_manifest_sha256") != first.get("manifest_sha256")
        or inputs.get("qualified_build_receipt_sha256")
        != first.get("qualified_build_receipt_sha256")
        or first.get("source_commit") != pins["core"].get("commit")
    ):
        raise WebShellAcceptanceError("Web Shell result does not bind its selected build")
    host = result.get("host")
    safari = host.get("safari") if type(host) is dict else None
    if type(safari) is not dict or safari.get("session_count") != (
        safari.get("reduced_motion_session_count", 0)
        + safari.get("ordinary_motion_session_count", 0)
    ):
        raise WebShellAcceptanceError("Web Shell browser-session aggregate is invalid")
    if "chrome" in host and not chrome_matches_release(host["chrome"], inputs, pins):
        raise WebShellAcceptanceError("Google Chrome history used different release artifacts")


def chrome_matches_release(
    chrome: Mapping[str, object], inputs: Mapping[str, object], pins: Mapping[str, object]
) -> bool:
    return (
        chrome["core_source_commit"] == pins["core"]["commit"]
        and chrome["core_wheel_sha256"] == inputs["core_wheel_sha256"]
        and chrome["shell_archive_sha256"] == inputs["shell_archive_sha256"]
        and chrome["compatibility_lock_sha256"] == inputs["core_compatibility_lock_sha256"]
        and chrome["browser_context_id_sha256"] != chrome["target_id_sha256"]
    )


def browser_sessions_match_host(host: object, measured: Mapping[str, object]) -> bool:
    """Keep Google Chrome separate from every Safari WebDriver and motion observation."""
    if (
        type(host) is not dict
        or type(host.get("safari")) is not dict
        or ("chrome" in host) != ("chrome" in measured)
    ):
        return False
    reported = {
        key: host["chrome"] if key == "chrome" else host["safari"].get(key) for key in measured
    }
    return canonical_json_bytes(reported) == canonical_json_bytes(measured)


def _new_result_path(path: Path) -> Path:
    if not isinstance(path, Path) or not path.is_absolute() or path.name in {"", ".", ".."}:
        raise WebShellAcceptanceError("Web Shell result path must be new and absolute")
    try:
        parent = path.parent.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell result parent is unavailable") from exc
    destination = parent / path.name
    if destination != path or destination.exists() or destination.is_symlink():
        raise WebShellAcceptanceError("Web Shell result publication reuse is forbidden")
    stage = destination.with_name(f".{destination.name}.stage")
    if stage.exists() or stage.is_symlink():
        raise WebShellAcceptanceError("Web Shell result stage already exists")
    return destination


def _reject_path_or_payload_disclosure(value: object) -> None:
    if type(value) is dict:
        for key, item in value.items():
            if key.endswith("_path") or key.endswith("_payload") or key.endswith("_url"):
                raise WebShellAcceptanceError("Web Shell result contains disallowed content")
            _reject_path_or_payload_disclosure(item)
    elif type(value) is list:
        for item in value:
            _reject_path_or_payload_disclosure(item)
    elif type(value) is str and ("\n" in value or "\r" in value or "\0" in value):
        raise WebShellAcceptanceError("Web Shell result contains disallowed content")


__all__ = (
    "CHROME_HISTORY_CONTROL",
    "DETAILS_SCHEMA_ID",
    "INPUT_DIGEST_IDS",
    "RESULT_PUBLICATION_PROFILE",
    "RESULT_SCHEMA_ID",
    "ROW_IDS",
    "SOURCE_PIN_IDS",
    "WebShellAcceptanceError",
    "browser_sessions_match_host",
    "chrome_matches_release",
    "load_web_shell_acceptance_result",
    "publish_web_shell_acceptance_result",
    "require_digest",
    "result_sha256",
    "sha256_digest",
    "source_pins_from_lock",
    "valid_digest",
    "validate_web_shell_acceptance_result_bytes",
    "web_shell_details",
)
