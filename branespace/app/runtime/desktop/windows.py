"""Native private operational custody for the personal Windows desktop runtime."""

from __future__ import annotations

import sysconfig
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from branespace.bootstrap.windows.custody import (
    WindowsBootstrapBusyError,
    ensure_private_home,
    locked_directory,
)
from branespace.bootstrap.windows.custody import (
    private_directory as retained_directory,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .files import DesktopServiceError

_MAX_BYTES = 64 * 1024


def _file_error(error: CoreStorageUnavailable | OSError, code: str) -> None:
    # A missing directory is absence, not an unsafe existing registration. Do
    # not flatten a rejected ACL, reparse, stream or native identity into absence.
    if isinstance(error, FileNotFoundError) or isinstance(error.__cause__, FileNotFoundError):
        raise FileNotFoundError from error
    raise DesktopServiceError(code) from error


def private_directory(path: Path, *, create: bool = False) -> None:
    try:
        if create:
            # Only missing components get a protected current-user/admin DACL;
            # existing profile and application directories are never chmod-ed.
            ensure_private_home(path, ())
        else:
            with retained_directory(path):
                pass
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_path")


def read_bytes(path: Path) -> bytes:
    try:
        with retained_directory(path.parent) as directory:
            raw = directory.read(path.name, _MAX_BYTES)
            if raw is None:
                raise FileNotFoundError
            return raw
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_file")


def write_bytes(path: Path, raw: bytes, *, replace: bool = False) -> None:
    if not 0 < len(raw) <= _MAX_BYTES:
        raise DesktopServiceError("invalid_service_file")
    try:
        with retained_directory(path.parent) as directory:
            existing = directory.read(path.name, _MAX_BYTES)
            if existing is not None and not replace:
                if existing != raw:
                    raise DesktopServiceError("registration_changed")
                return
            # No-clobber publication and replacement use the retained directory
            # and native rename. An ambiguous publication never retries itself.
            directory.publish(path.name, raw, _MAX_BYTES, replace=replace)
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_file")


def remove_file(path: Path) -> None:
    try:
        with retained_directory(path.parent) as directory:
            directory.remove(path.name, _MAX_BYTES)
    except (CoreStorageUnavailable, OSError) as error:
        _file_error(error, "unsafe_service_file")


@contextmanager
def locked(path: Path):
    with ExitStack() as stack:
        try:
            stack.enter_context(
                locked_directory(path.parent, filename=path.name, exclusive=True, create=True)
            )
        except WindowsBootstrapBusyError as error:
            raise DesktopServiceError("service_busy") from error
        except (CoreStorageUnavailable, OSError) as error:
            _file_error(error, "unsafe_service_file")
        # Exceptions from the caller's operation retain their own meaning;
        # only lock acquisition failures are classified as custody failures.
        yield


# Task Scheduler is a Windows component. This fixed script uses its local COM
# API; the only variable inputs arrive as bounded JSON on stdin, never as code.
_TASK_DEFINITION = r"""
  $definition = $scheduler.NewTask(0)
  $definition.RegistrationInfo.Author = $owner
  $definition.RegistrationInfo.Description = 'Branespace personal instance'
  $definition.RegistrationInfo.URI = '\' + $request.name
  # Supply the identifiers and XML security field that registration otherwise
  # inserts. Keep exact comparison rather than ignoring any returned fields.
  $definition.Principal.Id = 'Author'
  $definition.Actions.Context = 'Author'
  $security = 'O:' + $owner + 'D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;' + $owner + ')'
  $definition.RegistrationInfo.SecurityDescriptor = $security
  $definition.Principal.UserId = $owner
  $definition.Principal.LogonType = 3
  $definition.Principal.RunLevel = 0
  $settings = $definition.Settings
  $settings.Enabled = $true
  $settings.AllowDemandStart = $true
  $settings.AllowHardTerminate = $false
  $settings.DisallowStartIfOnBatteries = $false
  $settings.StopIfGoingOnBatteries = $false
  $settings.ExecutionTimeLimit = 'PT0S'
  $settings.MultipleInstances = 2
  $settings.RestartInterval = 'PT1M'
  $settings.RestartCount = 2
  $settings.Hidden = $true
  $settings.StartWhenAvailable = $false
  $settings.WakeToRun = $false
  $settings.RunOnlyIfIdle = $false
  $settings.RunOnlyIfNetworkAvailable = $false
  $settings.IdleSettings.StopOnIdleEnd = $false
  $trigger = $definition.Triggers.Create(9)
  # Task Scheduler serializes a logon trigger as the resolved account name.
  $trigger.UserId = $identity.Name
  $trigger.Enabled = $true
  $action = $definition.Actions.Create(0)
  $action.Path = $request.executable
  $action.Arguments = $request.arguments
  $action.WorkingDirectory = $request.working_directory

"""
_TASK_SCRIPT = (
    r"""
$ErrorActionPreference = 'Stop'
$PSModuleAutoLoadingPreference = 'None'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$failure = 'service_operation_unverified'
try {
  # Load the OS module directly; cold-account command discovery can exceed the deadline.
  $utility = "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1"
  Microsoft.PowerShell.Core\Import-Module -Name $utility
  $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $owner = $identity.User.Value
  $principal = [Security.Principal.WindowsPrincipal]::new($identity)
  if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $failure = 'desktop_user_required'; throw 'closed'
  }
  $scheduler = New-Object -ComObject 'Schedule.Service'
  $scheduler.Connect()
  $folder = $scheduler.GetFolder('\')
"""
    + _TASK_DEFINITION
    + r"""
  function IsMissing($errorRecord) {
    $cause = $errorRecord.Exception
    while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
    return $cause.HResult -eq -2147024894
  }
  function CanonicalXml([string]$xml) {
    if ($xml.Length -gt 65536) { throw 'closed' }
    $copy = $scheduler.NewTask(0)
    $copy.XmlText = $xml
    # Enabled is an inspectable OS preference, not a different executable.
    $copy.Settings.Enabled = $true
    $document = [Xml.XmlDocument]::new()
    $document.PreserveWhitespace = $false
    $document.XmlResolver = $null
    $document.LoadXml($copy.XmlText)
    return $document.DocumentElement.OuterXml
  }
  function InstanceCount($task) {
    # GetInstances(0) can omit a hidden task even while its action is running.
    # Enumerate with TASK_ENUM_HIDDEN, retaining only this exact registered path.
    $count = 0
    foreach ($instance in $scheduler.GetRunningTasks(1)) {
      if ($instance.Path -ceq $task.Path) { $count++ }
    }
    return $count
  }
  function RequireTask($task) {
    $script:failure = 'registration_changed'
    if ((CanonicalXml $task.Xml) -cne (CanonicalXml $definition.XmlText)) { throw 'closed' }
    $security = [Security.AccessControl.RawSecurityDescriptor]::new($task.GetSecurityDescriptor(5))
    if ($security.Owner.Value -ne $owner -or
        -not $security.ControlFlags.HasFlag([Security.AccessControl.ControlFlags]::DiscretionaryAclProtected) -or
        $null -eq $security.DiscretionaryAcl -or $security.DiscretionaryAcl.Count -ne 3) { throw 'closed' }
    $seen = @{}
    foreach ($ace in $security.DiscretionaryAcl) {
      $sid = $ace.SecurityIdentifier.Value
      if ($ace -isnot [Security.AccessControl.CommonAce] -or
          $ace.AceQualifier -ne [Security.AccessControl.AceQualifier]::AccessAllowed -or
          $ace.AceFlags -ne [Security.AccessControl.AceFlags]::None -or
          $ace.AccessMask -ne 2032127 -or $seen.ContainsKey($sid) -or
          $sid -notin @($owner, 'S-1-5-18', 'S-1-5-32-544')) { throw 'closed' }
      $seen[$sid] = $true
    }
    $script:failure = 'service_operation_unverified'
  }
  $task = $null
  try { $task = $folder.GetTask($request.name) } catch { if (-not (IsMissing $_)) { throw } }
  if ($null -eq $task -and $request.operation -eq 'publish') {
    # TASK_CREATE | TASK_DONT_ADD_PRINCIPAL_ACE. The owner already has its
    # explicit ACE; the default augmentation adds a duplicate and loses DACL
    # protection. Never CREATE_OR_UPDATE: an existing task is not overwritten.
    $task = $folder.RegisterTaskDefinition($request.name, $definition, 18, $owner, $null, 3, $security)
  }
  if ($null -eq $task) {
    if ($request.operation -ne 'inspect') { $failure = 'registration_changed'; throw 'closed' }
    $result = @{registered=$false; enabled=$false; state=0; instances=0}
  } else {
    RequireTask $task
    switch ($request.operation) {
      'inspect' { }
      'publish' { }
      'start' {
        if (-not $task.Enabled -or $task.State -notin @(1,3) -or (InstanceCount $task) -ne 0) {
          $failure = 'service_start_unverified'; throw 'closed'
        }
        $null = $task.Run($null)
      }
      'cancel' { $task.Stop(0) }
      'remove' {
        if ($task.State -in @(2,4) -or (InstanceCount $task) -ne 0) {
          $failure = 'service_stop_unverified'; throw 'closed'
        }
        $task.Enabled = $false
        $folder.DeleteTask($request.name, 0)
        $missing = $false
        try { $null = $folder.GetTask($request.name) } catch { if (IsMissing $_) { $missing=$true } else { throw } }
        if (-not $missing) { throw 'closed' }
        $task = $null
      }
      default { throw 'closed' }
    }
    if ($null -eq $task) {
      $result = @{registered=$false; enabled=$false; state=0; instances=0}
    } else {
      RequireTask $task
      $result = @{registered=$true; enabled=[bool]$task.Enabled; state=[int]$task.State;
                  instances=[int](InstanceCount $task)}
    }
  }
  [Console]::Out.WriteLine(($result | ConvertTo-Json -Compress))
} catch {
  # The failure is a closed code and must remain reportable if module loading fails.
  [Console]::Out.WriteLine('{"error":"' + $failure + '"}')
  exit 1
}
"""
)


_TASK_INVENTORY_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$PSModuleAutoLoadingPreference = 'None'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
  $utility = "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1"
  Microsoft.PowerShell.Core\Import-Module -Name $utility
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = [Security.Principal.WindowsPrincipal]::new($identity)
  if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'closed' }
  $scheduler = New-Object -ComObject 'Schedule.Service'
  $scheduler.Connect()
  $names = [Collections.Generic.List[string]]::new()
  # Include disabled and hidden tasks. The native service limits enumeration to
  # readable tasks; explicitly ignore another account's readable registrations.
  foreach ($task in $scheduler.GetFolder('\').GetTasks(1)) {
    if (-not $task.Name.StartsWith('ai.branespace.desktop.', [StringComparison]::OrdinalIgnoreCase)) { continue }
    $security = [Security.AccessControl.RawSecurityDescriptor]::new($task.GetSecurityDescriptor(1))
    if ($security.Owner.Value -cne $identity.User.Value) { continue }
    if ($names.Count -ge 1024 -or $task.Name -cnotmatch '\Aai\.branespace\.desktop\.[0-9a-f]{24}\z') { throw 'closed' }
    $names.Add($task.Name)
  }
  [Console]::Out.WriteLine((@{names=@($names.ToArray())} | ConvertTo-Json -Compress))
} catch {
  [Console]::Out.WriteLine('{"error":"registration_inventory_unavailable"}')
  exit 1
}
"""


def task_names(paths) -> tuple[str, ...]:
    """Read this ordinary account's native startup names, including orphans.

    The caller retains private registration custody. This performs no publish,
    start, stop or repair; each selected task still needs exact native readback.
    """
    import base64
    import json
    import re
    import subprocess

    user, local, system = _native_paths()
    if paths.platform != "win32" or (user, local) != (paths.user_home, paths.local_state_home):
        raise DesktopServiceError("registration_inventory_unavailable")
    try:
        result = subprocess.run(
            [
                str(system / "WindowsPowerShell/v1.0/powershell.exe"),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                base64.b64encode(_TASK_INVENTORY_SCRIPT.encode("utf-16-le")).decode("ascii"),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            timeout=15,
            check=False,
            creationflags=0x08000000,
            cwd=str(system),
            env={"SYSTEMROOT": str(system.parent), "PATH": str(system)},
        )
        if result.returncode or len(result.stdout) > 65536:
            raise ValueError("Native task inventory is unavailable")
        value = json.loads(result.stdout)
        if (
            type(value) is not dict
            or set(value) != {"names"}
            or type(value["names"]) is not list
            or len(value["names"]) > 1024
            or any(
                type(name) is not str
                or re.fullmatch(r"ai\.branespace\.desktop\.[0-9a-f]{24}", name) is None
                for name in value["names"]
            )
            or len(set(value["names"])) != len(value["names"])
        ):
            raise ValueError("Native task inventory is invalid")
        return tuple(sorted(value["names"]))
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise DesktopServiceError("registration_inventory_unavailable") from error


def _native_paths() -> tuple[Path, Path, Path]:
    """OS-derived paths for this unelevated process user, not environment aliases."""
    import ctypes as c
    from uuid import UUID

    try:
        shell = c.WinDLL("shell32", use_last_error=True)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        ole = c.WinDLL("ole32", use_last_error=True)
        shell.IsUserAnAdmin.argtypes = []
        shell.IsUserAnAdmin.restype = c.c_int32
        if shell.IsUserAnAdmin():
            raise DesktopServiceError("desktop_user_required")
        shell.SHGetKnownFolderPath.argtypes = [
            c.c_void_p,
            c.c_uint32,
            c.c_void_p,
            c.POINTER(c.c_void_p),
        ]
        shell.SHGetKnownFolderPath.restype = c.c_int32
        ole.CoTaskMemFree.argtypes = [c.c_void_p]
        ole.CoTaskMemFree.restype = None
        folders = []
        for identity in (
            "5e6c858f-0e22-4760-9afe-ea3317b67173",  # FOLDERID_Profile
            "f1b32785-6fba-4fcf-9d55-7b8e7f157091",  # FOLDERID_LocalAppData
        ):
            guid = c.create_string_buffer(UUID(identity).bytes_le)
            value = c.c_void_p()
            try:
                if shell.SHGetKnownFolderPath(guid, 0, None, c.byref(value)) != 0 or not value:
                    raise OSError("Windows user folder unavailable")
                text = c.wstring_at(value)
                if not 0 < len(text) <= 4096 or not Path(text).is_absolute():
                    raise OSError("Windows user folder unavailable")
                folders.append(Path(text))
            finally:
                if value:
                    ole.CoTaskMemFree(value)
        kernel.GetSystemDirectoryW.argtypes = [c.c_wchar_p, c.c_uint32]
        kernel.GetSystemDirectoryW.restype = c.c_uint32
        buffer = c.create_unicode_buffer(32768)
        length = kernel.GetSystemDirectoryW(buffer, len(buffer))
        if not 0 < length < len(buffer):
            raise OSError("Windows system folder unavailable")
        return folders[0], folders[1], Path(buffer.value)
    except (OSError, AttributeError) as error:
        raise DesktopServiceError("desktop_user_required") from error


def user_paths() -> tuple[Path, Path]:
    user, local, _system = _native_paths()
    return user, local


def user_sid() -> str:
    """Read the ordinary process owner without launching replaceable app code."""
    from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

    _native_paths()  # The same ordinary-account restriction as private startup.
    try:
        return WindowsArtifactApi().security.process_user
    except OSError as error:
        raise DesktopServiceError("desktop_user_required") from error


@contextmanager
def owner_preflight_temporary(*, purpose="package-preflight"):
    """Private scratch for this single-use native Windows child only.

    Neither inherited environment nor the shared application chooses SQLite's
    temporary-file location. An interrupted child may leave its private scratch
    directory; no uncertain output or arbitrary directory is recursively removed.
    """
    import os
    import tempfile
    from uuid import uuid4

    user_sid()
    _user, local = user_paths()
    if purpose not in {"package-preflight", "package-update", "package-removal"}:
        raise DesktopServiceError("invalid_application_update")
    scratch = local / "branespace/temporary" / (purpose + "-" + uuid4().hex)
    private_directory(scratch, create=True)
    previous = {name: os.environ.get(name) for name in ("TEMP", "TMP")}
    prior_directory = tempfile.tempdir
    try:
        with retained_directory(scratch):
            os.environ.update(TEMP=str(scratch), TMP=str(scratch))
            tempfile.tempdir = str(scratch)
            try:
                yield
            finally:
                tempfile.tempdir = prior_directory
                for name, value in previous.items():
                    if value is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = value
    finally:
        with suppress(OSError):
            scratch.rmdir()  # Only our empty fresh directory; never recurse.


def _task_executable(interpreter: Path) -> Path:
    from .selection import absolute

    interpreter = absolute(str(interpreter))
    if (
        interpreter.name.casefold() != "python.exe"
        or interpreter.parent.name.casefold() != "runtime"
    ):
        raise DesktopServiceError("invalid_selection")
    # The native entry derives this same runtime from its own fixed location.
    # No new executable choice enters the private selection record.
    return interpreter.parent.parent / "bin/BranespaceService.exe"


def _require_task_inputs(interpreter: Path, executable: Path) -> None:
    from .inputs_windows import read_bytes as read_application_bytes

    for path in (interpreter, executable):
        if not read_application_bytes(path, 16 * 1024 * 1024).startswith(b"MZ"):
            raise DesktopServiceError("invalid_app_bundle")


def _task_definition(paths, selection):
    import subprocess

    if paths.platform != "win32":
        raise DesktopServiceError("invalid_selection")
    user, local, system = _native_paths()
    if user != paths.user_home or local != paths.local_state_home:
        raise DesktopServiceError("registration_changed")
    executable = _task_executable(selection.interpreter)
    payload = {
        "name": paths.label,
        "executable": str(executable),
        "arguments": subprocess.list2cmdline(["--home", str(paths.home)]),
        "working_directory": str(user),
    }
    # Task Scheduler expands environment references in exec-action fields.
    # Do not allow a literal selected path to turn into another path on login.
    if any("%" in payload[key] for key in ("executable", "arguments", "working_directory")):
        raise DesktopServiceError("invalid_selection")
    return payload, system


def definition(paths, selection) -> bytes:
    """Bind the fixed native task construction and its exact variable inputs.

    Native inspection still verifies the resulting XML and security descriptor.
    Only this digest reaches the public consumer inventory, never the paths.
    """
    import hashlib

    from .files import json_bytes

    payload, _system = _task_definition(paths, selection)
    return json_bytes(
        {
            "schema": "branespace.windows_startup_definition.v1",
            "construction_sha256": hashlib.sha256(_TASK_DEFINITION.encode("utf-8")).hexdigest(),
            "parameters": payload,
        }
    )


def _task_request(paths, operation: str, selection) -> dict[str, object]:
    import base64
    import json
    import subprocess

    if paths.platform != "win32" or operation not in {
        "inspect",
        "publish",
        "start",
        "cancel",
        "remove",
    }:
        raise DesktopServiceError("service_operation_unverified")
    payload, system = _task_definition(paths, selection)
    payload = {**payload, "operation": operation}
    executable = Path(payload["executable"])
    if operation in {"publish", "start"}:
        _require_task_inputs(selection.interpreter, executable)
    # Inspect, stop and remove must still reconcile the exact registered action
    # when its application files have gone missing. They execute no candidate.
    raw = json.dumps(payload, ensure_ascii=True)
    if len(raw) > 32768:
        raise DesktopServiceError("invalid_selection")
    command = [
        str(system / "WindowsPowerShell/v1.0/powershell.exe"),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        base64.b64encode(_TASK_SCRIPT.encode("utf-16-le")).decode("ascii"),
    ]
    # First publication includes cold PowerShell and Task Scheduler initialization,
    # registration, and readback. Give that single request time to settle.
    timeout = 60 if operation == "publish" else 15
    try:
        result = subprocess.run(
            command,
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            timeout=timeout,
            check=False,
            creationflags=0x08000000,
        )
        if len(result.stdout) > 4096:
            raise ValueError("Task result exceeds the closed envelope")
        value = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise DesktopServiceError("service_operation_unverified") from error
    if (
        type(value) is dict
        and set(value) == {"error"}
        and type(value["error"]) is str
        and value["error"]
        in {
            "desktop_user_required",
            "registration_changed",
            "service_start_unverified",
            "service_stop_unverified",
            "service_operation_unverified",
        }
    ):
        raise DesktopServiceError(value["error"])
    if (
        result.returncode != 0
        or type(value) is not dict
        or set(value) != {"registered", "enabled", "state", "instances"}
        or type(value["registered"]) is not bool
        or type(value["enabled"]) is not bool
        or type(value["state"]) is not int
        or value["state"] not in range(5)
        or type(value["instances"]) is not int
        or not 0 <= value["instances"] <= 1
        or (not value["registered"] and (value["enabled"] or value["state"] or value["instances"]))
    ):
        raise DesktopServiceError("service_operation_unverified")
    return value


class WindowsUserTask:
    """Exact current-user login registration; Core remains the shutdown owner."""

    def __init__(self, paths):
        self.paths = paths

    def _request(self, operation: str, selection=None) -> dict[str, object]:
        from .selection import load

        return _task_request(
            self.paths, operation, selection if selection is not None else load(self.paths)
        )

    def require_definition(self, selection) -> None:
        if not self._request("inspect", selection)["registered"]:
            raise DesktopServiceError("registration_changed")

    def inspect_registration(self, selection) -> tuple[bool, bool]:
        result = self._request("inspect", selection)
        if not result["registered"]:
            raise DesktopServiceError("registration_changed")
        return result["registered"], result["enabled"]

    def require_absent(self, selection) -> None:
        if self._request("inspect", selection)["registered"]:
            raise DesktopServiceError("registration_changed")

    def require_retirement_ready(self, selection) -> None:
        """Observe the exact registered task as idle, without signalling it."""
        result = self._request("inspect", selection)
        if not result["registered"]:
            raise DesktopServiceError("registration_changed")
        if result["state"] not in {1, 3} or result["instances"] != 0:
            raise DesktopServiceError("service_stop_unverified")

    def settle_retirement(self, selection) -> None:
        """Prove the exact task is idle; never stop a task to manufacture readiness.

        Ordinary registration removal owns deletion after every consumer settles.
        The caller already retains the private runner/runtime locks.
        """
        self.require_retirement_ready(selection)

    def registered(self) -> bool:
        return self._request("inspect")["registered"]

    def enabled(self) -> bool:
        return self._request("inspect")["enabled"]

    def publish(self, selection) -> None:
        result = self._request("publish", selection)
        if not result["registered"] or not result["enabled"]:
            raise DesktopServiceError("registration_changed")

    def start(self) -> None:
        if not self._request("start")["registered"]:
            raise DesktopServiceError("service_start_unverified")

    def stop(self) -> None:
        import time

        from branespace.app.runtime.web_shell.control import (
            WebShellControlError,
            WebShellControlRequest,
            WebShellControlUnavailableError,
            request_installed_runtime_control,
        )

        from .files import locked as service_lock

        deadline = time.monotonic() + 240
        shutdown_sent = False
        while True:
            with ExitStack() as stack:
                try:
                    stack.enter_context(service_lock(self.paths.directory / "runner.lock"))
                except DesktopServiceError as error:
                    if str(error) != "service_busy":
                        raise
                else:
                    # Hold startup exclusion before asking the OS to cancel any
                    # queued retry. No owner can enter Core while this is held.
                    self._request("cancel")
                    while True:
                        state = self._request("inspect")
                        if state["state"] not in {2, 4} and state["instances"] == 0:
                            return
                        if time.monotonic() >= deadline:
                            raise DesktopServiceError("service_stop_unverified")
                        time.sleep(0.2)
            if not shutdown_sent:
                try:
                    status = request_installed_runtime_control(
                        self.paths.home, WebShellControlRequest.create("status")
                    )
                except WebShellControlUnavailableError:
                    pass  # Read-only readiness observation while startup settles.
                except WebShellControlError as error:
                    raise DesktopServiceError("service_stop_unverified") from error
                else:
                    if status.state != "ok":
                        raise DesktopServiceError("service_stop_unverified")
                    try:
                        result = request_installed_runtime_control(
                            self.paths.home, WebShellControlRequest.create("shutdown")
                        )
                        if result.state != "ok":
                            raise DesktopServiceError("service_stop_unverified")
                    except WebShellControlError as error:
                        # Acceptance may already have stopped the runtime. Do not
                        # resend a mutation whose response was lost.
                        raise DesktopServiceError("service_stop_unverified") from error
                    shutdown_sent = True
            if time.monotonic() >= deadline:
                raise DesktopServiceError("service_stop_unverified")
            time.sleep(0.2)

    def remove(self) -> None:
        if self._request("remove")["registered"]:
            raise DesktopServiceError("service_operation_unverified")


def desktop_context() -> tuple[Path, Path, Path]:
    """OS-selected ordinary-user and system paths for native desktop controls."""
    return _native_paths()


def desktop_environment(context: tuple[Path, Path, Path]) -> dict[str, str]:
    """No inherited credentials, Python/Tk hooks, module paths or CLR profilers."""
    user, local, system = context
    arch = {"win-amd64": "AMD64", "win-arm64": "ARM64"}.get(sysconfig.get_platform(), "AMD64")
    env = {
        "USERPROFILE": str(user),
        "LOCALAPPDATA": str(local),
        "SYSTEMROOT": str(system.parent),
        "PATH": str(system),
        "TEMP": str(local / "Temp"),
        "TMP": str(local / "Temp"),
        "OS": "Windows_NT",
        "PROCESSOR_ARCHITECTURE": arch,
    }
    if system.drive:
        env["SYSTEMDRIVE"] = system.drive
    return env


# Resolve the existing Explorer desktop's automation object. A newly created
# Shell.Application alone need not live in Explorer. The browser belongs to the
# user's desktop, not the native launcher's kill-on-close process job.
_BROWSER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$PSModuleAutoLoadingPreference = 'None'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
try {
  $url = [Console]::In.ReadToEnd()
  $shell = [Activator]::CreateInstance([type]::GetTypeFromProgID('Shell.Application'))
  $windows = $shell.Windows()
  $window = 0
  $desktop = $windows.FindWindowSW(0, 0, 8, [ref]$window, 1)
  $application = $desktop.Document.Application
  $application.ShellExecute($url, '', '', 'open', 1)
  [Console]::Out.Write('opened')
  exit 0
} catch { exit 75 }
"""


