"""Signed independent-review contract for Web Shell accessibility."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
    read_regular_file,
    validate_schema_value,
)
from tools.release_support.identity import QUALIFIED_MACOS_BUILD, QUALIFIED_MACOS_VERSION
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.distribution.web_shell_release_target import (
    EXPECTED_SAFARI_BUILD,
    EXPECTED_SAFARI_VERSION,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = (
    REPOSITORY_ROOT
    / "docs/release/schemas/0.1.0/web-shell-accessibility-owner-review-v1.schema.json"
)
SCHEMA_ID = "branespace.web_shell_accessibility_owner_review.v1"
PROBE_SCHEMA_ID = "branespace.web_shell_accessibility_probe_evidence.v1"
SIGNATURE_NAMESPACE = SCHEMA_ID
SIGNED_REVIEW_EVIDENCE_TIER = "independent_signed_review"
ACCESSIBILITY_COORDINATE_FIELDS = (
    "accessibility_probe_source_sha256",
    "shell_archive_sha256",
    "artifact_manifest_sha256",
    "qualified_build_receipt_sha256",
    "compatibility_record_sha256",
    "core_compatibility_lock_sha256",
    "core_wheel_sha256",
    "integration_contract_sha256",
    "operating_system",
    "operating_system_version",
    "operating_system_build",
    "architecture",
    "safari_version",
    "safari_build",
    "safari_bundle_identifier",
    "safari_executable_sha256",
    "safaridriver_version",
    "safaridriver_binary_sha256",
    "safaridriver_version_output_sha256",
    "safari_info_plist_sha256",
)

# The release owner selected this reviewer and one-purpose public key for 0.1.0.
REPOSITORY_REVIEWER_PRINCIPAL = "ivansivak86"
REPOSITORY_REVIEWER_ED25519_PUBLIC_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMM9H+53gnE6UnL+gCITBS2prrRGKKdrBmU3/H6q9vuK"
)

CHECK_IDS = (
    "keyboard_primary_transcript",
    "related_fallback_equivalence",
    "visible_focus",
    "live_status_announcements",
    "modal_focus_containment_restoration",
    "target_navigation",
    "reduced_motion",
    "acceleration_unavailable",
    "automated_findings_reviewed",
    "manual_paths_complete",
)
COMMON_PROBE_CHECK_IDS = (
    "motion_preference_observed",
    "primary_transcript_operable",
    "related_target_identity_order",
    "related_targets_operable",
    "visible_focus",
    "live_status_region",
    "modal_focus_containment_restoration",
    "target_navigation",
    "acceleration_unavailable_linear_operation",
)
PROBE_CHECK_IDS = {
    "ordinary_motion": (*COMMON_PROBE_CHECK_IDS, "spatial_exit_restoration"),
    "reduced_motion": (*COMMON_PROBE_CHECK_IDS, "spatial_entry_blocked"),
}

_ATTESTATION = (
    "I independently reviewed the fixed Web Shell accessibility checklist and "
    "repository-owned probe evidence against the bound release coordinates, using "
    "genuine ordinary-motion and reduced-motion operating-system settings without "
    "media emulation or global-setting automation."
)
_PASS_NOTE = "Independently reviewed and passed."
_PRINCIPAL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]{2,127}")
_IDENTITY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._@+-]{2,127}")
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_SESSION_FIELDS = {
    "session_id_sha256",
    "fresh_w3c_session",
    "origin_storage_preflight_empty",
    "origin_cache_storage_preflight_empty",
    "origin_storage_postcondition_empty",
    "origin_cache_storage_postcondition_empty",
    "reduced_motion",
}
_ZERO_DIGEST = "sha256:" + ("0" * 64)
_COORDINATE_DIGEST_FIELDS = {
    name for name in ACCESSIBILITY_COORDINATE_FIELDS if name.endswith("_sha256")
}
_SSH_KEYGEN = Path("/usr/bin/ssh-keygen")
_SIGNATURE_TIMEOUT_SECONDS = 10.0
_MAX_SIGNATURE_BYTES = 16 * 1024
_MAX_REVIEW_BYTES = 512 * 1024
_MAX_PROBE_EVIDENCE_BYTES = 256 * 1024


@dataclass(frozen=True, slots=True)
class AccessibilityReviewerTrustAnchor:
    """One exact independent OpenSSH Ed25519 reviewer identity."""

    principal: str
    public_key: str
    fingerprint: str


@dataclass(frozen=True, slots=True)
class ValidatedAccessibilityReview:
    """Verified review plus its closed signed-session projection."""

    value: Mapping[str, object]
    signed_review_sessions: tuple[Mapping[str, object], ...]
    probe_evidence_sha256: tuple[str, str]
    signature_sha256: str
    reviewer_key_fingerprint: str


def repository_accessibility_reviewer_trust_anchor() -> AccessibilityReviewerTrustAnchor:
    """Return the release-owner pin, rejecting the repository placeholder."""

    if (
        REPOSITORY_REVIEWER_PRINCIPAL == "UNASSIGNED"
        or REPOSITORY_REVIEWER_ED25519_PUBLIC_KEY == "UNASSIGNED"
    ):
        raise WebShellAcceptanceError("Web Shell accessibility reviewer trust anchor is unassigned")
    return accessibility_reviewer_trust_anchor(
        principal=REPOSITORY_REVIEWER_PRINCIPAL,
        public_key=REPOSITORY_REVIEWER_ED25519_PUBLIC_KEY,
    )


def accessibility_reviewer_trust_anchor(
    *,
    principal: str,
    public_key: str,
) -> AccessibilityReviewerTrustAnchor:
    """Validate one exact principal and raw Ed25519 OpenSSH public key."""

    if type(principal) is not str or _PRINCIPAL_PATTERN.fullmatch(principal) is None:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer principal is invalid")
    normalized, key_bytes = _parse_ed25519_public_key(public_key)
    return AccessibilityReviewerTrustAnchor(
        principal=principal,
        public_key=normalized,
        fingerprint=_digest(key_bytes),
    )


def validate_signed_accessibility_owner_review_bytes(
    raw: bytes,
    signature_raw: bytes,
    *,
    expected_coordinates: Mapping[str, str],
    trust_anchor: AccessibilityReviewerTrustAnchor | None = None,
    now: datetime | None = None,
) -> ValidatedAccessibilityReview:
    """Verify canonical content, exact coordinates, reviewer pin, and SSH signature."""

    if type(raw) is not bytes or not 1 <= len(raw) <= _MAX_REVIEW_BYTES:
        raise WebShellAcceptanceError("Web Shell accessibility owner review is invalid")
    require_accessibility_review_coordinates(expected_coordinates)
    anchor = trust_anchor or repository_accessibility_reviewer_trust_anchor()
    if type(anchor) is not AccessibilityReviewerTrustAnchor:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer trust anchor is invalid")
    derived_anchor = accessibility_reviewer_trust_anchor(
        principal=anchor.principal,
        public_key=anchor.public_key,
    )
    if anchor != derived_anchor:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer trust anchor is invalid")
    try:
        value = parse_json_object(raw, label="Web Shell accessibility owner review")
        if raw != canonical_json_bytes(value):
            raise CompatibilityLockError("owner review is not canonical JSON")
        schema = parse_json_object(
            read_regular_file(SCHEMA_PATH, label="Web Shell accessibility review schema"),
            label="Web Shell accessibility review schema",
        )
        validate_schema_value(value, schema=schema, root=schema, path="$", depth=0)
    except CompatibilityLockError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility owner review is invalid") from exc
    if value.get("attestation") != _ATTESTATION:
        raise WebShellAcceptanceError("Web Shell accessibility owner review attestation is invalid")
    _require_independent_identity(value)
    _require_review_timestamp(value, now=now)
    coordinates = value.get("coordinates")
    if type(coordinates) is not dict or coordinates != dict(expected_coordinates):
        raise WebShellAcceptanceError(
            "Web Shell accessibility review differs from release coordinates"
        )
    _require_signature_binding(value, anchor=anchor)
    _require_checklist(value)
    sessions, evidence_digests = _require_probe_runs(
        value,
        expected_coordinates=expected_coordinates,
    )
    _verify_detached_signature(raw, signature_raw, anchor=anchor)
    return ValidatedAccessibilityReview(
        value=value,
        signed_review_sessions=sessions,
        probe_evidence_sha256=evidence_digests,
        signature_sha256=_digest(signature_raw),
        reviewer_key_fingerprint=anchor.fingerprint,
    )


def probe_evidence_bytes(
    *,
    motion_mode: str,
    coordinates: Mapping[str, str],
    session: Mapping[str, object],
    observation_digests: Mapping[str, str],
) -> bytes:
    """Build one canonical content-free record from the fixed repository probe."""

    require_accessibility_review_coordinates(coordinates)
    checks = PROBE_CHECK_IDS.get(motion_mode)
    if checks is None or set(observation_digests) != set(checks):
        raise WebShellAcceptanceError("Web Shell accessibility probe transcript is invalid")
    transcript = {
        check_id: {
            "outcome": "pass",
            "observation_sha256": observation_digests[check_id],
        }
        for check_id in checks
    }
    body: dict[str, object] = {
        "schema_id": PROBE_SCHEMA_ID,
        "schema_version": 1,
        "motion_mode": motion_mode,
        "coordinates": dict(coordinates),
        "session": dict(session),
        "transcript": transcript,
        "transcript_sha256": _digest(canonical_json_bytes(transcript)),
    }
    value = {**body, "evidence_sha256": _digest(canonical_json_bytes(body))}
    _validate_probe_evidence(
        value,
        motion_mode=motion_mode,
        expected_coordinates=coordinates,
    )
    return canonical_json_bytes(value)


def validate_probe_evidence_bytes(
    raw: bytes,
    *,
    expected_coordinates: Mapping[str, str] | None = None,
) -> Mapping[str, object]:
    """Validate one canonical, closed fixed-probe record without disclosing content."""

    if type(raw) is not bytes or not 1 <= len(raw) <= _MAX_PROBE_EVIDENCE_BYTES:
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence is invalid")
    try:
        value = parse_json_object(raw, label="Web Shell accessibility probe evidence")
        if raw != canonical_json_bytes(value):
            raise CompatibilityLockError("probe evidence is not canonical JSON")
    except CompatibilityLockError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence is invalid") from exc
    coordinates = value.get("coordinates")
    if type(coordinates) is not dict:
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence is invalid")
    validated_coordinates = require_accessibility_review_coordinates(coordinates)
    if expected_coordinates is not None:
        required_expected = require_accessibility_review_coordinates(expected_coordinates)
        if validated_coordinates != required_expected:
            raise WebShellAcceptanceError(
                "Web Shell accessibility probe differs from release coordinates"
            )
    motion_mode = value.get("motion_mode")
    if type(motion_mode) is not str:
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence is invalid")
    _validate_probe_evidence(
        value,
        motion_mode=motion_mode,
        expected_coordinates=validated_coordinates,
    )
    return value


def require_accessibility_review_coordinates(
    value: Mapping[str, str],
) -> dict[str, str]:
    """Require one closed, content-safe first-public accessibility tuple."""

    expected_constants = {
        "operating_system": "macos",
        "operating_system_version": QUALIFIED_MACOS_VERSION,
        "operating_system_build": QUALIFIED_MACOS_BUILD,
        "architecture": "arm64",
        "safari_version": EXPECTED_SAFARI_VERSION,
        "safari_build": EXPECTED_SAFARI_BUILD,
        "safari_bundle_identifier": "com.apple.Safari",
    }
    if type(value) is not dict or set(value) != set(ACCESSIBILITY_COORDINATE_FIELDS):
        raise WebShellAcceptanceError("Web Shell accessibility release coordinates are invalid")
    for name, item in value.items():
        if (
            type(item) is not str
            or not item
            or len(item) > 255
            or "\0" in item
            or "\r" in item
            or "\n" in item
        ):
            raise WebShellAcceptanceError("Web Shell accessibility release coordinates are invalid")
        if name in _COORDINATE_DIGEST_FIELDS and not _valid_nonzero_digest(item):
            raise WebShellAcceptanceError("Web Shell accessibility release coordinates are invalid")
    if any(value.get(name) != item for name, item in expected_constants.items()):
        raise WebShellAcceptanceError("Web Shell accessibility release coordinates are invalid")
    return dict(value)


def _require_independent_identity(value: Mapping[str, object]) -> None:
    preparer = value.get("artifact_preparer_identity")
    reviewer = value.get("reviewer_identity")
    if (
        type(preparer) is not str
        or type(reviewer) is not str
        or _IDENTITY_PATTERN.fullmatch(preparer) is None
        or _IDENTITY_PATTERN.fullmatch(reviewer) is None
        or preparer.strip().casefold() == reviewer.strip().casefold()
        or any("unassigned" in identity.casefold() for identity in (preparer, reviewer))
    ):
        raise WebShellAcceptanceError(
            "Web Shell accessibility review is not independently identified"
        )


def _require_review_timestamp(
    value: Mapping[str, object],
    *,
    now: datetime | None,
) -> None:
    try:
        reviewed = datetime.fromisoformat(str(value["reviewed_at_utc"]).replace("Z", "+00:00"))
    except (KeyError, ValueError) as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility review timestamp is invalid"
        ) from exc
    current = now or datetime.now(UTC)
    if reviewed.tzinfo != UTC or reviewed > current:
        raise WebShellAcceptanceError("Web Shell accessibility review timestamp is invalid")


def _require_signature_binding(
    value: Mapping[str, object],
    *,
    anchor: AccessibilityReviewerTrustAnchor,
) -> None:
    binding = value.get("signature_binding")
    expected = {
        "algorithm": "openssh-sshsig-ed25519",
        "namespace": SIGNATURE_NAMESPACE,
        "reviewer_principal": anchor.principal,
        "reviewer_key_fingerprint": anchor.fingerprint,
    }
    if type(binding) is not dict or binding != expected:
        raise WebShellAcceptanceError("Web Shell accessibility signature binding is invalid")


def _require_checklist(value: Mapping[str, object]) -> None:
    checklist = value.get("checklist")
    if type(checklist) is not dict or set(checklist) != set(CHECK_IDS):
        raise WebShellAcceptanceError("Web Shell accessibility checklist is incomplete")
    for check_id in CHECK_IDS:
        check = checklist[check_id]
        if type(check) is not dict or check.get("outcome") != "pass":
            raise WebShellAcceptanceError("Web Shell accessibility checklist did not pass")
        if check.get("notes") != _PASS_NOTE:
            raise WebShellAcceptanceError("Web Shell accessibility checklist note is invalid")


def _require_probe_runs(
    value: Mapping[str, object],
    *,
    expected_coordinates: Mapping[str, str],
) -> tuple[tuple[Mapping[str, object], ...], tuple[str, str]]:
    runs = value.get("probe_runs")
    if type(runs) is not dict or set(runs) != {"ordinary_motion", "reduced_motion"}:
        raise WebShellAcceptanceError("Web Shell accessibility probe runs are incomplete")
    sessions: list[Mapping[str, object]] = []
    evidence_digests: list[str] = []
    for mode in ("ordinary_motion", "reduced_motion"):
        probe = runs[mode]
        _validate_probe_evidence(
            probe,
            motion_mode=mode,
            expected_coordinates=expected_coordinates,
        )
        assert type(probe) is dict
        session = probe["session"]
        assert type(session) is dict
        sessions.append({**session, "evidence_tier": SIGNED_REVIEW_EVIDENCE_TIER})
        digest = probe["evidence_sha256"]
        assert type(digest) is str
        evidence_digests.append(digest)
    identities = [session["session_id_sha256"] for session in sessions]
    if len(set(identities)) != 2:
        raise WebShellAcceptanceError("Web Shell accessibility signed sessions are not distinct")
    return tuple(sessions), (evidence_digests[0], evidence_digests[1])


def _validate_probe_evidence(
    value: object,
    *,
    motion_mode: str,
    expected_coordinates: Mapping[str, str],
) -> None:
    expected_fields = {
        "schema_id",
        "schema_version",
        "motion_mode",
        "coordinates",
        "session",
        "transcript",
        "transcript_sha256",
        "evidence_sha256",
    }
    if (
        type(value) is not dict
        or set(value) != expected_fields
        or value.get("schema_id") != PROBE_SCHEMA_ID
        or value.get("schema_version") != 1
        or value.get("motion_mode") != motion_mode
        or value.get("coordinates") != dict(expected_coordinates)
    ):
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence is invalid")
    session = value.get("session")
    expected_reduced = motion_mode == "reduced_motion"
    _validate_probe_session(session, expected_reduced=expected_reduced)
    transcript = value.get("transcript")
    checks = PROBE_CHECK_IDS.get(motion_mode)
    if type(transcript) is not dict or checks is None or set(transcript) != set(checks):
        raise WebShellAcceptanceError("Web Shell accessibility probe transcript is invalid")
    for check_id in checks:
        check = transcript[check_id]
        if (
            type(check) is not dict
            or set(check) != {"outcome", "observation_sha256"}
            or check.get("outcome") != "pass"
            or not _valid_nonzero_digest(check.get("observation_sha256"))
        ):
            raise WebShellAcceptanceError("Web Shell accessibility probe transcript did not pass")
    expected_transcript_digest = _digest(canonical_json_bytes(transcript))
    if value.get("transcript_sha256") != expected_transcript_digest:
        raise WebShellAcceptanceError("Web Shell accessibility probe transcript digest changed")
    body = {name: item for name, item in value.items() if name != "evidence_sha256"}
    expected_evidence_digest = _digest(canonical_json_bytes(body))
    if value.get("evidence_sha256") != expected_evidence_digest:
        raise WebShellAcceptanceError("Web Shell accessibility probe evidence digest changed")


def _validate_probe_session(value: object, *, expected_reduced: bool) -> None:
    if type(value) is not dict or set(value) != _SESSION_FIELDS:
        raise WebShellAcceptanceError("Web Shell accessibility probe session is invalid")
    if (
        not _valid_nonzero_digest(value.get("session_id_sha256"))
        or value.get("reduced_motion") is not expected_reduced
        or any(
            value.get(name) is not True
            for name in _SESSION_FIELDS - {"session_id_sha256", "reduced_motion"}
        )
    ):
        raise WebShellAcceptanceError("Web Shell accessibility probe session did not pass")


def _verify_detached_signature(
    raw: bytes,
    signature_raw: bytes,
    *,
    anchor: AccessibilityReviewerTrustAnchor,
) -> None:
    _validate_signature_container(signature_raw)
    try:
        key_status = _SSH_KEYGEN.stat()
    except OSError as exc:
        raise WebShellAcceptanceError(
            "OpenSSH accessibility signature verifier is unavailable"
        ) from exc
    if not stat.S_ISREG(key_status.st_mode) or not os.access(_SSH_KEYGEN, os.X_OK):
        raise WebShellAcceptanceError("OpenSSH accessibility signature verifier is unavailable")
    try:
        with tempfile.TemporaryDirectory(prefix="branespace-accessibility-signature-") as raw_dir:
            root = Path(raw_dir).resolve()
            os.chmod(root, 0o700)
            allowed_signers = root / "allowed_signers"
            signature = root / "review.sig"
            _write_private_file(
                allowed_signers,
                f"{anchor.principal} {anchor.public_key}\n".encode("ascii"),
            )
            _write_private_file(signature, signature_raw)
            completed = subprocess.run(
                (
                    str(_SSH_KEYGEN),
                    "-Y",
                    "verify",
                    "-f",
                    str(allowed_signers),
                    "-I",
                    anchor.principal,
                    "-n",
                    SIGNATURE_NAMESPACE,
                    "-s",
                    str(signature),
                ),
                check=False,
                close_fds=True,
                cwd="/",
                env={
                    "HOME": str(root),
                    "LANG": "C",
                    "PATH": "/usr/bin:/bin",
                    "TMPDIR": str(root),
                },
                input=raw,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_SIGNATURE_TIMEOUT_SECONDS,
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility signature verification failed"
        ) from exc
    if completed.returncode != 0:
        raise WebShellAcceptanceError("Web Shell accessibility signature verification failed")


def _validate_signature_container(value: bytes) -> None:
    if type(value) is not bytes or not 1 <= len(value) <= _MAX_SIGNATURE_BYTES:
        raise WebShellAcceptanceError("Web Shell accessibility signature is invalid")
    try:
        text = value.decode("ascii")
    except UnicodeDecodeError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility signature is invalid") from exc
    if (
        "\r" in text
        or "\0" in text
        or not text.startswith("-----BEGIN SSH SIGNATURE-----\n")
        or not text.endswith("-----END SSH SIGNATURE-----\n")
    ):
        raise WebShellAcceptanceError("Web Shell accessibility signature is invalid")


def _write_private_file(path: Path, contents: bytes) -> None:
    descriptor = -1
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags, 0o600)
        os.fchmod(descriptor, 0o600)
        offset = 0
        while offset < len(contents):
            written = os.write(descriptor, contents[offset:])
            if written <= 0:
                raise WebShellAcceptanceError("Web Shell accessibility signature custody failed")
            offset += written
        os.fsync(descriptor)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility signature custody failed") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _parse_ed25519_public_key(value: object) -> tuple[str, bytes]:
    if type(value) is not str or value != value.strip() or len(value) > 256:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    parts = value.split(" ")
    if len(parts) != 2 or parts[0] != "ssh-ed25519" or not parts[1]:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility reviewer public key is invalid"
        ) from exc
    if base64.b64encode(blob).decode("ascii") != parts[1]:
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    algorithm, offset = _ssh_string(blob, 0)
    key_bytes, offset = _ssh_string(blob, offset)
    if algorithm != b"ssh-ed25519" or len(key_bytes) != 32 or offset != len(blob):
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    return value, key_bytes


def _ssh_string(value: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(value):
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    length = int.from_bytes(value[offset : offset + 4], "big")
    start = offset + 4
    end = start + length
    if length > 1024 or end > len(value):
        raise WebShellAcceptanceError("Web Shell accessibility reviewer public key is invalid")
    return value[start:end], end


def _valid_nonzero_digest(value: object) -> bool:
    return (
        type(value) is str
        and value != _ZERO_DIGEST
        and _DIGEST_PATTERN.fullmatch(value) is not None
    )


def _digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


__all__ = (
    "ACCESSIBILITY_COORDINATE_FIELDS",
    "AccessibilityReviewerTrustAnchor",
    "CHECK_IDS",
    "COMMON_PROBE_CHECK_IDS",
    "PROBE_CHECK_IDS",
    "PROBE_SCHEMA_ID",
    "REPOSITORY_REVIEWER_ED25519_PUBLIC_KEY",
    "REPOSITORY_REVIEWER_PRINCIPAL",
    "SCHEMA_ID",
    "SIGNATURE_NAMESPACE",
    "SIGNED_REVIEW_EVIDENCE_TIER",
    "ValidatedAccessibilityReview",
    "accessibility_reviewer_trust_anchor",
    "probe_evidence_bytes",
    "require_accessibility_review_coordinates",
    "repository_accessibility_reviewer_trust_anchor",
    "validate_probe_evidence_bytes",
    "validate_signed_accessibility_owner_review_bytes",
)
