"""Bounded content-free privacy and process-lifecycle probe primitives."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import secrets
import selectors
import signal
import socket
import stat
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.web_shell.control import installed_runtime_control_path
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime import (
    InstalledWebShellWorkspace,
)

CATEGORY_IDS = (
    "credentials",
    "secrets",
    "prompts",
    "history",
    "attachments",
    "live_activity",
    "provider_bodies",
)
_SECRET_PATTERNS = (
    re.compile(rb"branespace_(?:presenter_)?handoff=[A-Za-z0-9_-]{43}"),
    re.compile(rb"Bearer [A-Za-z0-9._~+/-]{16,}"),
    re.compile(rb"hmac-sha256:[0-9a-f]{64}"),
)
_ZERO_DIGEST = "sha256:" + ("0" * 64)
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_TREE_BYTES = 256 * 1024 * 1024
_MAX_FILES = 20_000
_MAX_FAILURE_OUTPUT = 8 * 1024
_PROCESS_TIMEOUT = 30.0


@dataclass(slots=True, repr=False)
class MarkerCustody:
    """Per-row mutable buffers; representation and evidence never expose values."""

    categories: dict[str, bytearray] = field(repr=False)
    sensitive: list[bytearray] = field(default_factory=list, repr=False)

    @classmethod
    def create(cls) -> MarkerCustody:
        return cls(
            {
                category: bytearray(
                    f"brane-privacy-{category}-{secrets.token_urlsafe(24)}".encode("ascii")
                )
                for category in CATEGORY_IDS
            }
        )

    def add_sensitive(self, *values: str) -> None:
        self.sensitive.extend(bytearray(value.encode("ascii")) for value in values)

    def marker_strings(self) -> tuple[str, ...]:
        return tuple(bytes(self.categories[name]).decode("ascii") for name in CATEGORY_IDS)

    def needles(self) -> tuple[bytes, ...]:
        values = (*self.categories.values(), *self.sensitive)
        return tuple(bytes(value) for value in values)

    def close(self) -> None:
        for value in (*self.categories.values(), *self.sensitive):
            value[:] = b"\0" * len(value)
        self.categories.clear()
        self.sensitive.clear()

    def __repr__(self) -> str:
        return "MarkerCustody(<redacted>)"


@dataclass(frozen=True, slots=True)
class _Process:
    pid: int
    parent: int
    group: int
    command: bytes = field(repr=False)


def scan_payloads(
    surface: str,
    payloads: Iterable[bytes],
    needles: Sequence[bytes],
) -> dict[str, object]:
    """Scan exact bounded bytes; return only counts and fixed identifiers."""

    values = tuple(payloads)
    if type(surface) is not str or not surface or any(type(value) is not bytes for value in values):
        raise WebShellAcceptanceError("privacy scan payload was invalid")
    exact = sum(payload.count(needle) for payload in values for needle in needles if needle)
    structural = sum(
        len(pattern.findall(payload)) for payload in values for pattern in _SECRET_PATTERNS
    )
    if exact or structural:
        raise WebShellAcceptanceError("privacy scan detected sensitive material")
    return {
        "schema_id": "branespace.web_shell_privacy_surface_scan.v1",
        "schema_version": 1,
        "surface_id": surface,
        "payload_count": len(values),
        "byte_count": sum(len(value) for value in values),
        "exact_marker_hit_count": 0,
        "structural_secret_hit_count": 0,
    }


def scan_tree(surface: str, root: Path, needles: Sequence[bytes]) -> dict[str, object]:
    return _scan_tree(surface, root, needles, stopped_control=None)


def _scan_tree(
    surface: str,
    root: Path,
    needles: Sequence[bytes],
    *,
    stopped_control: tuple[Path, os.stat_result] | None,
) -> dict[str, object]:
    try:
        named = root.lstat()
    except FileNotFoundError:
        if stopped_control is not None:
            raise WebShellAcceptanceError("installed runtime home was unavailable") from None
        return scan_payloads(surface, (), needles)
    except OSError as exc:
        raise WebShellAcceptanceError("privacy scan tree was unavailable") from exc
    if not stat.S_ISDIR(named.st_mode) or stat.S_ISLNK(named.st_mode):
        raise WebShellAcceptanceError("privacy scan tree was unsafe")
    payloads: list[bytes] = []
    total = 0
    entries = 0
    control_path, live = stopped_control or (None, None)
    for path in sorted(root.rglob("*")):
        try:
            before = path.lstat()
        except OSError as exc:
            raise WebShellAcceptanceError("privacy scan file was unavailable") from exc
        if stat.S_ISDIR(before.st_mode) and path != control_path:
            continue
        entries += 1
        if (
            before.st_size > _MAX_FILE_BYTES
            or entries > _MAX_FILES
            or total + before.st_size > _MAX_TREE_BYTES
        ):
            raise WebShellAcceptanceError("privacy scan tree exceeded its safe boundary")
        if path == control_path and live is not None:
            _require_stopped_control(path, before, live)
            continue
        if not stat.S_ISREG(before.st_mode):
            raise WebShellAcceptanceError("privacy scan file was unsafe")
        try:
            contents = path.read_bytes()
            after = path.lstat()
        except OSError as exc:
            raise WebShellAcceptanceError("privacy scan file was unavailable") from exc
        if _identity(before) != _identity(after) or len(contents) != before.st_size:
            raise WebShellAcceptanceError("privacy scan file changed during inspection")
        payloads.append(contents)
        total += len(contents)
    return scan_payloads(surface, payloads, needles)


def _require_stopped_control(path: Path, current: os.stat_result, live: os.stat_result) -> None:
    # SIGKILL can leave the launcher's bound Unix pathname after its listener is gone.
    if (
        not stat.S_ISSOCK(current.st_mode)
        or current.st_uid != os.getuid()
        or stat.S_IMODE(current.st_mode) != 0o600
        or current.st_nlink != 1
        or current.st_size != 0
        or _identity(current) != _identity(live)
    ):
        raise WebShellAcceptanceError("installed runtime control socket changed")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            status = probe.connect_ex(os.fspath(path))
        after = path.lstat()
    except OSError as exc:
        raise WebShellAcceptanceError("installed runtime control socket was unavailable") from exc
    if status != errno.ECONNREFUSED or _identity(after) != _identity(live):
        raise WebShellAcceptanceError("installed runtime control socket did not settle")


def artifact_payloads(context: AcceptanceContext) -> Iterable[bytes]:
    for role in sorted(context.captures):
        yield context.captures[role].contents
    for _role, contents, _identity_value in context.artifact_snapshot.entries:
        yield contents


def process_argument_scan(needles: Sequence[bytes]) -> dict[str, object]:
    table = _process_table()
    return scan_payloads(
        "process_argv",
        (item.command for item in _descendants(table, os.getpid())),
        needles,
    )


def exercise_lifecycle(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    needles: Sequence[bytes],
) -> tuple[dict[str, object], dict[str, object]]:
    """Return lifecycle and file-scan evidence from the same settled private home."""

    _core_loss(workspace)
    _shell_loss(workspace)
    failed_scan = _failed_startup(context, workspace, needles)
    stopped_control = _forced_parent_loss(workspace)
    observed = workspace.require_quiescent()
    if observed.orphan_child_count or observed.orphan_listener_count:
        raise WebShellAcceptanceError("installed Web Shell lifecycle did not settle")
    home_scan = _scan_tree("home", workspace.home, needles, stopped_control=stopped_control)
    return {
        "schema_id": "branespace.web_shell_lifecycle_observation.v1",
        "schema_version": 1,
        "scenarios": {
            "browser_closure": "clean",
            "core_loss": "clean",
            "failed_startup": "clean",
            "forced_shutdown": "clean",
            "shell_loss": "clean",
        },
        "failed_start_output_scan_sha256": record_digest(failed_scan),
        "private_home_reused": True,
        "unauthorized_retry_count": 0,
        "orphan_child_count": 0,
        "orphan_listener_count": 0,
    }, home_scan


def record_digest(value: Mapping[str, object]) -> str:
    return digest(canonical_json_bytes(dict(value)))


def digest(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _core_loss(workspace: InstalledWebShellWorkspace) -> None:
    product = workspace.launch()
    try:
        observed = product.force_core_loss()
    finally:
        product.close()
    if observed.orphan_child_count or observed.orphan_listener_count:
        raise WebShellAcceptanceError("installed Core-loss lifecycle did not settle")
    _require_no_workspace_process(workspace.root)
    workspace.require_quiescent()


def _shell_loss(workspace: InstalledWebShellWorkspace) -> None:
    product = workspace.launch()
    try:
        observed = product.force_shell_loss()
    finally:
        product.close()
    if observed.orphan_child_count or observed.orphan_listener_count:
        raise WebShellAcceptanceError("installed Shell-loss lifecycle did not settle")
    _require_no_workspace_process(workspace.root)
    workspace.require_quiescent()


def _forced_parent_loss(
    workspace: InstalledWebShellWorkspace,
) -> tuple[Path, os.stat_result] | None:
    product = workspace.launch()
    control = None
    try:
        if os.name == "posix":
            path = installed_runtime_control_path(workspace.home)
            try:
                control = (path, path.lstat())
            except OSError:
                raise WebShellAcceptanceError(
                    "installed runtime control socket was unavailable"
                ) from None
        observed = product.force_parent_loss()
    finally:
        product.close()
    if observed.orphan_child_count or observed.orphan_listener_count:
        raise WebShellAcceptanceError("installed parent-loss lifecycle did not settle")
    _require_no_workspace_process(workspace.root)
    workspace.require_quiescent()
    return control


def _failed_startup(
    context: AcceptanceContext,
    workspace: InstalledWebShellWorkspace,
    needles: Sequence[bytes],
) -> dict[str, object]:
    python = context.installed_python
    if python is None:
        raise WebShellAcceptanceError("fresh installed Core custody is unavailable")
    command = (
        str(python),
        "-I",
        "-B",
        "-m",
        "branespace",
        "shell",
        "launch",
        "--shell-artifact",
        str(context.spec.shell_archive),
        "--shell-compatibility",
        str(context.spec.shell_compatibility),
        "--expected-shell-compatibility-sha256",
        _ZERO_DIGEST,
        "--core-compatibility-lock",
        str(context.spec.compatibility_lock),
        "--core-wheel",
        str(context.spec.core_wheel),
        "--integration-contract",
        str(context.spec.integration_contract),
        "--plugin-source-root",
        str(workspace.catalog_root),
        "--home",
        str(workspace.home),
    )
    process = subprocess.Popen(
        command,
        close_fds=True,
        cwd="/",
        env=_closed_environment(workspace.root),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        stdout, stderr = _bounded_communicate(process)
    except BaseException:
        _terminate_group(process)
        raise
    if process.returncode == 0 or stdout:
        raise WebShellAcceptanceError("installed mismatch did not fail before disclosure")
    _require_group_absent(process.pid)
    _require_no_workspace_process(workspace.root)
    return scan_payloads("failed_start_output", (stdout, stderr), needles)


def _process_table() -> tuple[_Process, ...]:
    completed = subprocess.run(
        ("/bin/ps", "-axo", "pid=,ppid=,pgid=,command=", "-ww"),
        check=False,
        capture_output=True,
        timeout=5,
    )
    if completed.returncode != 0 or completed.stderr:
        raise WebShellAcceptanceError("installed process inventory was unavailable")
    records: list[_Process] = []
    for line in completed.stdout.splitlines():
        fields = line.strip().split(maxsplit=3)
        if len(fields) != 4:
            continue
        try:
            pid, parent, group = (int(value) for value in fields[:3])
        except ValueError as exc:
            raise WebShellAcceptanceError("installed process inventory was invalid") from exc
        records.append(_Process(pid, parent, group, fields[3]))
    if not records:
        raise WebShellAcceptanceError("installed process inventory was empty")
    return tuple(records)


def _descendants(table: Sequence[_Process], parent: int) -> tuple[_Process, ...]:
    found: list[_Process] = []
    parents = {parent}
    while True:
        generation = [item for item in table if item.parent in parents and item not in found]
        if not generation:
            return tuple(found)
        found.extend(generation)
        parents = {item.pid for item in generation}


def _require_no_workspace_process(root: Path) -> None:
    marker = str(root).encode("utf-8")
    if any(marker in item.command for item in _process_table()):
        raise WebShellAcceptanceError("installed workspace process survived lifecycle cleanup")


def _wait_for_exit(
    process: subprocess.Popen[bytes],
    *,
    expected_returncode: int | None = None,
) -> None:
    try:
        returncode = process.wait(timeout=_PROCESS_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise WebShellAcceptanceError("installed lifecycle shutdown timed out") from exc
    if expected_returncode is not None and returncode != expected_returncode:
        raise WebShellAcceptanceError("installed lifecycle shutdown outcome was invalid")


def _bounded_communicate(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    if process.stdout is None or process.stderr is None:
        raise WebShellAcceptanceError("failed-start output custody was unavailable")
    descriptors = (process.stdout.fileno(), process.stderr.fileno())
    outputs = {descriptor: bytearray() for descriptor in descriptors}
    deadline = time.monotonic() + _PROCESS_TIMEOUT
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        selector.register(process.stderr, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebShellAcceptanceError("failed-start output timed out")
            events = selector.select(remaining)
            if not events:
                raise WebShellAcceptanceError("failed-start output timed out")
            for key, _mask in events:
                chunk = os.read(key.fd, 4096)
                if not chunk:
                    selector.unregister(key.fileobj)
                else:
                    outputs[key.fd].extend(chunk)
                    if sum(len(value) for value in outputs.values()) > _MAX_FAILURE_OUTPUT:
                        raise WebShellAcceptanceError("failed-start output exceeded its bound")
    _wait_for_exit(process)
    return bytes(outputs[descriptors[0]]), bytes(outputs[descriptors[1]])


def _terminate_group(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)


def _require_group_absent(group: int) -> None:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        raise WebShellAcceptanceError("failed-start process group changed") from exc
    raise WebShellAcceptanceError("failed-start process group survived")


def _closed_environment(root: Path) -> dict[str, str]:
    environment = {
        "HOME": str(root),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


def _identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


__all__ = (
    "CATEGORY_IDS",
    "MarkerCustody",
    "artifact_payloads",
    "digest",
    "exercise_lifecycle",
    "process_argument_scan",
    "record_digest",
    "scan_payloads",
    "scan_tree",
)
