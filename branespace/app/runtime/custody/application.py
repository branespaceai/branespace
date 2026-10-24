"""Keep a native application lease in explicitly spawned children.

This descriptor is operational custody, not release authentication or authority
for data, effects, installation or storage maintenance. It never enters a plugin
request. Source/venv launches have no packaged lease to propagate.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from contextlib import contextmanager

LEASE_ENV = "BRANESPACE_APPLICATION_LEASE"
_IDENTITY = re.compile(r"([0-9]{1,10}):([0-9]{1,20}):([0-9]{1,20})\Z", re.ASCII)
_MACHO = {
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xca\xfe\xba\xbf",
    b"\xbf\xba\xfe\xca",
}


class ApplicationCustodyError(RuntimeError):
    """An installed process cannot prove its inherited application-file lease."""


def application_child(environment: dict[str, str], *, descriptors: tuple[int, ...] = ()) -> dict:
    """Return an explicit Popen environment/FD allowlist without mutating callers."""
    child_environment = dict(environment)
    child_environment.pop(LEASE_ENV, None)
    identity = os.environ.get(LEASE_ENV)
    if identity is None:
        return {"env": child_environment, "pass_fds": descriptors}
    match = _IDENTITY.fullmatch(identity)
    if sys.platform not in {"darwin", "linux"} or match is None:
        raise ApplicationCustodyError("The native application lease is unavailable.")
    descriptor, device, inode = map(int, match.groups())
    device_limit = 2**32 if sys.platform == "darwin" else 2**64
    image_magic = _MACHO if sys.platform == "darwin" else {b"\x7fELF"}
    if not (3 <= descriptor <= 2**31 - 1 and device < device_limit and 0 < inode < 2**64):
        raise ApplicationCustodyError("The native application lease is unavailable.")
    try:
        import fcntl

        value = os.fstat(descriptor)
        if (
            (value.st_dev, value.st_ino) != (device, inode)
            or not stat.S_ISREG(value.st_mode)
            or value.st_nlink != 1
            or value.st_uid not in {0, os.getuid()}
            or value.st_mode & (stat.S_ISUID | stat.S_ISGID | 0o022)
            or not value.st_mode & 0o111
            or os.pread(descriptor, 4, 0) not in image_magic
        ):
            raise ApplicationCustodyError("The native application lease is unavailable.")
        # Reassert shared custody on the inherited open-file description. Never
        # open a replacement by path or adopt a reused descriptor's new identity.
        fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        os.set_inheritable(descriptor, False)
    except OSError as exc:
        raise ApplicationCustodyError("The native application lease is unavailable.") from exc
    child_environment[LEASE_ENV] = identity
    return {
        "env": child_environment,
        "pass_fds": tuple(dict.fromkeys((*descriptors, descriptor))),
    }


WINDOWS_LEASE_ENV = "BRANESPACE_WINDOWS_APPLICATION_LEASE"
_WINDOWS_IDENTITY = re.compile(r"([0-9]{1,19}):([0-9]{1,10}):([0-9]{1,20})\Z", re.ASCII)


class _WindowsLeaseApi:
    """Reassert custody over an inherited file object; never open its pathname."""

    def __init__(self):
        import ctypes as c

        if sys.platform != "win32" or c.sizeof(c.c_void_p) != 8:
            raise ApplicationCustodyError("The native application lease is unavailable.")

        class Information(c.Structure):
            _fields_ = [
                ("attributes", c.c_uint32),
                ("times", c.c_uint32 * 6),
                ("volume", c.c_uint32),
                ("size_high", c.c_uint32),
                ("size_low", c.c_uint32),
                ("links", c.c_uint32),
                ("index_high", c.c_uint32),
                ("index_low", c.c_uint32),
            ]

        self.c, self.Information = c, Information
        kernel = c.WinDLL("kernel32", use_last_error=True)
        for alias, name, arguments, result in (
            ("info", "GetFileInformationByHandle", [c.c_void_p, c.POINTER(Information)], c.c_int),
            ("kind", "GetFileType", [c.c_void_p], c.c_uint32),
            ("reopen", "ReOpenFile", [c.c_void_p, c.c_uint32, c.c_uint32, c.c_uint32], c.c_void_p),
            ("close", "CloseHandle", [c.c_void_p], c.c_int),
            (
                "name",
                "GetFinalPathNameByHandleW",
                [c.c_void_p, c.c_wchar_p, c.c_uint32, c.c_uint32],
                c.c_uint32,
            ),
            (
                "read",
                "ReadFile",
                [c.c_void_p, c.c_void_p, c.c_uint32, c.POINTER(c.c_uint32), c.c_void_p],
                c.c_int,
            ),
        ):
            function = getattr(kernel, name)
            function.argtypes, function.restype = arguments, result
            setattr(self, alias, function)

    def require_identity(self, handle, volume, index):
        info = self.Information()
        if (
            self.kind(handle) != 1
            or not self.info(handle, self.c.byref(info))
            or info.attributes & (0x10 | 0x400)
            or info.links != 1
            or (info.volume, (info.index_high << 32) | info.index_low) != (volume, index)
        ):
            raise ApplicationCustodyError("The native application lease is unavailable.")
        name = self.c.create_unicode_buffer(32768)
        size = self.name(handle, name, len(name), 0)
        if (
            not 0 < size < len(name)
            or not name.value.startswith("\\\\?\\")
            or name.value.count(":") != 1
        ):
            raise ApplicationCustodyError("The native application lease is unavailable.")

    def acquire(self, handle, volume, index):
        self.require_identity(handle, volume, index)
        # Native launchers pass this handle only to their direct child. Remove
        # its inheritance flag before subsequent explicit process creation.
        os.set_handle_inheritable(handle, False)
        owned = self.reopen(handle, 0x80000000, 1, 0x00200000)
        if owned in (None, self.c.c_void_p(-1).value):
            raise ApplicationCustodyError("The native application lease is unavailable.")
        try:
            self.require_identity(owned, volume, index)
            magic, count = self.c.create_string_buffer(2), self.c.c_uint32()
            if (
                not self.read(owned, magic, 2, self.c.byref(count), None)
                or count.value != 2
                or magic.raw != b"MZ"
            ):
                raise ApplicationCustodyError("The native application lease is unavailable.")
            os.set_handle_inheritable(owned, True)
            return owned
        except BaseException:
            self.close(owned)
            raise


@contextmanager
def windows_application_child(environment: dict[str, str]):
    """One short-lived explicit inheritable handle; the child owns its copy.

    This is operational custody, not an authentication token. It never enters a
    plugin request. The caller must retain its process receipt before exiting
    this context, including when closing the local handle fails.
    """
    child = {
        key: value
        for key, value in environment.items()
        if key.upper() not in {LEASE_ENV, WINDOWS_LEASE_ENV}
    }
    identity = os.environ.get(WINDOWS_LEASE_ENV)
    if identity is None:
        yield child, ()
        return
    match = _WINDOWS_IDENTITY.fullmatch(identity)
    if match is None:
        raise ApplicationCustodyError("The native application lease is unavailable.")
    handle, volume, index = map(int, match.groups())
    if not (3 < handle < 2**63 and volume < 2**32 and 0 < index < 2**64):
        raise ApplicationCustodyError("The native application lease is unavailable.")
    api = _WindowsLeaseApi()
    owned = api.acquire(handle, volume, index)
    try:
        child[WINDOWS_LEASE_ENV] = f"{owned}:{volume}:{index}"
        yield child, (owned,)
    finally:
        if not api.close(owned):
            raise ApplicationCustodyError("The native application lease could not be released.")


@contextmanager
def application_child_process(environment: dict[str, str]):
    """Popen options for a child without additional inherited role handles."""
    if sys.platform != "win32":
        yield application_child(environment)
        return
    import ctypes as c
    import subprocess

    # An isolated HTTPS child still needs Windows' DLL/Winsock search root.
    # Derive it from the OS; do not copy unrelated ambient process settings.
    directory = c.WinDLL("kernel32", use_last_error=True).GetWindowsDirectoryW
    directory.argtypes, directory.restype = [c.c_wchar_p, c.c_uint32], c.c_uint32
    root = c.create_unicode_buffer(32768)
    size = directory(root, len(root))
    if not 0 < size < len(root):
        raise ApplicationCustodyError("The Windows child environment is unavailable.")
    environment = {key: value for key, value in environment.items() if key.upper() != "SYSTEMROOT"}
    environment["SYSTEMROOT"] = root.value
    with windows_application_child(environment) as (child, handles):
        yield {
            "env": child,
            "startupinfo": subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles}),
            "creationflags": subprocess.CREATE_NO_WINDOW,
        }


@contextmanager
def _windows_update_record(application, update_id, selection_digest, *, completed, recovery=False):
    """Read an exact protected pending/completed record under native custody."""
    from pathlib import Path
    from uuid import UUID

    from branespace.app.runtime.desktop.files import DesktopServiceError
    from branespace.app.runtime.desktop.inputs_windows import _ancestor, _inspect
    from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
    from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
    from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

    try:
        canonical = type(update_id) is str and str(UUID(update_id)) == update_id
    except ValueError:
        canonical = False
    if (
        sys.platform != "win32"
        or not isinstance(application, Path)
        or application == application.parent
        or (recovery and completed)
        or not canonical
        or type(selection_digest) is not str
        or re.fullmatch(r"[0-9a-f]{64}", selection_digest) is None
    ):
        raise ApplicationCustodyError("The native update reservation is unavailable.")
    expected = (
        "branespace.windows_package_reservation.v1\n" + update_id + "\n" + selection_digest + "\n"
    ).encode("ascii")
    try:
        api, native = WindowsArtifactApi(), _WindowsLeaseApi()
        root = application.parent if recovery else application
        with api.root_chain(root) as handles:
            before = None if recovery else _inspect(api, handles[-1], profile="shared")
            parents = handles if recovery else handles[:-1]

            def ancestor_facts():
                observed = tuple(_ancestor(api, handle) for handle in parents)
                # Recovery keeps parent identity/security, not directory timestamps:
                # the admitted file moves necessarily change their child inventory.
                return (
                    tuple(
                        (facts.identity, facts.attributes, facts.links, facts.directory, security)
                        for facts, security in observed
                    )
                    if recovery
                    else observed
                )

            ancestors = ancestor_facts()
            name = native.c.create_unicode_buffer(32768)
            size = native.name(handles[-1], name, len(name), 0)
            if not 0 < size < len(name) or not name.value.startswith("\\\\?\\"):
                raise ApplicationCustodyError("The native update reservation is unavailable.")
            if recovery and Path(name.value[4:]) != application.parent:
                raise ApplicationCustodyError("The native update parent changed.")
            application_name = application.name if recovery else Path(name.value).name
            validate_windows_component(application_name)
            parent = handles[-1] if recovery else handles[-2]
            marker = (
                application_name + ".branespace-completed." + update_id
                if completed
                else "." + application_name + ".branespace-update-pending"
            )
            validate_windows_component(marker)
            # Reopen the same metadata handle for bounded reading while the installer
            # retains write custody. Sharing write does not grant this reader a write.
            with api.opened(parent, marker, directory=False, metadata_only=True) as selected:
                owned = native.reopen(selected, 0x80000000, 3, 0x00200000)
                if owned in (None, native.c.c_void_p(-1).value):
                    raise ApplicationCustodyError("The native update reservation is unavailable.")
                try:
                    record = _inspect(api, owned, profile="shared")

                    def require():
                        if (
                            record[0].size != len(expected)
                            or api.read(owned, len(expected)) != expected
                            or _inspect(api, owned, profile="shared") != record
                            or (
                                not recovery
                                and _inspect(api, handles[-1], profile="shared") != before
                            )
                            or ancestor_facts() != ancestors
                        ):
                            raise ApplicationCustodyError("The native update reservation changed.")

                    require()
                    yield require
                    require()
                finally:
                    api.close(owned)
    except (OSError, PluginRuntimeArtifactError, DesktopServiceError) as error:
        raise ApplicationCustodyError("The native update reservation is unavailable.") from error


@contextmanager
def windows_update_reservation(application, update_id, selection_digest):
    """Hold the exact pending intent; this grants no replacement or startup."""
    with _windows_update_record(application, update_id, selection_digest, completed=False):
        yield


@contextmanager
def windows_update_completion(application, update_id, selection_digest):
    """Hold exact file-completion proof; private instance completion is separate."""
    with _windows_update_record(
        application, update_id, selection_digest, completed=True
    ) as require:
        yield require


@contextmanager
def windows_update_recovery_reservation(application, update_id, selection_digest):
    """Hold the original pending record even between application-directory moves.

    Only the protected parent and exact record are admitted here. This does not
    authenticate an application, settle an instance, or permit replacement/startup.
    Normal pending and completed readers continue to require the application.
    """
    with _windows_update_record(
        application, update_id, selection_digest, completed=False, recovery=True
    ) as require:
        yield require


def _publication_checkpoint(raw, request):
    """Admit only the complete existing journal before its first attempted move."""
    prefix = b"branespace.windows_application_publication.v1\n" + request
    if not raw.startswith(prefix) or len(raw) > 4096:
        raise ApplicationCustodyError("The original application checkpoint is unavailable.")
    rows = raw[len(prefix) :].splitlines(keepends=True)
    if len(rows) != 6:
        raise ApplicationCustodyError("The original application checkpoint is unavailable.")
    facts = {}
    for number, row in zip((0, 1, 2, 4, 3, 5), rows, strict=True):
        if re.fullmatch(rb"(?:0|[1-9][0-9]{0,9})(?: (?:0|[1-9][0-9]{0,9})){7}\n", row) is None:
            raise ApplicationCustodyError("The original application checkpoint is unavailable.")
        values = tuple(map(int, row.split()))
        if values[0] != number or any(value >= 2**32 for value in values):
            raise ApplicationCustodyError("The original application checkpoint is unavailable.")
        facts[number] = values[1:]
    if (
        len({value[:3] for value in facts.values()}) != 6
        or len({value[0] for value in facts.values()}) != 1
    ):
        raise ApplicationCustodyError("The original application checkpoint is unavailable.")
    return facts


@contextmanager
def windows_update_prepublication(application, update_id, selection_digest):
    """Hold an unmoved native checkpoint for explicit private backup recovery.

    Both original roots and four entry images must still be the recorded objects.
    This reader never repairs files, grants image-write custody or authorizes a
    database restore. A missing, partial or advanced journal is not this proof.
    """
    from contextlib import ExitStack

    from branespace.app.runtime.desktop.files import DesktopServiceError
    from branespace.app.runtime.desktop.inputs_windows import _ancestor, _inspect
    from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
    from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

    try:
        request = (
            "branespace.windows_package_reservation.v1\n"
            + update_id
            + "\n"
            + selection_digest
            + "\n"
        ).encode("ascii")
        with windows_update_recovery_reservation(
            application, update_id, selection_digest
        ) as reservation:
            api, native = WindowsArtifactApi(), _WindowsLeaseApi()
            with ExitStack() as held:
                parents = held.enter_context(api.root_chain(application.parent))
                parent = parents[-1]
                journal_name = "." + application.name + ".branespace-update-pending.files"
                journal = held.enter_context(api.opened(parent, journal_name, directory=False))
                journal_facts = _inspect(api, journal, profile="shared")
                raw = api.read(journal, 4096)
                expected = _publication_checkpoint(raw, request)
                observations = []

                def fact(handle):
                    value = native.Information()
                    if not native.info(handle, native.c.byref(value)):
                        raise ApplicationCustodyError(
                            "The original application checkpoint is unavailable."
                        )
                    return (
                        value.volume,
                        value.index_high,
                        value.index_low,
                        value.size_high,
                        value.size_low,
                        value.times[5],
                        value.times[4],
                    )

                for tree, name in enumerate(
                    (application.name, application.name + ".branespace-next." + update_id)
                ):
                    directory = held.enter_context(api.opened(parent, name, directory=True))
                    root = _inspect(api, directory, profile="shared")
                    if fact(directory)[:3] != expected[tree][:3]:
                        raise ApplicationCustodyError(
                            "The original application checkpoint changed."
                        )
                    observations.append((directory, root, expected[tree], True))
                    binary = held.enter_context(api.opened(directory, "bin", directory=True))
                    binary_facts = _inspect(api, binary, profile="shared")
                    observations.append((binary, binary_facts, fact(binary), True))
                    for index, leaf in enumerate(("Branespace.exe", "BranespaceService.exe")):
                        image = held.enter_context(api.opened(binary, leaf, directory=False))
                        before = _inspect(api, image, profile="shared")
                        recorded = expected[2 + tree * 2 + index]
                        if fact(image) != recorded:
                            raise ApplicationCustodyError(
                                "The original application checkpoint changed."
                            )
                        observations.append((image, before, recorded, False))

                def ancestors():
                    return tuple(
                        (value.identity, value.attributes, value.links, value.directory, security)
                        for value, security in (_ancestor(api, handle) for handle in parents)
                    )

                original_parents = ancestors()

                absent = (
                    (application.name + ".branespace-previous." + update_id, True),
                    (
                        "."
                        + application.name
                        + ".branespace-previous."
                        + update_id
                        + ".branespace-update-pending",
                        False,
                    ),
                    (application.name + ".branespace-exchange." + update_id, True),
                    (application.name + ".branespace-completed." + update_id, False),
                    (application.name + ".branespace-completed." + update_id + ".files", False),
                )

                def require():
                    reservation()
                    if (
                        _inspect(api, journal, profile="shared") != journal_facts
                        or api.read(journal, 4096) != raw
                        or ancestors() != original_parents
                    ):
                        raise ApplicationCustodyError(
                            "The original application checkpoint changed."
                        )
                    for handle, original, recorded, directory in observations:
                        current = _inspect(api, handle, profile="shared")
                        actual = fact(handle)
                        # Directory timestamps are not file content identity.
                        # Recheck their identity and access throughout.
                        if (
                            current[1:] != original[1:]
                            or current[0].identity != original[0].identity
                            or (actual[:3] != recorded[:3] if directory else actual != recorded)
                        ):
                            raise ApplicationCustodyError(
                                "The original application checkpoint changed."
                            )
                    for name, directory in absent:
                        try:
                            with api.opened(parent, name, directory=directory):
                                raise ApplicationCustodyError(
                                    "The original application checkpoint changed."
                                )
                        except FileNotFoundError:
                            pass

                require()
                yield require
                require()
    except (OSError, PluginRuntimeArtifactError, DesktopServiceError) as error:
        raise ApplicationCustodyError(
            "The original application checkpoint is unavailable."
        ) from error


def require_windows_recovery_application(application, pending_update):
    """Admit missing application metadata only under its exact retained hold."""
    from branespace.app.runtime.desktop.inputs import directory

    try:
        application.lstat()
    except FileNotFoundError:
        with windows_update_recovery_reservation(application, *pending_update):
            return
    # An existing unsafe, indirect or unreadable object is never absence.
    directory(application)
