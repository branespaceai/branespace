"""Private immutable progress evidence for Web Shell production acceptance."""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
)
from tools.release_foundation.publication import publish_file_no_replace
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    ROW_IDS,
    WebShellAcceptanceError,
)
from tools.web_shell.acceptance.web_shell_acceptance_phase_evidence import (
    BROWSER_PHASE_IDS,
    PHASE_EVIDENCE_SCHEMA_ID,
    browser_session_summary_from_records,
    phase_evidence,
    validate_phase_evidence,
)

DIAGNOSTIC_SCHEMA_ID = "branespace.web_shell_acceptance_diagnostic.v1"
MAX_RECORD_BYTES = 64 * 1024
MAX_DIAGNOSTIC_FILES = 1 + (len(ROW_IDS) * 3) + 1
_DIGEST_PREFIX = "sha256:"


@dataclass(slots=True)
class WebShellDiagnosticSession:
    """One descriptor-bound, append-only private case-record namespace."""

    root: Path
    descriptor: int = field(repr=False)
    run_id: str
    _started: set[str] = field(default_factory=set, init=False, repr=False)
    _finished: set[str] = field(default_factory=set, init=False, repr=False)
    _last_completed: str | None = field(default=None, init=False, repr=False)
    _failed: bool = field(default=False, init=False, repr=False)
    _sealed: bool = field(default=False, init=False, repr=False)

    @classmethod
    def open_new(cls, path: Path) -> WebShellDiagnosticSession:
        root, descriptor = _open_empty_private_directory(path)
        session = cls(
            root=root,
            descriptor=descriptor,
            run_id=f"sha256:{hashlib.sha256(secrets.token_bytes(32)).hexdigest()}",
        )
        try:
            session._publish(
                "00-run-started.json",
                {
                    "schema_id": DIAGNOSTIC_SCHEMA_ID,
                    "schema_version": 1,
                    "record_kind": "run_started",
                    "run_id": session.run_id,
                    "recorded_at_utc": _utc_now(),
                    "phase_inventory": list(ROW_IDS),
                },
            )
        except BaseException:
            os.close(descriptor)
            raise
        return session

    def close(self) -> None:
        if self.descriptor >= 0:
            os.close(self.descriptor)
            self.descriptor = -1

    def require_current(self) -> None:
        if self.descriptor < 0:
            raise WebShellAcceptanceError("Web Shell diagnostic session is closed")
        try:
            named = self.root.lstat()
            opened = os.fstat(self.descriptor)
        except OSError as exc:
            raise WebShellAcceptanceError("Web Shell diagnostic directory changed") from exc
        if (
            _identity(named) != _identity(opened)
            or not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
        ):
            raise WebShellAcceptanceError("Web Shell diagnostic directory changed")

    def phase_started(self, phase_id: str) -> None:
        self._require_writable_phase(phase_id)
        sequence = ROW_IDS.index(phase_id)
        expected_previous = set(ROW_IDS[:sequence])
        if self._finished != expected_previous:
            raise WebShellAcceptanceError("Web Shell diagnostic phase order is invalid")
        self._publish(
            f"{sequence + 1:02d}-{phase_id}-started.json",
            self._phase_record(
                phase_id,
                sequence=sequence,
                record_kind="phase_started",
            ),
        )
        self._started.add(phase_id)

    def phase_passed(
        self,
        phase_id: str,
        evidence: Mapping[str, object],
    ) -> str:
        self._require_active_phase(phase_id)
        sequence = ROW_IDS.index(phase_id)
        evidence_value = dict(evidence)
        expected_header = {
            "schema_id": PHASE_EVIDENCE_SCHEMA_ID,
            "schema_version": 1,
            "phase_id": phase_id,
            "status": "passed",
        }
        if any(evidence_value.get(key) != value for key, value in expected_header.items()):
            raise WebShellAcceptanceError("Web Shell phase evidence is invalid")
        _reject_diagnostic_disclosure(evidence_value)
        evidence_raw = canonical_json_bytes(evidence_value)
        evidence_digest = _digest(evidence_raw)
        self._publish(
            f"{sequence + 1:02d}-{phase_id}-evidence.json",
            evidence_value,
        )
        self._publish(
            f"{sequence + 1:02d}-{phase_id}-passed.json",
            {
                **self._phase_record(
                    phase_id,
                    sequence=sequence,
                    record_kind="phase_finished",
                ),
                "outcome": "passed",
                "evidence_sha256": evidence_digest,
            },
        )
        self._finished.add(phase_id)
        self._last_completed = phase_id
        return evidence_digest

    def phase_failed(self, phase_id: str, exc: BaseException) -> None:
        if self._failed or self._sealed:
            return
        self._require_active_phase(phase_id)
        sequence = ROW_IDS.index(phase_id)
        self._publish(
            f"{sequence + 1:02d}-{phase_id}-failed.json",
            {
                **self._phase_record(
                    phase_id,
                    sequence=sequence,
                    record_kind="phase_finished",
                ),
                "outcome": "failed",
                "classification": _failure_classification(exc),
                "last_completed_phase": self._last_completed or "none",
                "failure_tail": [
                    f"phase={phase_id} state=started",
                    f"phase={phase_id} state=failed classification={_failure_classification(exc)}",
                ],
            },
        )
        self._failed = True

    def preflight_failed(self, exc: BaseException) -> None:
        if self._failed or self._sealed or self._started:
            return
        self._publish(
            "01-preflight-failed.json",
            {
                "schema_id": DIAGNOSTIC_SCHEMA_ID,
                "schema_version": 1,
                "record_kind": "preflight_failed",
                "run_id": self.run_id,
                "recorded_at_utc": _utc_now(),
                "current_phase": "preflight",
                "last_completed_phase": "none",
                "classification": _failure_classification(exc),
                "failure_tail": [
                    "phase=preflight state=started",
                    f"phase=preflight state=failed classification={_failure_classification(exc)}",
                ],
            },
        )
        self._failed = True

    def record_unhandled_failure(self, exc: BaseException) -> None:
        """Preserve one closed failure record for an escaped executor error."""

        active = tuple(phase for phase in ROW_IDS if phase in self._started - self._finished)
        if len(active) == 1:
            self.phase_failed(active[0], exc)
            return
        if self._finished == set(ROW_IDS):
            self._publish(
                "99-postflight-failed.json",
                {
                    "schema_id": DIAGNOSTIC_SCHEMA_ID,
                    "schema_version": 1,
                    "record_kind": "postflight_failed",
                    "run_id": self.run_id,
                    "recorded_at_utc": _utc_now(),
                    "current_phase": "postflight",
                    "last_completed_phase": self._last_completed or "none",
                    "classification": _failure_classification(exc),
                    "failure_tail": [
                        "phase=postflight state=started",
                        "phase=postflight state=failed "
                        f"classification={_failure_classification(exc)}",
                    ],
                },
            )
            self._failed = True
            return
        self.preflight_failed(exc)

    def seal_success(self, row_evidence: Mapping[str, str]) -> str:
        if self._failed or self._sealed or not self._finished:
            raise WebShellAcceptanceError("Web Shell diagnostic session cannot pass")
        if self._finished != set(ROW_IDS) or set(row_evidence) != set(ROW_IDS):
            raise WebShellAcceptanceError("Web Shell diagnostic phase inventory is incomplete")
        observed = diagnostic_phase_evidence_digests(self.root)
        if observed != dict(row_evidence):
            raise WebShellAcceptanceError("Web Shell result row evidence lacks diagnostic custody")
        self._sealed = True
        return diagnostic_tree_sha256(self.root)

    def _phase_record(
        self,
        phase_id: str,
        *,
        sequence: int,
        record_kind: str,
    ) -> dict[str, object]:
        return {
            "schema_id": DIAGNOSTIC_SCHEMA_ID,
            "schema_version": 1,
            "record_kind": record_kind,
            "run_id": self.run_id,
            "phase_id": phase_id,
            "sequence": sequence,
            "recorded_at_utc": _utc_now(),
        }

    def _require_writable_phase(self, phase_id: str) -> None:
        if self._failed or self._sealed or phase_id not in ROW_IDS or phase_id in self._started:
            raise WebShellAcceptanceError("Web Shell diagnostic phase is invalid")

    def _require_active_phase(self, phase_id: str) -> None:
        if (
            self._failed
            or self._sealed
            or phase_id not in self._started
            or phase_id in self._finished
        ):
            raise WebShellAcceptanceError("Web Shell diagnostic phase is not active")

    def _publish(self, name: str, value: Mapping[str, object]) -> None:
        self.require_current()
        if not _safe_record_name(name):
            raise WebShellAcceptanceError("Web Shell diagnostic record name is invalid")
        _validate_diagnostic_record(value)
        raw = canonical_json_bytes(dict(value))
        if not raw or len(raw) > MAX_RECORD_BYTES:
            raise WebShellAcceptanceError("Web Shell diagnostic record exceeds its bound")
        stage = self.root / f".{name}.stage"
        target = self.root / name
        descriptor = -1
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(stage, flags, 0o600)
            os.fchmod(descriptor, 0o600)
            offset = 0
            while offset < len(raw):
                written = os.write(descriptor, raw[offset:])
                if written <= 0:
                    raise WebShellAcceptanceError(
                        "Web Shell diagnostic record write made no progress"
                    )
                offset += written
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = -1
            publish_file_no_replace(stage, target)
            if _read_record(target) != raw:
                raise WebShellAcceptanceError("Web Shell diagnostic record changed")
            os.fsync(self.descriptor)
        except FileExistsError as exc:
            raise WebShellAcceptanceError(
                "Web Shell diagnostic record publication reuse is forbidden"
            ) from exc
        finally:
            if descriptor >= 0:
                os.close(descriptor)


