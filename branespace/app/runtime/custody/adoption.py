"""Resume supervisor resources after an exact native holder has retired.

The owning updater has already verified the candidate, admitted selected storage
and completed registration. This mechanical transfer grants none of those actions.
It consumes the receiver's handles once; launch failures remain update failures.
"""

import os
import socket
import stat
import threading
from contextlib import AbstractContextManager, ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.web_shell.control import (
    InstalledRuntimeControlListener,
    RuntimeControlListener,
    bind_installed_runtime_control,
    installed_runtime_control_path,
)
from branespace.app.runtime.web_shell.core_child import (
    WebShellCoreChildError,
    _adopt_bound_loopback_listener,
    _listener_is_accepting,
)
from branespace.app.runtime.web_shell.installed_endpoints import (
    InstalledRuntimeCustody,
    _borrow_native_installed_runtime_lock,
)
from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    load_installed_runtime_metadata,
)
from branespace.bootstrap.storage.runtime import (
    StorageRuntimeCustody,
    WindowsStorageTransfer,
    resume_native_storage_runtime,
)

from .receiver import NativeUpdateCustody


class InheritedServiceCustody:
    """Handles kept by same-PID native exec, never received by an installer."""

    def __init__(self, home: Path, descriptors: tuple[int, ...]):
        self.home = home
        self._descriptors = descriptors
        self._owner = (os.getpid(), threading.get_ident())

    def close(self):
        descriptors, self._descriptors = self._descriptors, ()
        for descriptor in descriptors:
            with suppress(OSError):
                os.close(descriptor)

    def _detach_for_runtime(self, home: Path) -> tuple[int, ...]:
        from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance

        if (
            home != self.home
            or self._owner != (os.getpid(), threading.get_ident())
            or threading.current_thread() is not threading.main_thread()
            or len(self._descriptors) != 6
        ):
            raise WebShellLaunchError("Inherited service custody is unavailable.")
        directory, _, storage, _, _, _ = self._descriptors
        with borrow_native_storage_maintenance(home, directory=directory, descriptor=storage):
            pass
        descriptors, self._descriptors = self._descriptors, ()
        return descriptors


class WindowsServiceCustody:
    """One verified continuation's own locks and copied retained listeners."""

    def __init__(self, home, listeners, storage_gate, transfer, runtime):
        from .handoff import WindowsListenerCustody

        if (
            os.name != "nt"
            or type(listeners) is not WindowsListenerCustody
            or type(storage_gate) is not ExitStack
            or type(transfer) is not WindowsStorageTransfer
            or type(runtime) is not InstalledRuntimeCustody
        ):
            raise WebShellLaunchError("Windows service custody is invalid.")
        self.home, self.listeners = home, listeners
        self.storage_gate, self.transfer, self.runtime = storage_gate, transfer, runtime
        self.owner, self.used = (os.getpid(), threading.get_ident()), False
        self.stack = ExitStack()
        self.stack.callback(listeners.close)
        self.stack.callback(storage_gate.close)
        self.stack.callback(runtime.close)

    def close(self):
        self.used = True
        self.stack.close()

    def adopt(self, home):
        if (
            self.used
            or home != self.home
            or self.owner != (os.getpid(), threading.get_ident())
            or threading.current_thread() is not threading.main_thread()
        ):
            raise WebShellLaunchError("Windows service custody is unavailable.")
        self.used = True
        self.transfer.require_runtime(home)
        self.runtime.require_windows(home)
        core, shell = self.listeners.require(home)
        metadata = load_installed_runtime_metadata(home)
        if metadata != self.listeners.metadata or not metadata.initial_pairing_issued:
            raise WebShellLaunchError("Windows service origin changed.")
        control = bind_installed_runtime_control(home)
        self.stack.callback(control.close)
        result = AdoptedRuntime(
            self.storage_gate, None, self.runtime, control, core, shell, metadata
        )
        self.stack.pop_all()  # The supervisor now owns these idempotent resource closers.
        return result


NativeRuntimeCustody = NativeUpdateCustody | InheritedServiceCustody | WindowsServiceCustody


@dataclass(frozen=True, slots=True)
class AdoptedRuntime:
    storage_gate: AbstractContextManager
    storage: StorageRuntimeCustody | None
    runtime_lock: InstalledRuntimeCustody
    control: RuntimeControlListener
    core: socket.socket
    shell: socket.socket
    metadata: InstalledRuntimeMetadata


def adopt_native_runtime(home: Path, custody: NativeRuntimeCustody) -> AdoptedRuntime:
    """Consume completed takeover, retaining the exact home and bound listeners."""
    if type(custody) is WindowsServiceCustody:
        return custody.adopt(home)
    if type(custody) not in (NativeUpdateCustody, InheritedServiceCustody):
        raise WebShellLaunchError("Native runtime custody is invalid.")
    metadata = load_installed_runtime_metadata(home)
    if metadata is None or not metadata.initial_pairing_issued:
        raise WebShellLaunchError("Native update requires an already paired installation.")
    descriptors = custody._detach_for_runtime(home)
    directory, runtime, storage, control, core, shell = descriptors
    try:
        with ExitStack() as stack:
            runtime_lock = stack.enter_context(_borrow_native_installed_runtime_lock(home, runtime))
            core_listener = stack.enter_context(
                _adopt_bound_loopback_listener(os.dup(core), allow_accepting=True)
            )
            shell_listener = stack.enter_context(
                _adopt_bound_loopback_listener(os.dup(shell), allow_accepting=True)
            )
            if shell_listener.getsockname()[1] != metadata.shell_port:
                raise WebShellLaunchError(
                    "Native listener differs from the installed Shell origin."
                )
            duplicate = os.dup(control)
            try:
                control_socket = socket.socket(fileno=duplicate)
            except BaseException:
                with suppress(OSError):
                    socket.close(duplicate)
                raise
            stack.enter_context(control_socket)
            control_socket.set_inheritable(False)
            path = installed_runtime_control_path(home)
            named = path.lstat()
            if (
                control_socket.family != socket.AF_UNIX
                or control_socket.type & 0xF != socket.SOCK_STREAM
                or control_socket.getsockname() != os.fspath(path)
                or not _listener_is_accepting(control_socket)
                or not stat.S_ISSOCK(named.st_mode)
                or stat.S_IMODE(named.st_mode) != 0o600
                or named.st_uid != os.getuid()
            ):
                raise WebShellLaunchError("Native control listener custody changed.")
            control_socket.settimeout(0.2)
            control_listener = InstalledRuntimeControlListener(
                socket=control_socket,
                path=path,
                device=named.st_dev,
                inode=named.st_ino,
            )
            storage_gate = resume_native_storage_runtime(
                home, directory=directory, descriptor=storage
            )
            native_storage = stack.enter_context(storage_gate)
            result = AdoptedRuntime(
                storage_gate,
                native_storage,
                runtime_lock,
                control_listener,
                core_listener,
                shell_listener,
                metadata,
            )
            stack.pop_all()  # Explicit owners above now close their resources.
            return result
    except WebShellCoreChildError as error:
        raise WebShellLaunchError("Native runtime listener custody is invalid.") from error
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)