def open_default_browser(url: str) -> None:
    """Open one local Shell URL through Explorer without owning the browser.

    Only fixed code goes on the command line; transient launch authority goes
    unchanged over stdin. An uncertain response never falls back or retries.
    """
    import base64
    import subprocess
    from urllib.parse import urlsplit

    try:
        if (
            type(url) is not str
            or not 0 < len(url) <= 16 * 1024
            or any(ord(character) < 32 or ord(character) == 127 for character in url)
        ):
            raise ValueError
        parts = urlsplit(url)
        if parts.scheme != "http" or not parts.port or parts.netloc != f"127.0.0.1:{parts.port}":
            raise ValueError
    except ValueError:
        raise ValueError("Windows browser URL is invalid") from None
    context = desktop_context()
    command = [
        str(context[2] / "WindowsPowerShell/v1.0/powershell.exe"),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-Sta",
        "-EncodedCommand",
        base64.b64encode(_BROWSER_SCRIPT.encode("utf-16-le")).decode("ascii"),
    ]
    try:
        result = subprocess.run(
            command,
            input=url.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            close_fds=True,
            creationflags=0x08000000,
            env=desktop_environment(context),
        )
        if result.returncode != 0 or result.stdout != b"opened":
            raise OSError
    except OSError, subprocess.TimeoutExpired:
        raise OSError("Windows browser launch was not confirmed") from None