def diagnostic_tree_sha256(path: Path) -> str:
    """Hash one exact immutable private diagnostic record tree."""

    root, descriptor = _open_private_directory(path, require_empty=False)
    try:
        names = sorted(os.listdir(descriptor))
        if not names or len(names) > MAX_DIAGNOSTIC_FILES:
            raise WebShellAcceptanceError("Web Shell diagnostic inventory is invalid")
        digest = hashlib.sha256(b"branespace.web_shell_diagnostics.v1\0")
        for name in names:
            if not _safe_record_name(name):
                raise WebShellAcceptanceError("Web Shell diagnostic inventory is unsafe")
            raw = _read_record(root / name)
            name_bytes = name.encode("ascii")
            digest.update(len(name_bytes).to_bytes(4, "big"))
            digest.update(name_bytes)
            digest.update(len(raw).to_bytes(8, "big"))
            digest.update(raw)
        return f"sha256:{digest.hexdigest()}"
    finally:
        os.close(descriptor)


def diagnostic_phase_evidence_digests(path: Path) -> dict[str, str]:
    """Reload the exact passed phase evidence records and return their digests."""

    root, descriptor = _open_private_directory(path, require_empty=False)
    try:
        return {
            phase_id: _digest(raw)
            for phase_id, (_value, raw) in _phase_evidence_records(root).items()
        }
    except (CompatibilityLockError, OSError, ValueError) as exc:
        raise WebShellAcceptanceError("Web Shell phase evidence is incomplete") from exc
    finally:
        os.close(descriptor)


