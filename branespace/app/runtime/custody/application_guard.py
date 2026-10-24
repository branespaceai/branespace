"""Bounded installer client for the existing native application-file guard.

The owning updater authenticates and stages the helper outside the application,
settles its consumers, and retains their runtime/storage custody. This client
adds no release trust or consumer authority. Completion settles only application
files; the updater must separately confirm each private registration and restart.
Lost replies preserve the native pending hold and never trigger a command retry.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import select
import stat
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from branespace.app.runtime.desktop.files import DesktopServiceError, directory


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class ApplicationUpdateIntent:
    application: Path
    owner: str
    update_id: str
    previous_sha256: str
    candidate_sha256: str
    registrations_sha256: str

    def __post_init__(self):
        try:
            valid = (
                isinstance(self.application, Path)
                and self.application.is_absolute()
                and (
                    (sys.platform == "darwin" and self.application.name.endswith(".app"))
                    or (sys.platform == "linux" and bool(self.application.name))
                )
                # A controller may return after package removal but before
                # replacement. Exact native resume must still retain the hold.
                and self.application.parent.resolve(strict=True) == self.application.parent
                and self.application.resolve(strict=False) == self.application
                and not any(ord(character) < 32 for character in str(self.application))
                and self.owner
                in (
                    ("direct", "homebrew") if sys.platform == "darwin" else ("direct", "apt", "dnf")
                )
                and type(self.update_id) is str
                and str(UUID(self.update_id)) == self.update_id
                # Native package reinstall still owns a real file transaction.
                # Direct exchange recovery distinguishes its two bundle digests.
                and (self.package_owned or self.previous_sha256 != self.candidate_sha256)
                and all(
                    type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)
                    for value in (
                        self.previous_sha256,
                        self.candidate_sha256,
                        self.registrations_sha256,
                    )
                )
                and len(_canonical(self.payload())) <= 4096
            )
        except OSError, ValueError, TypeError:
            valid = False
        if not valid:
            raise DesktopServiceError("invalid_application_update")

    @property
    def package_owned(self) -> bool:
        return self.owner in {"homebrew", "apt", "dnf"}

    def payload(self):
        return {
            "schema": "branespace.application_update_intent.v1",
            "application": str(self.application),
            "owner": self.owner,
            "update_id": self.update_id,
            "previous_sha256": self.previous_sha256,
            "candidate_sha256": self.candidate_sha256,
            "registrations_sha256": self.registrations_sha256,
        }

    @property
    def selection_digest(self):
        return hashlib.sha256(_canonical(self.payload())).hexdigest()


class NativeApplicationGuard:
    """One process/attempt, with explicit readback via a new resume client.

    The helper is an already authenticated copy of the native command, named
    BranespacePackageGuard, in the updater's private staging directory. Its native
    entry independently checks that image and retains the OS file locks. Neither
    its exit nor a closed pipe alone establishes application completion.
    """

    def __init__(self, helper: Path, intent: ApplicationUpdateIntent, *, mode="begin", timeout=120):
        if (
            type(intent) is not ApplicationUpdateIntent
            or mode not in ("begin", "resume")
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
        ):
            raise DesktopServiceError("invalid_application_update")
        self.helper, self.intent = helper, intent
        self.mode, self.timeout = mode, timeout
        self.state = "new"
        self._process = None
        self._owner = (os.getpid(), threading.get_ident())
        self._completion_sent = False

    def _require_owner(self):
        if self._owner != (os.getpid(), threading.get_ident()):
            raise DesktopServiceError("application_guard_unavailable")

    def _validate_helper(self):
        if (
            sys.platform not in ("darwin", "linux")
            or os.getuid() == 0
            or os.getuid() != os.geteuid()
            or os.getgid() != os.getegid()
            or not isinstance(self.helper, Path)
            or not self.helper.is_absolute()
            or self.helper.resolve(strict=True) != self.helper
            or self.helper.name != "BranespacePackageGuard"
            or self.helper.is_relative_to(self.intent.application)
        ):
            raise DesktopServiceError("invalid_application_guard")
        directory(self.helper.parent, private=True)
        info = self.helper.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o500
            or info.st_nlink != 1
        ):
            raise DesktopServiceError("invalid_application_guard")

    def _remaining(self, deadline):
        value = deadline - time.monotonic()
        if value <= 0:
            raise DesktopServiceError("application_guard_unconfirmed")
        return value

    def _write(self, raw, deadline):
        descriptor = self._process.stdin.fileno()
        while raw:
            if not select.select([], [descriptor], [], self._remaining(deadline))[1]:
                raise DesktopServiceError("application_guard_unconfirmed")
            try:
                count = os.write(descriptor, raw)
            except BlockingIOError:
                continue
            if not count:
                raise DesktopServiceError("application_guard_unconfirmed")
            raw = raw[count:]

    def _read_result(self, deadline):
        descriptor = self._process.stdout.fileno()
        raw = bytearray()
        while b"\n" not in raw:
            if not select.select([descriptor], [], [], self._remaining(deadline))[0]:
                raise DesktopServiceError("application_guard_unconfirmed")
            try:
                chunk = os.read(descriptor, 4097 - len(raw))
            except BlockingIOError:
                continue
            if not chunk or len(raw) + len(chunk) > 4096:
                raise DesktopServiceError("application_guard_unconfirmed")
            raw.extend(chunk)
        value = json.loads(raw)
        if (
            type(value) is not dict
            or _canonical(value) + b"\n" != raw
            or set(value) != {"schema", "update_id", "state", "resumed"}
            or value["schema"] != "branespace.application_guard_result.v1"
            or value["update_id"] != self.intent.update_id
            or type(value["state"]) is not str
            or type(value["resumed"]) is not bool
            or value["resumed"] != (self.mode == "resume")
        ):
            raise DesktopServiceError("application_guard_unconfirmed")
        return value["state"]

    def _confirmed_exit(self, deadline):
        if self._process.wait(timeout=self._remaining(deadline)) != 0:
            raise DesktopServiceError("application_guard_unconfirmed")
        if os.read(self._process.stdout.fileno(), 1):
            raise DesktopServiceError("application_guard_unconfirmed")

    def __enter__(self):
        self._require_owner()
        if self.state != "new":
            raise DesktopServiceError("application_guard_unavailable")
        try:
            self._validate_helper()
            raw = _canonical(
                self.intent.payload()
                | {"schema": "branespace.application_guard_request.v1", "mode": self.mode}
            )
            if len(raw) > 4096:
                raise DesktopServiceError("invalid_application_update")
            self._process = subprocess.Popen(
                [str(self.helper), "--branespace-application-guard", str(len(raw))],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                close_fds=True,
                cwd="/",
                env={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
            )
            for stream in (self._process.stdin, self._process.stdout):
                os.set_blocking(stream.fileno(), False)
            deadline = time.monotonic() + self.timeout
            self._write(raw, deadline)
            state = self._read_result(deadline)
            if state == "completed" and self.mode == "resume":
                self._confirmed_exit(deadline)
            elif state != "held" or self._process.poll() is not None:
                raise DesktopServiceError("application_guard_unconfirmed")
            self.state = state
            return self
        except BaseException as error:
            self._unconfirmed()
            if isinstance(error, (OSError, ValueError, subprocess.TimeoutExpired)):
                raise DesktopServiceError("application_guard_unconfirmed") from error
            raise

    def _command(self, operation):
        self._require_owner()
        if (
            self.state not in ("held", "candidate_bytes_verified")
            or self._process is None
            or self._process.poll() is not None
            or self._completion_sent
        ):
            raise DesktopServiceError("application_guard_unavailable")
        if operation == "complete_update":
            if self.state != "candidate_bytes_verified":
                raise DesktopServiceError("application_candidate_unverified")
            self._completion_sent = True
        raw = _canonical(
            {
                "schema": "branespace.application_guard_command.v1",
                "operation": operation,
                "update_id": self.intent.update_id,
            }
        )
        try:
            deadline = time.monotonic() + self.timeout
            self._write(len(raw).to_bytes(4, "big") + raw, deadline)
            state = self._read_result(deadline)
            expected = "completed" if operation == "complete_update" else "candidate_bytes_verified"
            if state != expected:
                raise DesktopServiceError("application_candidate_unverified")
            if state == "completed":
                self._confirmed_exit(deadline)
            self.state = state
        except BaseException as error:
            self._unconfirmed()
            if isinstance(error, (OSError, ValueError, subprocess.TimeoutExpired)):
                raise DesktopServiceError("application_guard_unconfirmed") from error
            raise

    def verify_candidate(self):
        """Check the exact installed bytes while the pending guard remains held."""
        self._command("verify_candidate")

    def complete(self):
        """Release application custody once, after the owner settles all consumers."""
        self._command("complete_update")

    def require_completed(self):
        """Recheck the exact native receipt and installed bytes without replay."""
        self._require_owner()
        if self.state != "completed":
            raise DesktopServiceError("application_guard_unconfirmed")
        with NativeApplicationGuard(
            self.helper, self.intent, mode="resume", timeout=self.timeout
        ) as observed:
            if observed.state != "completed":
                raise DesktopServiceError("application_guard_unconfirmed")

    def _unconfirmed(self):
        self.state = "unconfirmed"
        self.close()

    def close(self):
        """Drop process custody, preserving any pending native update intent."""
        self._require_owner()
        process, self._process = self._process, None
        if process is not None:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            finally:
                with suppress(OSError):
                    process.stdout.close()
        if self.state not in ("completed", "unconfirmed"):
            self.state = "closed"

    def __exit__(self, *_):
        self.close()


def windows_package_request(raw, update_id):
    from .registrations import _package_owner_records

    if type(raw) is not bytes or not 0 < len(raw) <= 64 * 1024:
        raise DesktopServiceError("invalid_application_update")
    fields = raw.split(b"\n", 6)
    if (
        len(fields) != 7
        or fields[0] != b"branespace.windows_package_preparation.v1"
        or type(update_id) is not str
        or str(UUID(update_id)) != update_id
        or fields[1] != update_id.encode("ascii")
        or any(re.fullmatch(rb"[0-9a-f]{64}", field) is None for field in fields[2:5])
        or not fields[5]
        or any(byte < 32 or byte == 127 for byte in fields[5])
    ):
        raise DesktopServiceError("invalid_application_update")
    installed = Path(fields[5].decode("utf-8"))
    if not installed.is_absolute() or installed == installed.parent or ".." in installed.parts:
        raise DesktopServiceError("invalid_app_bundle")
    anchor, records = _package_owner_records(fields[6])
    # The common prefix binds the full native inventory and authenticated
    # candidate archive; each account's reply additionally binds its own records.
    selection_digest = hashlib.sha256(b"\n".join(fields[:6]) + b"\n").hexdigest()
    return anchor, installed, records, fields[4].decode("ascii"), selection_digest


def windows_retirement_prefix(raw: bytes, application: Path) -> tuple[str, str]:
    """Validate the closed removal purpose before requesting its native proof.

    The digest is an identity, not authority. The protected native reservation
    must remain held while registration retirement changes private/native state.
    """
    if type(raw) is not bytes or not 0 < len(raw) < 8192:
        raise DesktopServiceError("invalid_application_retirement")
    fields = raw.split(b"\n")
    try:
        operation = fields[1].decode("ascii") if len(fields) == 5 else ""
        canonical_id = str(UUID(operation)) == operation
    except ValueError, UnicodeError:
        canonical_id = False
    if (
        not canonical_id
        or fields[0] != b"branespace.windows_package_retirement.v1"
        or re.fullmatch(rb"[0-9a-f]{64}", fields[2]) is None
        or not isinstance(application, Path)
        or not application.is_absolute()
        or application == application.parent
        or ".." in application.parts
        or fields[3] != str(application).encode("utf-8")
        or not 0 < len(fields[3]) < 4096
        or any(byte < 32 or byte == 127 for byte in fields[3])
        or fields[4] != b""
    ):
        raise DesktopServiceError("invalid_application_retirement")
    return operation, hashlib.sha256(raw).hexdigest()


def windows_retirement_request(raw, operation, application):
    """Closed installer request; private homes are resolved only by their owner."""
    from .registrations import _package_owner_records

    if type(raw) is not bytes or not 0 < len(raw) <= 64 * 1024:
        raise DesktopServiceError("invalid_application_retirement")
    fields = raw.split(b"\n", 4)
    if len(fields) != 5:
        raise DesktopServiceError("invalid_application_retirement")
    prefix = b"\n".join(fields[:4]) + b"\n"
    expected, selection = windows_retirement_prefix(prefix, application)
    if type(operation) is not str or operation != expected:
        raise DesktopServiceError("invalid_application_retirement")
    anchor, records = _package_owner_records(fields[4])
    if not 1 <= len(records) <= 64:
        raise DesktopServiceError("invalid_application_retirement")
    return anchor, records, prefix, selection


def _owner_request(raw, *, repair=False):
    from .registrations import _package_owner_records

    header, separator, body = raw.partition(b"\n")
    expected = (
        b"branespace.package_owner_repair.v1" if repair else b"branespace.package_owner_update.v1"
    )
    if not separator or header != expected:
        raise DesktopServiceError("invalid_application_update")
    encoded, separator, body = body.partition(b"\n")
    if not separator or len(encoded) > 4096:
        raise DesktopServiceError("invalid_application_update")
    value = json.loads(encoded)
    if type(value) is not dict or value.pop("schema") != "branespace.application_update_intent.v1":
        raise DesktopServiceError("invalid_application_update")
    value["application"] = Path(value["application"])
    intent = ApplicationUpdateIntent(**value)
    if not intent.package_owned or _canonical(intent.payload()) != encoded:
        raise DesktopServiceError("invalid_application_update")
    lines = body.split(b"\n")
    if lines[-1] or (len(lines) - 1) % 7 or not 1 <= (len(lines) - 1) // 7 <= 4096:
        raise DesktopServiceError("invalid_update_registration")
    records = tuple(
        b"\n".join(lines[index : index + 7]) + b"\n" for index in range(0, len(lines) - 1, 7)
    )
    uid = str(os.getuid()).encode("ascii")
    own = b"".join(record for record in records if record.split(b"\n", 2)[1:2] == [uid])
    anchor, _ = _package_owner_records(own)
    return anchor, intent, records


def _windows_owner_io(source, destination):
    def frame(limit):
        def receive(size):
            value = bytearray()
            while len(value) < size:
                chunk = source.read(size - len(value))
                if not chunk:
                    raise DesktopServiceError("update_incomplete")
                value.extend(chunk)
            return bytes(value)

        length = int.from_bytes(receive(4), "big")
        if not 0 < length <= limit:
            raise DesktopServiceError("invalid_application_update")
        return receive(length)

    def reply(state, digest):
        body = state.encode("ascii") + b"\n" + digest + b"\n"
        destination.write(len(body).to_bytes(4, "big") + body)
        destination.flush()

    return frame, reply


def _record_windows_owner_failure(attempt, phase, error):
    """Retain private source locations without exception messages or request data."""
    import traceback
    from uuid import uuid4

    from branespace.app.runtime.desktop.files import json_bytes, write_bytes

    # Diagnostic failure cannot replace the original failure or imply completion.
    with suppress(Exception):
        frames = traceback.extract_tb(error.__traceback__, limit=-8)
        write_bytes(
            attempt / f"failure-{uuid4()}.json",
            json_bytes(
                {
                    "schema": "branespace.windows_owner_failure.v1",
                    "phase": phase,
                    "exception": type(error).__name__,
                    "frames": [
                        {"file": Path(frame.filename).name, "line": frame.lineno}
                        for frame in frames
                    ],
                }
            ),
        )