def update_owner(resources: Path, check: dict) -> str:
    """Display the local installation method only for the checked build."""
    from branespace.app.runtime.inspection.application_updates import read_distribution

    try:
        installed = read_distribution(resources)
    except DesktopServiceError, OSError, TypeError, ValueError:
        return "unknown"
    if (
        installed is None
        or installed.platform != "windows"
        or installed.version != check["installed_version"]
        or installed.revision != check["installed_revision"]
    ):
        return "unknown"
    return installed.installation_owner


def _application_update_selection(resources: Path, expected_proposal: str | None) -> str:
    """Recheck one offer; pass only closed inert coordinates to the protected updater."""
    import base64
    import json

    from branespace.app.runtime.inspection.application_updates import (
        read_distribution,
        select_update,
    )

    from .inputs_windows import read_bytes as application_bytes
    from .inputs_windows import shared_directory

    if not shared_directory(resources) or not shared_directory(resources / "desktop"):
        raise DesktopServiceError("unsafe_application_input")
    application_bytes(resources / "desktop/update.ps1", 64 * 1024)
    observation = select_update(resources, expected_proposal=expected_proposal)
    distribution = read_distribution(resources)
    if (
        observation.get("status") != "selected"
        or distribution is None
        or distribution.platform != "windows"
        or (distribution.architecture, distribution.installation_owner)
        not in {("x86_64", "direct"), ("x86_64", "chocolatey"), ("arm64", "direct")}
        or observation["configuration_sha256"] != distribution.configuration_sha256
    ):
        raise DesktopServiceError("update_selection_changed")
    candidate = observation["candidate"]
    from branespace.app.runtime.inspection.chocolatey_version import package_version

    suffix = "payload.json"
    maximum = 4096
    if distribution.installation_owner == "chocolatey":
        version = package_version(candidate["version"], candidate["revision"])
        if candidate["package_version"] != version:
            raise DesktopServiceError("update_selection_changed")
        suffix = f"chocolatey/branespace.{version}.nupkg"
        maximum = 16 * 1024 * 1024
    expected = (
        f"/downloads/windows/{distribution.channel}/{candidate['version']}/"
        f"{distribution.architecture}/{candidate['revision']}/{suffix}"
    )
    delivery = candidate["delivery"]
    if delivery["path"] != expected or not 0 < delivery["bytes"] <= maximum:
        raise DesktopServiceError("update_selection_changed")
    coordinates = [
        distribution.configuration_sha256,
        candidate["version"],
        candidate["revision"],
        candidate["compatibility_sha256"].removeprefix("sha256:"),
        delivery["sha256"].removeprefix("sha256:"),
        delivery["bytes"],
    ]
    return base64.b64encode(json.dumps(coordinates, separators=(",", ":")).encode()).decode()


