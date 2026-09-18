"""Command-line input and private publication for the accessibility probe."""

from __future__ import annotations

import argparse
import os
import secrets
import stat
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Protocol

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    parse_json_object,
    read_regular_file,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.publication import publish_file_no_replace
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    validate_probe_evidence_bytes,
)
from tools.web_shell_browser_support.web_shell_browser import WebShellBrowserError


class ProbeRunner(Protocol):
    def __call__(
        self,
        *,
        trusted_url: str,
        coordinates: Mapping[str, str],
        motion_mode: str,
    ) -> bytes: ...


def publish_probe_evidence(path: Path, raw: bytes) -> Path:
    """Publish one private canonical record atomically without replacement."""

    validate_probe_evidence_bytes(raw)
    if not path.is_absolute() or path.name in {"", ".", ".."}:
        raise WebShellAcceptanceError("Web Shell accessibility probe output is invalid")
    try:
        parent = path.parent.resolve(strict=True)
        status = parent.lstat()
    except OSError as exc:
        raise WebShellAcceptanceError(
            "Web Shell accessibility probe output parent is unavailable"
        ) from exc
    if (
        parent != path.parent
        or not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
        or path.exists()
        or path.is_symlink()
    ):
        raise WebShellAcceptanceError("Web Shell accessibility probe output is unsafe")
    stage = parent / f".{path.name}.stage-{secrets.token_hex(12)}"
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
                    "Web Shell accessibility probe publication made no progress"
                )
            offset += written
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        publish_file_no_replace(stage, path)
        return path
    except (OSError, ReleaseValidationError) as exc:
        raise WebShellAcceptanceError("Web Shell accessibility probe publication failed") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        with suppress(OSError):
            stage.unlink(missing_ok=True)


def run_probe_cli(
    argv: Sequence[str] | None,
    *,
    probe_runner: ProbeRunner,
    motion_modes: Sequence[str],
    maximum_trusted_url_bytes: int,
) -> int:
    args = _parse_args(argv, motion_modes=motion_modes)
    try:
        coordinate_raw = read_regular_file(
            args.coordinates,
            label="Web Shell accessibility coordinates",
        )
        coordinates = parse_json_object(
            coordinate_raw,
            label="Web Shell accessibility coordinates",
        )
        if coordinate_raw != canonical_json_bytes(coordinates):
            raise WebShellAcceptanceError("Web Shell accessibility coordinates are not canonical")
        raw = probe_runner(
            trusted_url=_read_trusted_url(maximum_bytes=maximum_trusted_url_bytes),
            coordinates=coordinates,
            motion_mode=args.motion_mode,
        )
        publish_probe_evidence(args.output, raw)
    except CompatibilityLockError, WebShellAcceptanceError, WebShellBrowserError:
        print("Web Shell accessibility probe failed closed.", file=sys.stderr)
        return 2
    print("Web Shell accessibility probe evidence written.")
    return 0


def _read_trusted_url(*, maximum_bytes: int) -> str:
    raw = sys.stdin.buffer.readline(maximum_bytes + 1)
    remainder = sys.stdin.buffer.read(1)
    if not raw.endswith(b"\n") or remainder or len(raw) > maximum_bytes:
        raise WebShellAcceptanceError("Web Shell accessibility trusted launch is invalid")
    try:
        return raw[:-1].decode("ascii")
    except UnicodeDecodeError as exc:
        raise WebShellAcceptanceError("Web Shell accessibility trusted launch is invalid") from exc


def _parse_args(
    argv: Sequence[str] | None,
    *,
    motion_modes: Sequence[str],
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the fixed Safari accessibility probe. Read the one-use trusted "
            "launch URL as one ASCII line from stdin; it is never retained."
        )
    )
    parser.add_argument("--motion-mode", required=True, choices=motion_modes)
    parser.add_argument("--coordinates", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    return parser.parse_args(argv)


__all__ = ("ProbeRunner", "publish_probe_evidence", "run_probe_cli")
