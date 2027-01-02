"""Installed Shell endpoint reservation, readiness, and per-home lock custody."""

from __future__ import annotations

import http.client
import os
import socket
import stat
import threading
import time
from contextlib import ExitStack, closing, suppress
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .processes import (
    CORE_SHUTDOWN_SECONDS,
    WEB_SHELL_PROCESS_POLL_SECONDS,
    WEB_SHELL_SHUTDOWN_SECONDS,
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
    _close_quietly,
)

WEB_SHELL_STARTUP_TIMEOUT_SECONDS = 30.0
WEB_SHELL_PROBE_TIMEOUT_SECONDS = 5.0
MAX_PROBE_BODY_BYTES = 1024 * 1024
WEB_SHELL_RUNTIME_LOCK_FILENAME = "installed-runtime.lock"


def _reserve_loopback_listener(port: int = 0, *, reuse_address: bool = False) -> socket.socket:
    if type(port) is not int or not 0 <= port <= 65535:
        raise WebShellLaunchError("reserved loopback port is invalid.")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            # Windows SO_REUSEADDR can admit another live owner. Exclusive
            # address use preserves custody; a still-busy origin stays busy.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, int(reuse_address))
        listener.bind(("127.0.0.1", port))
        listener.set_inheritable(False)
        address = listener.getsockname()
        if address[0] != "127.0.0.1" or not 1 <= address[1] <= 65535:
            raise WebShellLaunchError("reserved loopback listener is invalid.")
        return listener
    except BaseException:
        listener.close()
        raise


def _reserve_different_loopback_listener(prior_port: int) -> socket.socket:
    if type(prior_port) is not int or not 1 <= prior_port <= 65535:
        raise WebShellLaunchError("prior Shell port is invalid.")
    for _attempt in range(8):
        listener = _reserve_loopback_listener(reuse_address=True)
        if listener.getsockname()[1] != prior_port:
            return listener
        listener.close()
    raise WebShellLaunchError("a different Shell origin could not be reserved.")


def _probe_endpoint(port: int, target: str, deadline: float) -> bool:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return False
    timeout = min(WEB_SHELL_PROBE_TIMEOUT_SECONDS, remaining)
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)) as connection:
        connection.connect()
        channel = connection.sock
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        # The local status snapshot can take longer than a connection attempt.
        # Socket timeouts alone reset on every read, including partial headers.
        channel.settimeout(remaining)

        def expire():
            with suppress(OSError):
                channel.shutdown(socket.SHUT_RDWR)

        timer = threading.Timer(remaining, expire)
        timer.start()
        try:
            connection.request("GET", target, headers={"Host": f"127.0.0.1:{port}"})
            with connection.getresponse() as response:
                # Both installed endpoints return nonempty, length-delimited bodies.
                # http.client can treat EOF mid-header as a close-delimited response.
                length = response.length
                return (
                    response.status == 200
                    and length is not None
                    and 0 < length <= MAX_PROBE_BODY_BYTES
                    and response.headers.get_all("Content-Length") == [str(length)]
                    and "Transfer-Encoding" not in response.headers
                    and len(response.read(length)) == length
                    and time.monotonic() < deadline
                )
        finally:
            timer.cancel()
            timer.join()


def _probe_shell(port: int) -> None:
    deadline = time.monotonic() + WEB_SHELL_STARTUP_TIMEOUT_SECONDS
    for target in ("/", "/api/v1/status"):
        while True:
            try:
                if _probe_endpoint(port, target, deadline):
                    break
            except OSError, http.client.HTTPException:
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebShellLaunchError("Web Shell readiness probe failed.")
            time.sleep(min(WEB_SHELL_PROCESS_POLL_SECONDS, remaining))


class InstalledRuntimeCustody(ExitStack):
    """Retain the exact process lock; exporting duplicates never unlocks it."""

    def __init__(self):
        super().__init__()
        self._native_descriptor = None
        self._windows_directory = None
        self._windows_home = None
        self._native_owner = (os.getpid(), threading.get_ident())

    def duplicate_native_handle(self) -> int:
        if self._native_descriptor is None or self._native_owner != (
            os.getpid(),
            threading.get_ident(),
        ):
            raise WebShellLaunchError("Installed runtime custody is unavailable.")
        return os.dup(self._native_descriptor)

    def require_windows(self, home: Path) -> None:
        """Validate this live Windows lock owner without unlocking or reopening it."""
        if (
            os.name != "nt"
            or self._windows_directory is None
            or self._windows_home != home
            or self._native_owner != (os.getpid(), threading.get_ident())
        ):
            raise WebShellLaunchError("Installed runtime custody is unavailable.")
        self._windows_directory.require()

    def __exit__(self, *arguments):
        self._windows_directory = None
        self._windows_home = None
        self._native_descriptor = None
        return super().__exit__(*arguments)