def browser_session_summary(path: Path) -> dict[str, object]:
    """Derive the exact multi-session aggregate from retained row evidence."""

    root, descriptor = _open_private_directory(path, require_empty=False)
    try:
        records = _phase_evidence_records(root)
        return browser_session_summary_from_records(
            {phase_id: value for phase_id, (value, _raw) in records.items()}
        )
    finally:
        os.close(descriptor)


def accessibility_signed_review_sessions(
    path: Path,
) -> tuple[Mapping[str, object], Mapping[str, object]]:
    """Reload the exact signed-review sessions retained by the accessibility row."""

    root, descriptor = _open_private_directory(path, require_empty=False)
    try:
        records = _phase_evidence_records(root)
        evidence = records["accessibility"][0]
        sessions = evidence.get("signed_review_sessions")
        if type(sessions) is not list or len(sessions) != 2:
            raise WebShellAcceptanceError(
                "Web Shell signed accessibility session evidence is incomplete"
            )
        first, second = sessions
        if type(first) is not dict or type(second) is not dict:
            raise WebShellAcceptanceError(
                "Web Shell signed accessibility session evidence is invalid"
            )
        return dict(first), dict(second)
    finally:
        os.close(descriptor)


def _phase_evidence_records(
    root: Path,
) -> dict[str, tuple[dict[str, object], bytes]]:
    records: dict[str, tuple[dict[str, object], bytes]] = {}
    try:
        for sequence, phase_id in enumerate(ROW_IDS, start=1):
            raw = _read_record(root / f"{sequence:02d}-{phase_id}-evidence.json")
            value = parse_json_object(raw, label="Web Shell phase evidence")
            if raw != canonical_json_bytes(value):
                raise WebShellAcceptanceError("Web Shell phase evidence is not canonical")
            _validate_diagnostic_record(value)
            if value.get("phase_id") != phase_id:
                raise WebShellAcceptanceError("Web Shell phase evidence order is invalid")
            records[phase_id] = (value, raw)
        return records
    except (CompatibilityLockError, OSError, ValueError) as exc:
        raise WebShellAcceptanceError("Web Shell phase evidence is incomplete") from exc