def _elevate_application_update(resources: Path, selection: str) -> str:
    """Ask the Windows broker to run installed code outside this desktop's job.

    A live independent process confirms dispatch. The updater separately
    waits for this exact desktop process to exit before acquiring files.
    """
    import ctypes as c
    import os
    import subprocess

    from branespace.app.runtime.inspection.windows_job import updater_is_independent

    class ExecuteInfo(c.Structure):
        _fields_ = [
            ("size", c.c_uint32),
            ("mask", c.c_uint32),
            ("window", c.c_void_p),
            ("verb", c.c_wchar_p),
            ("file", c.c_wchar_p),
            ("parameters", c.c_wchar_p),
            ("directory", c.c_wchar_p),
            ("show", c.c_int32),
            ("instance", c.c_void_p),
            ("id_list", c.c_void_p),
            ("class_name", c.c_wchar_p),
            ("class_key", c.c_void_p),
            ("hot_key", c.c_uint32),
            ("icon", c.c_void_p),
            ("process", c.c_void_p),
        ]

    _user, _local, system = desktop_context()
    shell = c.WinDLL("shell32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    ole = c.WinDLL("ole32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [c.POINTER(ExecuteInfo)]
    shell.ShellExecuteExW.restype = c.c_int32
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = c.c_void_p
    kernel.GetProcessTimes.argtypes = [c.c_void_p] + [c.POINTER(c.c_uint64)] * 4
    kernel.GetProcessTimes.restype = c.c_int32
    kernel.CloseHandle.argtypes = [c.c_void_p]
    kernel.CloseHandle.restype = c.c_int32
    ole.CoInitializeEx.argtypes = [c.c_void_p, c.c_uint32]
    ole.CoInitializeEx.restype = c.c_int32
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    started, exited, kernel_time, user_time = (c.c_uint64() for _ in range(4))
    if not kernel.GetProcessTimes(
        kernel.GetCurrentProcess(),
        c.byref(started),
        c.byref(exited),
        c.byref(kernel_time),
        c.byref(user_time),
    ):
        raise OSError("Desktop process identity is unavailable")
    arguments = [
        "-NoLogo",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(resources / "desktop/update.ps1"),
        "-Selection",
        selection,
        "-DesktopProcess",
        str(os.getpid()),
        "-DesktopStarted",
        str(started.value),
        "-Interactive",
    ]
    info = ExecuteInfo(
        size=c.sizeof(ExecuteInfo),
        mask=0x40 | 0x100 | 0x400,
        verb="runas",
        file=str(system / "WindowsPowerShell/v1.0/powershell.exe"),
        parameters=subprocess.list2cmdline(arguments),
        directory=str(system),
        show=1,
    )
    if ole.CoInitializeEx(None, 2) not in (0, 1):
        raise OSError("Windows elevation broker is unavailable")
    try:
        if not shell.ShellExecuteExW(c.byref(info)):
            if c.get_last_error() == 1223:  # ERROR_CANCELLED: no installer was launched.
                return "cancelled"
            raise OSError("Windows did not confirm the updater launch")
        try:
            independent = updater_is_independent(info.process)
        except OSError:
            independent = None
        if independent is None:
            return "unconfirmed"
        return "launched" if independent else "blocked"
    finally:
        if info.process:
            kernel.CloseHandle(info.process)
        ole.CoUninitialize()


def launch_application_update(resources: Path, *, expected_proposal: str | None) -> dict:
    """Explicit desktop Update dispatch; never report an installation as complete."""
    try:
        selection = _application_update_selection(resources, expected_proposal)
        status = _elevate_application_update(resources, selection)
    except DesktopServiceError, OSError, ValueError, TypeError:
        status = "failed"
    return {"state": "update_launch", "status": status}