def _borrow_native_installed_runtime_lock(home: Path, descriptor: int) -> InstalledRuntimeCustody:
    """Retain an already exclusive inherited lock without unlocking its owner."""
    if (
        os.name != "posix"
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
        or type(descriptor) is not int
        or descriptor < 3
        or not home.is_absolute()
        or home.resolve(strict=True) != home
    ):
        raise WebShellLaunchError("Native installed runtime custody is invalid.")
    import fcntl

    path = home / "config" / WEB_SHELL_RUNTIME_LOCK_FILENAME
    with InstalledRuntimeCustody() as custody:
        duplicate = os.dup(descriptor)
        custody.callback(_close_quietly, duplicate)
        os.set_inheritable(duplicate, False)
        opened, named = os.fstat(duplicate), path.lstat()
        if (
            not stat.S_ISREG(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o600
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
        ):
            raise WebShellLaunchError("Native installed runtime lock changed.")
        probe = os.open(path, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            try:
                fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                fcntl.flock(duplicate, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                raise WebShellLaunchError("Native installed runtime lock is not exclusive.")
        finally:
            os.close(probe)
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise WebShellLaunchError("Native installed runtime lock changed during admission.")
        retained = custody.pop_all()
        retained._native_descriptor = duplicate
        return retained


def _acquire_installed_runtime_lock(home: Path) -> ExitStack:
    """Retain native lock custody until the returned stack is explicitly closed."""
    if os.name == "nt":
        from branespace.bootstrap.windows.custody import (
            WindowsBootstrapBusyError,
            locked_directory,
        )

        with InstalledRuntimeCustody() as custody:
            try:
                app_home = ensure_home(home)
                directory = custody.enter_context(
                    locked_directory(
                        app_home / "config",
                        filename=WEB_SHELL_RUNTIME_LOCK_FILENAME,
                        exclusive=True,
                        create=True,
                    )
                )
            except WindowsBootstrapBusyError:
                raise WebShellRuntimeAlreadyActiveError(
                    "installed Web Shell runtime is already active."
                ) from None
            except (OSError, CoreStorageUnavailable) as exc:
                raise WebShellLaunchError(
                    "installed Web Shell runtime lock is unavailable."
                ) from exc
            retained = custody.pop_all()
            retained._windows_directory = directory
            retained._windows_home = app_home
            return retained
    if os.name != "posix":
        raise WebShellLaunchError("installed Web Shell runtime locking is unsupported.")
    try:
        import fcntl
    except ImportError:
        raise WebShellLaunchError("installed Web Shell runtime locking is unsupported.") from None
    app_home = ensure_home(home)
    config = app_home / "config"
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    with InstalledRuntimeCustody() as custody:
        descriptor = os.open(
            config / WEB_SHELL_RUNTIME_LOCK_FILENAME,
            flags,
            0o600,
        )
        custody.callback(_close_quietly, descriptor)
        os.fchmod(descriptor, 0o600)
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
            or hasattr(os, "getuid")
            and status.st_uid != os.getuid()
        ):
            raise WebShellLaunchError("installed Web Shell runtime lock is invalid.")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WebShellRuntimeAlreadyActiveError(
                "installed Web Shell runtime is already active."
            ) from None
        retained = custody.pop_all()
        retained._native_descriptor = descriptor
        return retained


def wait_for_web_shell_runtime_exit(
    home: Path,
    *,
    timeout_seconds: float = CORE_SHUTDOWN_SECONDS + WEB_SHELL_SHUTDOWN_SECONDS + 5.0,
) -> None:
    if (
        type(timeout_seconds) not in {int, float}
        or isinstance(timeout_seconds, bool)
        or not 0 < timeout_seconds <= 300
    ):
        raise WebShellLaunchError("Web Shell shutdown wait is invalid.")
    deadline = time.monotonic() + float(timeout_seconds)
    while True:
        try:
            runtime_lock = _acquire_installed_runtime_lock(home)
        except WebShellRuntimeAlreadyActiveError:
            if time.monotonic() >= deadline:
                raise WebShellLaunchError("installed Web Shell shutdown timed out.") from None
            time.sleep(WEB_SHELL_PROCESS_POLL_SECONDS)
            continue
        runtime_lock.close()
        return