def _open_empty_private_directory(path: Path) -> tuple[Path, int]:
    root, descriptor = _open_private_directory(path, require_empty=True)
    return root, descriptor


def _open_private_directory(path: Path, *, require_empty: bool) -> tuple[Path, int]:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError("Web Shell diagnostic directory path is invalid")
    try:
        before = path.lstat()
        root = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell diagnostic directory is unavailable") from exc
    if (
        root != path
        or stat.S_ISLNK(before.st_mode)
        or not stat.S_ISDIR(before.st_mode)
        or before.st_uid != os.geteuid()
        or stat.S_IMODE(before.st_mode) != 0o700
    ):
        raise WebShellAcceptanceError("Web Shell diagnostic directory is unsafe")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(root, flags)
        opened = os.fstat(descriptor)
        if _identity(before) != _identity(opened):
            raise WebShellAcceptanceError("Web Shell diagnostic directory changed")
        if require_empty and os.listdir(descriptor):
            raise WebShellAcceptanceError(
                "Web Shell diagnostic directory publication reuse is forbidden"
            )
        return root, descriptor
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        raise


def _read_record(path: Path) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size <= 0
            or before.st_size > MAX_RECORD_BYTES
        ):
            raise WebShellAcceptanceError("Web Shell diagnostic record is unsafe")
        chunks: list[bytes] = []
        remaining = before.st_size
        while remaining:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                raise WebShellAcceptanceError("Web Shell diagnostic record ended early")
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(descriptor)
        named = path.lstat()
        if _stable(before) != _stable(after) or _stable(after) != _stable(named):
            raise WebShellAcceptanceError("Web Shell diagnostic record changed")
        return b"".join(chunks)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell diagnostic record is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _validate_diagnostic_record(value: Mapping[str, object]) -> None:
    if type(value) is not dict or value.get("schema_version") != 1:
        raise WebShellAcceptanceError("Web Shell diagnostic record is invalid")
    if value.get("schema_id") == PHASE_EVIDENCE_SCHEMA_ID:
        validate_phase_evidence(value)
    elif value.get("schema_id") == DIAGNOSTIC_SCHEMA_ID:
        _validate_progress_record(value)
    else:
        raise WebShellAcceptanceError("Web Shell diagnostic record is invalid")
    _reject_diagnostic_disclosure(value)


