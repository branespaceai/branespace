"""Saved-registration custody and the same-user native package inventory client.

Private snapshots neither discover other OS users nor prove runtime settlement.
The native client sends only this user's inert registration coordinates to the
native inventory; Python never opens its shared files or another user's home.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import sys
import threading
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.desktop import launchd, systemd, windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    directory,
    json_bytes,
    locked,
    read_bytes,
    read_json,
    registration_locked,
    write_bytes,
)
from branespace.app.runtime.desktop.inputs import directory as application_directory
from branespace.app.runtime.desktop.selection import (
    DesktopSelection,
    ServicePaths,
    parse,
    require_no_login_definition,
    update_only,
    workspace_definition,
)

_LABEL = re.compile(r"ai\.branespace\.desktop\.[0-9a-f]{24}")
_RELEASE_PATHS = (
    "compatibility_record_path",
    "compatibility_lock_path",
    "shell_archive_path",
    "core_wheel_path",
    "integration_contract_path",
)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _startup_definition(paths: ServicePaths, selection: DesktopSelection):
    if paths.platform == "linux":
        return paths.unit, systemd.definition(paths, selection)
    if paths.platform == "darwin":
        return paths.plist, launchd.definition(paths, selection)
    raise DesktopServiceError("registration_inventory_unavailable")


def _registration_facts(paths: ServicePaths, selection: DesktopSelection, owner: str):
    # The public record locates the same OS user, workspace and installed entry
    # in either login mode. The private snapshot separately binds the actual
    # login definition or the positive, no-login workspace definition.
    return (
        "branespace.windows_package_consumer.v1"
        if paths.platform == "win32"
        else "branespace.package_consumer.v1",
        owner,
        paths.label,
        selection.installation_id,
        _digest(json_bytes(selection.payload())),
        _digest(
            windows.definition(paths, selection)
            if paths.platform == "win32"
            else _startup_definition(paths, selection)[1]
        ),
    )


class SharedPackageRegistration:
    """Exact same-user facts; OS custody and cross-user enumeration stay native.

    Callers hold private registration/operator custody around mutations. The
    native child retains application and inventory leases while doing one CAS.
    A preparing/retiring record prevents package coordination between those
    short operations. No command here authorizes application replacement.
    """

    def __init__(
        self,
        command: Path,
        paths: ServicePaths,
        selection: DesktopSelection,
        *,
        retirement_prefix: bytes | None = None,
    ):
        self._retirement_prefix = retirement_prefix
        if retirement_prefix is not None:
            from .application_guard import windows_retirement_prefix

            if paths.platform != "win32":
                raise DesktopServiceError("invalid_application_retirement")
            windows_retirement_prefix(retirement_prefix, command.parents[1])
        self._command = command
        self._registration = paths.label
        self._platform = paths.platform
        self._system = windows._native_paths()[2] if paths.platform == "win32" else None
        self._facts = _registration_facts(paths, selection, self._process_owner())

    def _process_owner(self) -> str:
        if self._platform != "win32":
            return str(os.getuid())
        if self._retirement_prefix is not None:
            # The ordinary owner is checked by the OS here and by the dedicated
            # native CAS. The ordinary owner opcode is blocked by the hold.
            return windows.user_sid()
        code, raw = self._request("owner")
        if (
            code != 1
            or re.fullmatch(rb"S-1-(?:[0-9]+-){1,15}[0-9]+", raw) is None
            or len(raw) >= 184
        ):
            raise DesktopServiceError("package_registration_unavailable")
        return raw.decode("ascii")

    @classmethod
    def for_selection(
        cls, paths: ServicePaths, selection: DesktopSelection, *, retirement_prefix=None
    ):
        if retirement_prefix is not None and paths.platform != "win32":
            raise DesktopServiceError("invalid_application_retirement")
        if paths.platform == "win32":
            from branespace.app.runtime.desktop import inputs_windows

            service = windows._task_executable(selection.interpreter)
            application = service.parents[1]
            if not inputs_windows.shared_directory(application):
                return None
            if selection.spec.compatibility_record_path.parent.parent != application:
                raise DesktopServiceError("invalid_app_bundle")
            command = service.with_name("Branespace.exe")
            windows._require_task_inputs(selection.interpreter, service)
            if not inputs_windows.read_bytes(command, 16 * 1024 * 1024).startswith(b"MZ"):
                raise DesktopServiceError("invalid_app_bundle")
            return cls(command, paths, selection, retirement_prefix=retirement_prefix)
        if paths.platform not in {"linux", "darwin"}:
            return None
        manager = systemd if paths.platform == "linux" else launchd
        command = manager._native_launcher(selection)
        if command is None:
            return None
        try:
            application = command.parents[1 if paths.platform == "linux" else 2]
            application_directory(application)
            if application.lstat().st_uid != 0:
                # A direct installation belongs to the current OS user and is
                # governed by the private registration snapshot below.
                return None
            if os.getuid() == 0:
                raise DesktopServiceError("desktop_user_required")
            manager._require_launch_inputs(selection)
        except OSError as error:
            raise DesktopServiceError("package_registration_unavailable") from error
        return cls(command, paths, selection)

    def _record(self, state: str | None) -> bytes:
        if state is None:
            return b""
        if state not in {"preparing", "active", "retiring"}:
            raise DesktopServiceError("package_registration_incomplete")
        return ("\n".join((*self._facts, state)) + "\n").encode("ascii")

    def _request(self, *arguments: str, payload: bytes = b"") -> tuple[int, bytes]:
        context = (
            {
                "env": {"SYSTEMROOT": str(self._system.parent), "PATH": str(self._system)},
                "cwd": str(self._system),
                "creationflags": 0x08000000,
            }
            if self._platform == "win32"
            else {"env": {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, "cwd": "/"}
        )
        try:
            result = subprocess.run(
                [str(self._command), "--branespace-package-consumers", *arguments],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **context,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            # A timed-out/failed acknowledgment can follow a committed CAS.
            # Retain the record and let a later explicit operation observe it.
            raise DesktopServiceError("service_operation_unverified") from error
        code, separator, body = result.stdout.partition(b"\n")
        if result.returncode or not separator or len(result.stdout) > 515:
            raise DesktopServiceError("service_operation_unverified")
        failure = {
            b"-1": "package_registration_unavailable",
            b"-2": "service_busy",
            b"-3": "registration_changed",
            b"-4": "update_incomplete",
            b"-5": "package_registration_incomplete",
        }
        if code in failure and not body:
            raise DesktopServiceError(failure[code])
        if code not in {b"1", b"2"}:
            raise DesktopServiceError("service_operation_unverified")
        return int(code), body

    def _observe(self) -> str | None:
        code, body = self._request("observe", self._registration)
        if code == 2 and not body:
            return None
        if code == 1:
            for state in ("preparing", "active", "retiring"):
                if body == self._record(state):
                    return state
        raise DesktopServiceError("registration_changed")

    def phase(self) -> str | None:
        """Observe exact registration progress without changing its authority."""
        try:
            return self._observe()
        except DesktopServiceError as error:
            if str(error) != "package_registration_incomplete":
                raise
            return "interrupted"

    def _observe_for_explicit_retry(self) -> str | None:
        current = self.phase()
        if current != "interrupted":
            return current
        # Only explicit install/removal reaches here. The native owner can
        # discard a known unpublished prefix, never promote it or infer success.
        facts = self._record("preparing")
        if self._request("discard-pending", str(len(facts)), payload=facts) not in {
            (1, b""),
            (2, b""),
        }:
            raise DesktopServiceError("service_operation_unverified")
        return self._observe()

    def _change(self, before: str | None, after: str | None) -> None:
        old, new = self._record(before), self._record(after)
        prefix = self._retirement_prefix
        if prefix is not None:
            if (before, after) not in {("active", "retiring"), ("retiring", None)}:
                raise DesktopServiceError("invalid_application_retirement")
            reply = self._request(
                "retire-reserved",
                str(len(prefix)),
                str(len(old)),
                str(len(new)),
                payload=prefix + old + new,
            )
        else:
            reply = self._request("change", str(len(old)), str(len(new)), payload=old + new)
        if reply != (1, b""):
            raise DesktopServiceError("service_operation_unverified")

    def prepare(self) -> None:
        current = self._observe_for_explicit_retry()
        if current is None:
            self._change(None, "preparing")
        elif current not in {"preparing", "active"}:
            raise DesktopServiceError("package_registration_incomplete")
        # An explicit install can finish an exact interrupted preparation. It
        # still writes/verifies the private selection and OS startup definition.

    def activate(self) -> None:
        current = self._observe()
        if current == "preparing":
            self._change("preparing", "active")
        elif current != "active":
            raise DesktopServiceError("package_registration_incomplete")

    def require_active(self) -> None:
        phase = self._observe()
        if phase == "retiring":
            raise DesktopServiceError("package_registration_retiring")
        if phase != "active":
            raise DesktopServiceError("package_registration_incomplete")

    def publish_replacement(self, replacement: SharedPackageRegistration) -> None:
        """One same-user CAS after the owning update verifies file completion.

        The caller retains private registration/storage custody and the selected
        update journal. Only release selection may change here. A later explicit
        continuation can observe an already committed result after a lost reply;
        this call never repairs a partial write or retries an uncertain mutation.
        """
        if (
            type(replacement) is not SharedPackageRegistration
            or self._command != replacement._command
            or self._facts[:4] != replacement._facts[:4]
            or self._facts[5:] != replacement._facts[5:]
            or self._facts[1] != self._process_owner()
        ):
            raise DesktopServiceError("registration_changed")
        old, new = self._record("active"), replacement._record("active")
        current = self._request("observe", self._registration)
        if current == (1, new):
            # Reinstall and an already committed publication need only exact
            # readback; neither issues a redundant compare-and-swap.
            pass
        elif current == (1, old):
            if self._request("change", str(len(old)), str(len(new)), payload=old + new) != (1, b""):
                raise DesktopServiceError("service_operation_unverified")
        else:
            raise DesktopServiceError("registration_changed")
        replacement.require_active()

    def retirement_custody(self):
        from contextlib import nullcontext

        from .application import windows_update_reservation
        from .application_guard import windows_retirement_prefix

        if self._retirement_prefix is None:
            return nullcontext()
        application = self._command.parents[1]
        operation, digest = windows_retirement_prefix(self._retirement_prefix, application)
        return windows_update_reservation(application, operation, digest)

    def retire(self) -> None:
        if self._retirement_prefix is not None:
            self._change("active", "retiring")
            return
        current = self._observe_for_explicit_retry()
        if current is None:
            # A previous removal may have committed before its acknowledgment
            # was lost. Retain inventory custody while the explicit retry
            # re-verifies retirement of the exact private OS definition.
            self._change(None, "preparing")
            current = "preparing"
        if current in {"preparing", "active"}:
            self._change(current, "retiring")
        elif current != "retiring":
            raise DesktopServiceError("package_registration_incomplete")

    def remove_retired(self) -> None:
        if self._retirement_prefix is None and self._observe() != "retiring":
            raise DesktopServiceError("package_registration_incomplete")
        self._change("retiring", None)


@dataclass(frozen=True, slots=True)
class RegisteredConsumer:
    paths: ServicePaths
    selection: DesktopSelection
    definition_sha256: str

    def evidence(self) -> dict[str, object]:
        # The shared/native inventory must never receive a home, command or
        # credential from this private selection. Only bounded coordinates.
        return {
            "registration_id": self.paths.label,
            "installation_id": self.selection.installation_id,
            "selection_sha256": _digest(json_bytes(self.selection.payload())),
            "definition_sha256": self.definition_sha256,
        }


def _names(root: Path) -> tuple[str, ...]:
    names = []
    with os.scandir(root) as entries:
        for entry in entries:
            if len(names) >= 1024:
                raise DesktopServiceError("registration_inventory_unavailable")
            names.append(entry.name)
    return tuple(sorted(names))


def _capture(anchor: ServicePaths, application: Path, pending_update=None):
    root = anchor.directory.parent
    directory(root, private=True)
    if pending_update is None:
        application_directory(application)
    else:
        from .application import require_windows_recovery_application

        require_windows_recovery_application(application, pending_update)
    known, consumers = set(), []
    for name in _names(root):
        if name == ".coordination":
            continue
        if _LABEL.fullmatch(name) is None:
            raise DesktopServiceError("registration_inventory_unavailable")
        entry = root / name
        directory(entry, private=True)
        try:
            selected = parse(read_json(entry / "selection.json"))
        except FileNotFoundError:
            # An interrupted unpublished entry or retired operator directory
            # is harmless only if it has no saved startup definition below.
            if (entry / "update-only.json").is_symlink() or (entry / "update-only.json").exists():
                raise DesktopServiceError("registration_changed") from None
            continue
        paths = ServicePaths(
            selected.spec.app_home, anchor.user_home, anchor.platform, anchor.local_state_home
        )
        if paths.directory != entry:
            raise DesktopServiceError("registration_changed")
        known.add(name)
        references = (
            selected.interpreter,
            *(getattr(selected.spec, field) for field in _RELEASE_PATHS),
            *selected.spec.plugin_source_roots,
        )
        # Resolving a reference is classification only. Aliased inputs must not
        # hide a consumer; their ordinary release admission still rejects them.
        if not any(
            path.is_relative_to(application) or path.resolve().is_relative_to(application)
            for path in references
        ):
            continue
        if paths.home.is_relative_to(application):
            raise DesktopServiceError("registration_changed")
        selected.require_home()
        if update_only(paths, selected):
            require_no_login_definition(paths, selected)
            raw = workspace_definition(paths, selected)
        elif anchor.platform == "win32":
            windows.WindowsUserTask(paths).require_definition(selected)
            raw = windows.definition(paths, selected)
        else:
            startup_file, expected = _startup_definition(paths, selected)
            try:
                raw = read_bytes(startup_file)
            except OSError as error:
                raise DesktopServiceError("registration_changed") from error
            if raw != expected:
                raise DesktopServiceError("registration_changed")
        consumers.append(RegisteredConsumer(paths, selected, _digest(raw)))
    if anchor.platform == "win32":
        if set(windows.task_names(anchor)) - known:
            raise DesktopServiceError("registration_changed")
        return tuple(consumers)
    # Saved orphan startup entries cannot disappear from an update merely because
    # their private selection was lost. Live manager state remains a separate
    # check by the installation owner before it prepares an update.
    startup_root = (anchor.unit if anchor.platform == "linux" else anchor.plist).parent
    suffix = ".service" if anchor.platform == "linux" else ".plist"
    try:
        directory(startup_root)
    except FileNotFoundError:
        if consumers and all(update_only(item.paths, item.selection) for item in consumers):
            return tuple(consumers)
        raise
    for name in _names(startup_root):
        if (
            name.startswith("ai.branespace.desktop.")
            and name.endswith(suffix)
            and (
                _LABEL.fullmatch(name[: -len(suffix)]) is None or name[: -len(suffix)] not in known
            )
        ):
            raise DesktopServiceError("registration_changed")
    return tuple(consumers)


def retain_package_records(path: Path, records: tuple[bytes, ...]) -> None:
    """Retain the root-supplied public inventory for explicit same-user repair.

    Its digest is bound by the native completion receipt. It contains no private
    home, credential or executable command. Keep the native 4096-record bound
    without widening the ordinary 64-KiB service-file reader.
    """
    directory(path.parent, private=True)
    if (
        type(records) is not tuple
        or not 1 <= len(records) <= 4096
        or any(
            type(raw) is not bytes
            or not 0 < len(raw) < 512
            or len(raw.split(b"\n")) != 8
            or not raw.endswith(b"\n")
            for raw in records
        )
    ):
        raise DesktopServiceError("invalid_update_registration")
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
    )
    with os.fdopen(descriptor, "wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        for raw in records:
            stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    from branespace.app.runtime.desktop.bundles import sync_directory

    sync_directory(path.parent)


def read_package_records(path: Path) -> tuple[bytes, ...]:
    directory(path.parent, private=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink != 1
            or not 0 < before.st_size < 4096 * 512
        ):
            raise DesktopServiceError("unsafe_service_file")
        records = []
        while first := stream.readline(512):
            raw = first + b"".join(stream.readline(512) for _ in range(6))
            if (
                len(records) >= 4096
                or not 0 < len(raw) < 512
                or len(raw.split(b"\n")) != 8
                or not raw.endswith(b"\n")
            ):
                raise DesktopServiceError("invalid_update_registration")
            records.append(raw)
        after, named = os.fstat(stream.fileno()), path.lstat()
        fields = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
        if any(
            getattr(before, key) != getattr(value, key)
            for value in (after, named)
            for key in fields
        ):
            raise DesktopServiceError("registration_changed")
    return tuple(records)


class RegistrationSnapshot:
    def __init__(self, anchor, application, consumers, pending_update=None):
        self._anchor, self._application, self._consumers = anchor, application, consumers
        self._current_consumers, self._pending_update = consumers, pending_update
        self._owner = (os.getpid(), threading.current_thread())
        self._active = True
        self._digest = self._fingerprint(consumers)

    def _fingerprint(self, consumers):
        return _digest(
            json_bytes(
                {
                    **(
                        {
                            "schema": "branespace.windows_desktop_consumer_snapshot.v1",
                            "user_profile": str(self._anchor.user_home),
                            "local_state": str(self._anchor.local_state_home),
                        }
                        if self._anchor.platform == "win32"
                        else {
                            "schema": "branespace.desktop_consumer_snapshot.v1",
                            "uid": os.getuid(),
                        }
                    ),
                    "application": str(self._application),
                    "consumers": [consumer.evidence() for consumer in consumers],
                }
            )
        )

    @property
    def consumers(self) -> tuple[RegisteredConsumer, ...]:
        return self._consumers

    @property
    def sha256(self) -> str:
        return self._digest

    def require_current(self) -> None:
        if not self._active or (os.getpid(), threading.current_thread()) != self._owner:
            raise DesktopServiceError("registration_inventory_unavailable")
        if self._fingerprint(
            _capture(self._anchor, self._application, self._pending_update)
        ) != self._fingerprint(self._current_consumers):
            raise DesktopServiceError("registration_changed")

    def require_package_intent(self, intent, records: tuple[bytes, ...]) -> None:
        """Bind this private inventory to the installer's original public digest.

        Records contain no other user's home or data. The full native inventory
        binds the shared intent; its current-UID subset must exactly describe our
        original selections, even after our own private publication advances.
        This check grants no settlement, replacement or completion authority.
        """
        from .application_guard import ApplicationUpdateIntent

        self.require_current()
        if (
            sys.platform not in {"darwin", "linux"}
            or self._anchor.platform != sys.platform
            or os.getuid() == 0
            or os.getuid() != os.geteuid()
            or os.getgid() != os.getegid()
            or type(intent) is not ApplicationUpdateIntent
            or not intent.package_owned
            or intent.application != self._application
            or self._application.lstat().st_uid != 0
            or type(records) is not tuple
            or not 1 <= len(records) <= 4096
        ):
            raise DesktopServiceError("invalid_update_registration")
        ordered, owned = {}, []
        for raw in records:
            if type(raw) is not bytes or not 0 < len(raw) < 512:
                raise DesktopServiceError("registration_changed")
            fields = raw.split(b"\n")
            if (
                len(fields) != 8
                or fields[-1] != b""
                or fields[0] != b"branespace.package_consumer.v1"
                or re.fullmatch(rb"[1-9][0-9]{0,9}", fields[1]) is None
                or not 0 < int(fields[1]) < 2**32 - 1
                or re.fullmatch(rb"ai\.branespace\.desktop\.[0-9a-f]{24}", fields[2]) is None
                or re.fullmatch(
                    rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                    fields[3],
                )
                is None
                or any(re.fullmatch(rb"[0-9a-f]{64}", fields[index]) is None for index in (4, 5))
                or fields[6] != b"active"
            ):
                raise DesktopServiceError("registration_changed")
            key = int(fields[1]), fields[2]
            if key in ordered:
                raise DesktopServiceError("registration_changed")
            ordered[key] = raw
            if key[0] == os.getuid():
                owned.append(raw)
        digest = _digest(
            b"branespace.package_consumers.v1\n" + b"".join(ordered[key] for key in sorted(ordered))
        )
        expected = []
        for consumer in self.consumers:
            shared = SharedPackageRegistration.for_selection(consumer.paths, consumer.selection)
            relative = (
                "bin/branespace" if sys.platform == "linux" else "Contents/MacOS/BranespaceCLI"
            )
            if shared is None or shared._command != self._application / relative:
                raise DesktopServiceError("registration_changed")
            expected.append(shared._record("active"))
        if (
            digest != intent.registrations_sha256
            or not expected
            or sorted(owned) != sorted(expected)
        ):
            raise DesktopServiceError("registration_changed")

    def _publish_selection(self, consumer, replacement):
        """Only the normal-update owner calls this after release/storage checks.

        Keep the inspected inventory digest immutable. Advance the live expected
        selections after each exact write so a multi-instance operation retains
        registration exclusion without accepting unrelated inventory drift.
        """
        self.require_current()
        if consumer not in self._current_consumers:
            raise DesktopServiceError("registration_changed")
        if update_only(consumer.paths, replacement):
            definition = workspace_definition(consumer.paths, replacement)
        elif consumer.paths.platform == "win32":
            definition = windows.definition(consumer.paths, replacement)
        else:
            definition = _startup_definition(consumer.paths, replacement)[1]
        if _digest(definition) != consumer.definition_sha256:
            raise DesktopServiceError("registration_changed")
        expected = tuple(
            RegisteredConsumer(item.paths, replacement, item.definition_sha256)
            if item == consumer
            else item
            for item in self._current_consumers
        )
        try:
            write_bytes(consumer.paths.selection, json_bytes(replacement.payload()), replace=True)
        finally:
            # An fsync/acknowledgement failure can follow an atomic replacement.
            # Recognize only these exact bytes; never replay an uncertain write
            # or accept an unrelated consumer change as our own publication.
            if self._capture_matches(expected):
                self._current_consumers = expected

    def _capture_matches(self, consumers):
        return self._fingerprint(
            _capture(self._anchor, self._application, self._pending_update)
        ) == self._fingerprint(consumers)

    def retire(self, consumer: RegisteredConsumer, *, retirement_prefix=None) -> None:
        """Retire one settled consumer while retaining the private inventory lease.

        The coordinator must already hold its runtime/runner custody and prove
        native service settlement. The native parent releases the public registry
        lease before this call; the ordinary-user removal owns its exact CAS.
        """
        from branespace.app.runtime.desktop.management import _remove_registration

        self.require_current()
        if consumer not in self._current_consumers:
            raise DesktopServiceError("registration_changed")
        expected = tuple(item for item in self._current_consumers if item != consumer)
        try:
            if retirement_prefix is None:
                _remove_registration(consumer.paths)
            else:
                _remove_registration(consumer.paths, retirement_prefix=retirement_prefix)
        finally:
            # Exact absence can follow a lost private file-removal acknowledgement.
            # Do not replay the operation or accept any unrelated inventory drift.
            if self._capture_matches(expected):
                self._current_consumers = expected


@contextmanager
def registered_consumers(anchor: ServicePaths, application: Path, *, pending_update=None):
    """Hold the current user's saved selections, including stopped instances.

    Call require_current immediately before the owning operation uses the digest.
    No package mutation, startup, storage admission or complete inventory claim
    follows from this snapshot alone. The shared package inventory is separate.
    """
    if anchor.platform == "win32":
        if sys.platform != "win32" or windows.user_paths() != (
            anchor.user_home,
            anchor.local_state_home,
        ):
            raise DesktopServiceError("registration_inventory_unavailable")
    elif (
        anchor.platform not in {"darwin", "linux"}
        or os.name != "posix"
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("registration_inventory_unavailable")
    if pending_update is not None and (
        anchor.platform != "win32" or type(pending_update) is not tuple or len(pending_update) != 2
    ):
        raise DesktopServiceError("invalid_application_update")
    if (
        not application.is_absolute()
        or application.resolve(strict=pending_update is None) != application
    ):
        raise DesktopServiceError("invalid_app_bundle")
    with registration_locked(anchor.directory.parent), ExitStack() as custody:
        consumers = _capture(anchor, application, pending_update)
        for consumer in consumers:
            custody.enter_context(locked(consumer.paths.directory / "operator.lock"))
        snapshot = RegistrationSnapshot(anchor, application, consumers, pending_update)
        try:
            snapshot.require_current()
            yield snapshot
        finally:
            snapshot._active = False


@contextmanager
def registered_package_consumers(
    anchor: ServicePaths, application: Path, records: tuple[bytes, ...]
):
    """Match a native package snapshot to this OS user's private registrations.

    The native installation owner retains the shared inventory lease. This
    same-user side never opens that inventory, so it cannot deadlock on its
    parent's lease. It returns private objects only to its own coordinator;
    matching records alone proves neither idle work nor replacement readiness.
    """
    if (
        anchor.platform not in {"linux", "darwin", "win32"}
        or sys.platform != anchor.platform
        or type(records) is not tuple
        or not 1 <= len(records) <= 1024
        or any(type(raw) is not bytes or not 0 < len(raw) < 512 for raw in records)
    ):
        raise DesktopServiceError("registration_inventory_unavailable")
    owner = None
    if anchor.platform == "win32":
        from branespace.app.runtime.desktop.inputs_windows import shared_directory

        if not shared_directory(application):
            raise DesktopServiceError("registration_inventory_unavailable")
        owner = windows.user_sid()
        # Reject inert shape/identity failures before opening private selections
        # or repeatedly querying Task Scheduler. Exact private matching below
        # still decides whether any well-formed record is current.
        labels = set()
        for raw in records:
            fields = raw.split(b"\n")
            if (
                len(fields) != 8
                or fields[0] != b"branespace.windows_package_consumer.v1"
                or fields[1] != owner.encode("ascii")
                or re.fullmatch(rb"ai\.branespace\.desktop\.[0-9a-f]{24}", fields[2]) is None
                or re.fullmatch(
                    rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", fields[3]
                )
                is None
                or any(re.fullmatch(rb"[0-9a-f]{64}", fields[i]) is None for i in (4, 5))
                or fields[6:] != [b"active", b""]
                or fields[2] in labels
            ):
                raise DesktopServiceError("registration_changed")
            labels.add(fields[2])
    elif application.lstat().st_uid != 0:
        raise DesktopServiceError("registration_inventory_unavailable")
    with registered_consumers(anchor, application) as snapshot:
        observed = []
        for consumer in snapshot.consumers:
            if anchor.platform == "win32":
                selected = consumer.selection
                if (
                    windows._task_executable(selected.interpreter)
                    != application / "bin/BranespaceService.exe"
                    or selected.spec.compatibility_record_path.parent.parent != application
                ):
                    raise DesktopServiceError("registration_changed")
                # The native parent may hold the application images and public
                # registry. Reconstruct only our private facts; do not launch an
                # app entry or reopen that registry through the native client.
                facts = _registration_facts(consumer.paths, selected, owner)
                observed.append(("\n".join((*facts, "active")) + "\n").encode("ascii"))
                continue
            shared = SharedPackageRegistration.for_selection(consumer.paths, consumer.selection)
            entry = (
                "bin/branespace" if anchor.platform == "linux" else "Contents/MacOS/BranespaceCLI"
            )
            if shared is None or shared._command != application / entry:
                raise DesktopServiceError("registration_changed")
            observed.append(shared._record("active"))
        if sorted(observed) != sorted(records):
            raise DesktopServiceError("registration_changed")
        snapshot.require_current()
        yield snapshot


def _package_owner_records(body: bytes):
    if sys.platform == "win32":
        owner = windows.user_sid().encode("ascii")
        user, local = windows.user_paths()
        registry = local / "branespace/desktop"
        schema = b"branespace.windows_package_consumer.v1"
    elif sys.platform in {"linux", "darwin"}:
        import pwd

        owner = str(os.getuid()).encode("ascii")
        user, local = Path(pwd.getpwuid(os.getuid()).pw_dir), None
        directory(user)
        registry = user / (
            ".local/state/branespace/desktop"
            if sys.platform == "linux"
            else "Library/Application Support/branespace/desktop"
        )
        schema = b"branespace.package_consumer.v1"
    else:
        raise DesktopServiceError("registration_inventory_unavailable")
    lines = body.split(b"\n")
    if lines[-1] or (len(lines) - 1) % 7 or not 1 <= (len(lines) - 1) // 7 <= 1024:
        raise DesktopServiceError("registration_inventory_unavailable")
    records = tuple(
        b"\n".join(lines[index : index + 7]) + b"\n" for index in range(0, len(lines) - 1, 7)
    )
    for record in records:
        fields = record.splitlines()
        if (
            len(record) >= 512
            or len(fields) != 7
            or fields[0] != schema
            or fields[1] != owner
            or fields[-1] != b"active"
            or _LABEL.fullmatch(fields[2].decode("ascii")) is None
        ):
            raise DesktopServiceError("registration_changed")
    label = records[0].splitlines()[2].decode("ascii")
    selected = parse(read_json(registry / label / "selection.json"))
    return ServicePaths(selected.spec.app_home, user, sys.platform, local), records


def inspect_package_owner(application: Path, raw: bytes, *, preflight: bool = False) -> bytes:
    """Closed, read-only same-user endpoint for native package inspection.

    No home or command arrives from the installer. Derive the account home from
    native account data and validate the exact private inventory there. Candidate
    preflight additionally carries the installed application's public path; its
    runtime/release and selected storage are checked under this ordinary UID.
    Output contains only a digest of the already-public native request body.
    """
    if type(raw) is not bytes or len(raw) > 512 * 1024 + 8192:
        raise DesktopServiceError("registration_inventory_unavailable")
    if sys.platform == "win32":
        windows.user_sid()  # Native process identity; elevated callers are refused.
    elif (
        sys.platform not in {"linux", "darwin"}
        or os.getuid() == 0
        or os.getuid() != os.geteuid()
        or os.getgid() != os.getegid()
    ):
        raise DesktopServiceError("registration_inventory_unavailable")
    header, separator, body = raw.partition(b"\n")
    expected = (
        b"branespace.package_owner_preflight.v1"
        if preflight
        else b"branespace.package_owner_inspect.v1"
    )
    if not separator or header != expected:
        raise DesktopServiceError("registration_inventory_unavailable")
    if preflight:
        from uuid import uuid4

        from branespace.app.runtime.desktop.application import app_spec

        from .direct_update import inspect_package_update

        location, separator, records_body = body.partition(b"\n")
        if not separator or not location or any(byte < 32 or byte == 127 for byte in location):
            raise DesktopServiceError("invalid_app_bundle")
        anchor, records = _package_owner_records(records_body)
        with inspect_package_update(
            anchor,
            Path(location.decode("utf-8")),
            app_spec(
                application / "Contents/Resources" if sys.platform == "darwin" else application,
                anchor.home,
            ),
            records,
            update_id=str(uuid4()),
        ) as (snapshot, _plans):
            snapshot.require_current()
    else:
        anchor, records = _package_owner_records(body)
        with registered_package_consumers(anchor, application, records) as snapshot:
            snapshot.require_current()
    return b"1\n" + hashlib.sha256(body).hexdigest().encode("ascii") + b"\n"


@contextmanager
def _owner_preflight_temporary(*, purpose="package-preflight"):
    """Private scratch for this single-use native Windows child only.

    Neither inherited environment nor the shared application chooses SQLite's
    temporary-file location. An interrupted child may leave its private scratch
    directory; no uncertain output or arbitrary directory is recursively removed.
    """
    import tempfile
    from uuid import uuid4

    windows.user_sid()
    _user, local = windows.user_paths()
    if purpose not in {"package-preflight", "package-update", "package-removal"}:
        raise DesktopServiceError("invalid_application_update")
    scratch = local / "branespace/temporary" / (purpose + "-" + uuid4().hex)
    windows.private_directory(scratch, create=True)
    previous = {name: os.environ.get(name) for name in ("TEMP", "TMP")}
    prior_directory = tempfile.tempdir
    try:
        with windows.retained_directory(scratch):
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


def _inspection_main() -> int:
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in {
            "--package-owner-inspect",
            "--package-owner-preflight",
        }:
            raise DesktopServiceError("registration_inventory_unavailable")
        raw = sys.stdin.buffer.read(512 * 1024 + 8193)
        preflight = sys.argv[1] == "--package-owner-preflight"
        with ExitStack() as stack:
            if preflight and sys.platform == "win32":
                stack.enter_context(_owner_preflight_temporary())
            response = inspect_package_owner(Path(sys.argv[2]), raw, preflight=preflight)
    except Exception:
        response = b"-1\n"
    sys.stdout.buffer.write(response)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(_inspection_main())
