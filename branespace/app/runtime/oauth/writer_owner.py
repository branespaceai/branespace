"""Cooperative host ownership for local recovery; the journal remains mutation authority."""

import os
import stat
import time

from branespace.bootstrap.home.paths import ensure_home
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


class OAuthWriterBusy(RuntimeError):
    def __init__(self):
        super().__init__("oauth_writer_busy")


class OAuthWriterUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_writer_unavailable")


class OAuthWriterOwner:
    """No PID, credential or durable state is kept in this empty, never-unlinked lock file."""

    def __init__(self, *, home, authorization_id, wait_seconds=0):
        identity(authorization_id)
        if type(wait_seconds) not in (int, float) or not 0 <= wait_seconds <= 5:
            raise OAuthWriterUnavailable
        self._descriptor = None
        self._windows_context = self._windows_directory = self._windows_identity = None
        self._path = ensure_home(home) / "config" / f"oauth-writer.{authorization_id}.lock"
        if os.name == "nt":
            self._acquire_windows(wait_seconds)
            return
        try:
            import fcntl
        except ImportError:
            raise OAuthWriterUnavailable from None
        try:
            self._descriptor = os.open(
                self._path,
                os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
            )
            self.require_current()
            deadline = time.monotonic() + wait_seconds
            while True:
                try:
                    fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OAuthWriterBusy from None
                    time.sleep(min(remaining, 0.01))
            self.require_current()
        except BaseException:
            self.close()
            raise

    def require_current(self):
        if self._windows_context is not None:
            self._require_windows_current()
            return
        if self._descriptor is None:
            raise OAuthWriterUnavailable
        actual, named = os.fstat(self._descriptor), self._path.lstat()
        if (
            not stat.S_ISREG(actual.st_mode)
            or stat.S_IMODE(actual.st_mode) != 0o600
            or actual.st_uid != os.getuid()
            or actual.st_nlink != 1
            or actual.st_size != 0
            or (actual.st_dev, actual.st_ino) != (named.st_dev, named.st_ino)
        ):
            raise OAuthWriterUnavailable

    def _acquire_windows(self, wait_seconds):
        from branespace.bootstrap.windows.custody import (
            WindowsBootstrapBusyError,
            locked_directory,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        deadline = time.monotonic() + wait_seconds
        try:
            while True:
                context = locked_directory(
                    self._path.parent, filename=self._path.name, exclusive=True, create=True
                )
                try:
                    directory = context.__enter__()
                    break
                except WindowsBootstrapBusyError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OAuthWriterBusy from None
                    time.sleep(min(remaining, 0.01))
            self._windows_context, self._windows_directory = context, directory
            self._require_windows_current()
        except OSError, CoreStorageUnavailable:
            self.close()
            raise OAuthWriterUnavailable from None
        except BaseException:
            self.close()
            raise

    def _require_windows_current(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        try:
            directory = self._windows_directory
            directory.require()
            api = directory.api
            # Retained ancestors and the lock deny rename/delete sharing. The
            # byte-range lock belongs to this process, not an expiring lease.
            with api.opened(
                directory.handle, self._path.name, directory=False, writable=True
            ) as named:
                facts = api.facts(named)
                api.no_named_streams(named, facts)
                if (
                    facts.directory
                    or facts.size != 0
                    or api.security.inspect(named) != "mutable"
                    or self._windows_identity is not None
                    and facts.identity != self._windows_identity
                ):
                    raise OAuthWriterUnavailable
                self._windows_identity = facts.identity
        except OSError, CoreStorageUnavailable:
            raise OAuthWriterUnavailable from None

    def close(self):
        context, self._windows_context = self._windows_context, None
        self._windows_directory = self._windows_identity = None
        if context is not None:
            context.__exit__(None, None, None)
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is not None:
            os.close(descriptor)

    def __repr__(self):
        return "<private OAuth host owner>"

    def __reduce_ex__(self, protocol):
        raise TypeError("oauth_writer_owner_is_private")

    def __copy__(self):
        raise TypeError("oauth_writer_owner_is_private")

    def __deepcopy__(self, memo):
        raise TypeError("oauth_writer_owner_is_private")


class StoppedToolOwnerUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_tool_owner_recovery_unavailable")


def _macos_process_birth(pid):
    """Read PID birth metadata, never process arguments or environment."""
    import ctypes
    import errno
    import sys

    if sys.platform != "darwin" or type(pid) is not int or pid <= 1:
        raise StoppedToolOwnerUnavailable

    class BsdInfo(ctypes.Structure):
        _fields_ = (
            [
                (name, ctypes.c_uint32)
                for name in (
                    "flags",
                    "status",
                    "xstatus",
                    "pid",
                    "ppid",
                    "uid",
                    "gid",
                    "ruid",
                    "rgid",
                    "svuid",
                    "svgid",
                    "reserved",
                )
            ]
            + [("comm", ctypes.c_char * 16), ("name", ctypes.c_char * 32)]
            + [
                (name, ctypes.c_uint32)
                for name in (
                    "nfiles",
                    "pgid",
                    "pjobc",
                    "tty",
                    "tty_group",
                )
            ]
            + [
                ("nice", ctypes.c_int32),
                ("seconds", ctypes.c_uint64),
                ("microseconds", ctypes.c_uint64),
            ]
        )

    library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    library.proc_pidinfo.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    library.proc_pidinfo.restype = ctypes.c_int
    value = BsdInfo()
    size = library.proc_pidinfo(pid, 3, 0, ctypes.byref(value), ctypes.sizeof(value))
    if size == 0 and ctypes.get_errno() == errno.ESRCH:
        return None
    if size != ctypes.sizeof(value) or value.pid != pid or value.uid != os.getuid():
        raise StoppedToolOwnerUnavailable
    return (value.pid, value.ppid, value.seconds, value.microseconds)


def _owner_process_output(arguments):
    import subprocess

    result = subprocess.run(arguments, capture_output=True, timeout=3, check=False)
    if result.returncode not in (0, 1) or result.stderr or len(result.stdout) > 1_048_576:
        raise StoppedToolOwnerUnavailable
    return result.stdout.decode("utf-8", errors="strict")


def _core_listener_pids(port):
    value = _owner_process_output(
        [
            "/usr/sbin/lsof",
            "-nP",
            "-t",
            f"-iTCP:{port}",
            "-sTCP:LISTEN",
        ]
    )
    return frozenset(int(item) for item in value.splitlines())


def _core_descendants(pid):
    rows = _owner_process_output(["/bin/ps", "-axo", "pid=,ppid="])
    parents = {int(p): int(parent) for p, parent in (row.split() for row in rows.splitlines())}
    result = set()
    while new := {p for p, parent in parents.items() if parent in result | {pid}} - result:
        result.update(new)
    return {p: birth for p in result if (birth := _macos_process_birth(p)) is not None}


class _StoppedToolOwnerWitness:
    """One live-captured owner; not serializable and not remote-outcome evidence."""

    def __init__(self, *, home, owner_pid, core_port, runtime_generation, dispatched_at):
        import http.client
        import json
        from threading import get_ident

        from branespace.bootstrap.storage.runtime import RUNTIME_LOCK_FILENAME
        from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            identity,
        )

        identity(runtime_generation)
        self._thread = get_ident()
        if type(core_port) is not int or not 1 <= core_port <= 65535:
            raise StoppedToolOwnerUnavailable
        self.birth = _macos_process_birth(owner_pid)
        if self.birth is None or _core_listener_pids(core_port) != {owner_pid}:
            raise StoppedToolOwnerUnavailable
        self._home = home
        directory = (home / "config").lstat()
        guard = home / "config" / RUNTIME_LOCK_FILENAME
        status = guard.lstat()
        dispatch_seconds = int(tool_timestamp(dispatched_at).timestamp())
        if (
            not stat.S_ISDIR(directory.st_mode)
            or stat.S_IMODE(directory.st_mode) != 0o700
            or directory.st_uid != os.getuid()
            or not stat.S_ISREG(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
            or status.st_uid != os.getuid()
            # macOS exposes birth time in seconds. Reject equality too: a
            # whole-second dispatch cannot order births within that second.
            or getattr(status, "st_birthtime", float("inf")) >= dispatch_seconds
        ):
            raise StoppedToolOwnerUnavailable
        self._guard, self._guard_identity = guard, (status.st_dev, status.st_ino)
        self._directory_identity = directory.st_dev, directory.st_ino
        holders = _owner_process_output(
            [
                "/usr/sbin/lsof",
                "-nP",
                "-t",
                "-a",
                "-p",
                str(owner_pid),
                str(guard),
            ]
        )
        if holders.splitlines() != [str(owner_pid)]:
            raise StoppedToolOwnerUnavailable
        connection = http.client.HTTPConnection("127.0.0.1", core_port, timeout=3)
        try:
            connection.request("GET", "/api/v1/plugins/runtime")
            response = connection.getresponse()
            body = response.read(1_048_577)
            if response.status != 200 or len(body) > 1_048_576:
                raise StoppedToolOwnerUnavailable
            if json.loads(body)["runtime_generation_id"] != runtime_generation:
                raise StoppedToolOwnerUnavailable
        finally:
            connection.close()
        self._pid, self._port = owner_pid, core_port
        self._descendants = _core_descendants(owner_pid)
        if _macos_process_birth(owner_pid) != self.birth:
            raise StoppedToolOwnerUnavailable

    def wait_until_stopped(self, seconds):
        from threading import get_ident

        if self._thread != get_ident():
            raise StoppedToolOwnerUnavailable
        if type(seconds) is not int or not 1 <= seconds <= 86400:
            raise StoppedToolOwnerUnavailable
        deadline = time.monotonic() + seconds
        while True:
            current = _macos_process_birth(self._pid)
            if current is not None:
                if current != self.birth:
                    raise StoppedToolOwnerUnavailable
                self._descendants.update(_core_descendants(self._pid))
            else:
                try:
                    self.require_stopped()
                except StoppedToolOwnerUnavailable:
                    # Child exit and final runtime-guard release may follow
                    # the parent exit. Wait for all evidence; never write early.
                    pass
                else:
                    return
            if time.monotonic() >= deadline:
                raise StoppedToolOwnerUnavailable
            time.sleep(min(1, max(0, deadline - time.monotonic())))

    def require_stopped(self):
        from threading import get_ident

        if self._thread != get_ident():
            raise StoppedToolOwnerUnavailable
        # The operator must keep every process for this home stopped. These
        # observations strengthen that cooperative precondition; neither an
        # empty port nor a lost UUID alone is evidence that custody ended.
        if _macos_process_birth(self._pid) is not None or _core_listener_pids(self._port):
            raise StoppedToolOwnerUnavailable
        if any(_macos_process_birth(pid) is not None for pid in self._descendants):
            raise StoppedToolOwnerUnavailable
        status = self._guard.lstat()
        directory = (self._home / "config").lstat()
        if (
            (status.st_dev, status.st_ino) != self._guard_identity
            or (directory.st_dev, directory.st_ino) != self._directory_identity
            or not stat.S_ISREG(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
            or status.st_uid != os.getuid()
        ):
            raise StoppedToolOwnerUnavailable
        holders = _owner_process_output(["/usr/sbin/lsof", "-nP", "-t", str(self._guard)])
        if {int(item) for item in holders.splitlines()} - {os.getpid()}:
            raise StoppedToolOwnerUnavailable

    def __reduce_ex__(self, protocol):
        raise TypeError("stopped_tool_owner_witness_is_process_local")

    def __copy__(self):
        raise TypeError("stopped_tool_owner_witness_is_process_local")

    def __deepcopy__(self, memo):
        raise TypeError("stopped_tool_owner_witness_is_process_local")

    def __repr__(self):
        return "<private stopped tool owner witness>"