def _validate_progress_record(value: Mapping[str, object]) -> None:
    common = {"schema_id", "schema_version", "record_kind", "run_id", "recorded_at_utc"}
    kind = value.get("record_kind")
    expected: set[str]
    if kind == "run_started":
        expected = common | {"phase_inventory"}
        if value.get("phase_inventory") != list(ROW_IDS):
            raise WebShellAcceptanceError("Web Shell diagnostic inventory is invalid")
    elif kind == "phase_started":
        expected = common | {"phase_id", "sequence"}
    elif kind == "phase_finished" and value.get("outcome") == "passed":
        expected = common | {
            "phase_id",
            "sequence",
            "outcome",
            "evidence_sha256",
        }
    elif kind == "phase_finished" and value.get("outcome") == "failed":
        expected = common | {
            "phase_id",
            "sequence",
            "outcome",
            "classification",
            "last_completed_phase",
            "failure_tail",
        }
    elif kind in {"preflight_failed", "postflight_failed"}:
        expected = common | {
            "current_phase",
            "last_completed_phase",
            "classification",
            "failure_tail",
        }
        expected_phase = "preflight" if kind == "preflight_failed" else "postflight"
        if value.get("current_phase") != expected_phase:
            raise WebShellAcceptanceError("Web Shell diagnostic failure phase is invalid")
    else:
        raise WebShellAcceptanceError("Web Shell diagnostic record kind is invalid")
    if set(value) != expected or not _valid_digest(value.get("run_id")):
        raise WebShellAcceptanceError("Web Shell diagnostic record fields are invalid")
    phase_id = value.get("phase_id")
    sequence = value.get("sequence")
    if phase_id is not None and (
        phase_id not in ROW_IDS
        or type(sequence) is not int
        or not 0 <= sequence < len(ROW_IDS)
        or ROW_IDS[sequence] != phase_id
    ):
        raise WebShellAcceptanceError("Web Shell diagnostic phase coordinate is invalid")
    if "evidence_sha256" in value and not _valid_digest(value.get("evidence_sha256")):
        raise WebShellAcceptanceError("Web Shell diagnostic evidence digest is invalid")
    if "classification" in value and value.get("classification") not in {
        "timeout",
        "acceptance_failed_closed",
        "unexpected_failure",
    }:
        raise WebShellAcceptanceError("Web Shell diagnostic failure classification is invalid")
    tail = value.get("failure_tail")
    if tail is not None and (
        type(tail) is not list
        or not 1 <= len(tail) <= 4
        or any(type(item) is not str or len(item) > 255 for item in tail)
    ):
        raise WebShellAcceptanceError("Web Shell diagnostic failure tail is invalid")


def _reject_diagnostic_disclosure(value: object) -> None:
    if type(value) is dict:
        for key, child in value.items():
            if (
                type(key) is not str
                or key.endswith(("_path", "_url", "_payload", "_content"))
                or key in {"stdout", "stderr", "secret", "token"}
            ):
                raise WebShellAcceptanceError("Web Shell diagnostic record discloses content")
            _reject_diagnostic_disclosure(child)
    elif type(value) is list:
        for child in value:
            _reject_diagnostic_disclosure(child)
    elif type(value) is str:
        lowered = value.casefold()
        if (
            "\0" in value
            or "\r" in value
            or "\n" in value
            or "://" in value
            or "/users/" in lowered
            or "/private/" in lowered
            or "token=" in lowered
            or "secret=" in lowered
            or len(value) > 1024
        ):
            raise WebShellAcceptanceError("Web Shell diagnostic record discloses content")


def _failure_classification(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, WebShellAcceptanceError):
        return "acceptance_failed_closed"
    return "unexpected_failure"


def _safe_record_name(name: str) -> bool:
    return (
        type(name) is str
        and name.endswith(".json")
        and name == name.strip()
        and name.encode("ascii", errors="ignore").decode("ascii") == name
        and name not in {".", ".."}
        and "/" not in name
        and "\\" not in name
        and not name.startswith(".")
    )


def _valid_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith(_DIGEST_PREFIX)
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _digest(raw: bytes) -> str:
    return f"{_DIGEST_PREFIX}{hashlib.sha256(raw).hexdigest()}"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _identity(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def _stable(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_uid,
        status.st_gid,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


__all__ = (
    "BROWSER_PHASE_IDS",
    "DIAGNOSTIC_SCHEMA_ID",
    "PHASE_EVIDENCE_SCHEMA_ID",
    "WebShellDiagnosticSession",
    "accessibility_signed_review_sessions",
    "browser_session_summary",
    "diagnostic_phase_evidence_digests",
    "diagnostic_tree_sha256",
    "phase_evidence",
)
