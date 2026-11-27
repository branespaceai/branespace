"""Explicit SQL Server/Core shared media; final archives use private_archive.

Only the admitted database service, Core and their existing administrators may
access this temporary material. Existing directories are inspected, never fixed.
"""

import ctypes
import errno
import os
import re
import stat
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_ERROR = "SQL Server shared backup media custody is unavailable."


def _plain(value):
    return (
        type(value) is str
        and bool(value)
        and len(value) <= 1024
        and value.strip() == value
        and not any(ord(c) < 32 or ord(c) == 127 for c in value)
    )


@dataclass(frozen=True, slots=True)
class SQLServerMediaLocation:
    local_directory: Path
    server_directory: str
    service_identity: str
    group_identity: str = ""

    def __post_init__(self):
        local = self.local_directory
        server = (
            PurePosixPath(self.server_directory)
            if type(self.server_directory) is str and self.server_directory.startswith("/")
            else PureWindowsPath(self.server_directory)
        )
        if (
            not isinstance(local, Path)
            or not local.is_absolute()
            or not _plain(str(local))
            or ".." in local.parts
            or len(local.parts) < 2
            or not _plain(self.server_directory)
            or not server.is_absolute()
            or ".." in server.parts
            or len(server.parts) < 2
            or not _plain(self.service_identity)
            or type(self.group_identity) is not str
        ):
            raise CoreStorageUnavailable("SQL Server backup media mapping is invalid.")
        if os.name == "posix":
            if any(
                re.fullmatch(r"0|[1-9][0-9]{0,9}", value) is None or int(value) > 2**32 - 2
                for value in (self.service_identity, self.group_identity)
            ):
                raise CoreStorageUnavailable(
                    "SQL Server media requires explicit service UID and group GID."
                )
        elif os.name == "nt":
            if (
                self.group_identity
                or re.fullmatch(r"S-1-(?:[0-9]+-)+[0-9]+", self.service_identity) is None
            ):
                raise CoreStorageUnavailable("SQL Server media requires its explicit service SID.")
        else:
            raise CoreStorageUnavailable(_ERROR)

    def server_file(self, name):
        if re.fullmatch(r"[0-9a-f]{32}\.bak", name) is None:
            raise CoreStorageUnavailable(_ERROR)
        kind = PurePosixPath if self.server_directory.startswith("/") else PureWindowsPath
        return str(kind(self.server_directory) / name)


def _no_acl(descriptor, *, directory):
    if sys.platform == "darwin":
        library = ctypes.CDLL(None, use_errno=True)
        library.acl_get_fd_np.argtypes = [ctypes.c_int, ctypes.c_int]
        library.acl_get_fd_np.restype = ctypes.c_void_p
        library.acl_get_entry.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        library.acl_get_entry.restype = ctypes.c_int
        library.acl_free.argtypes = [ctypes.c_void_p]
        library.acl_free.restype = ctypes.c_int
        ctypes.set_errno(0)
        acl = library.acl_get_fd_np(descriptor, 0x100)  # ACL_TYPE_EXTENDED
        if not acl:
            # Darwin's filesec_get_property reports absent FILESEC_ACL as
            # ENOENT even for a valid retained file descriptor.
            if ctypes.get_errno() == errno.ENOENT:
                os.fstat(descriptor)
                return
            raise CoreStorageUnavailable(_ERROR)
        try:
            entry = ctypes.c_void_p()
            ctypes.set_errno(0)
            result = library.acl_get_entry(acl, 0, ctypes.byref(entry))
            if result != -1 or ctypes.get_errno() != errno.EINVAL:
                raise CoreStorageUnavailable(_ERROR)
        finally:
            library.acl_free(acl)
    elif sys.platform == "linux":
        names = ["system.posix_acl_access"]
        if directory:
            names.append("system.posix_acl_default")
        for name in names:
            try:
                os.getxattr(descriptor, name)
            except OSError as error:
                if error.errno not in {errno.ENODATA, errno.ENOTSUP}:
                    raise
            else:
                raise CoreStorageUnavailable(_ERROR)
    else:
        raise CoreStorageUnavailable(_ERROR)


def _identity(facts):
    return facts.st_dev, facts.st_ino


class _PosixMedia:
    def __init__(self, location, stack):
        self.location, self._stack = location, stack
        self._active, self._chain = True, []
        self._uid, self._service, self._gid = (
            os.getuid(),
            int(location.service_identity),
            int(location.group_identity),
        )
        if self._uid != os.geteuid() or os.getgid() != os.getegid():
            raise CoreStorageUnavailable(_ERROR)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        parent = None
        for name in location.local_directory.parts:
            handle = os.open(name, flags, dir_fd=parent)
            stack.callback(os.close, handle)
            initial = os.fstat(handle)
            self._chain.append((parent, name, handle, _identity(initial)))
            parent = handle
        self._directory = parent
        self.require_held()

    def require_held(self):
        if not self._active:
            raise CoreStorageUnavailable(_ERROR)
        for parent, name, handle, identity in self._chain:
            facts = os.fstat(handle)
            visible = os.stat(name, dir_fd=parent, follow_symlinks=False)
            leaf = handle == self._directory
            if (
                _identity(facts) != identity
                or _identity(visible) != identity
                or not stat.S_ISDIR(facts.st_mode)
                or facts.st_uid not in {0, self._uid, self._service}
            ):
                raise CoreStorageUnavailable(_ERROR)
            if leaf:
                if facts.st_gid != self._gid or stat.S_IMODE(facts.st_mode) not in {0o770, 0o2770}:
                    raise CoreStorageUnavailable(_ERROR)
            elif (
                facts.st_mode & 0o002
                and not (facts.st_uid == 0 and facts.st_mode & stat.S_ISVTX)
                or facts.st_mode & 0o020
                and facts.st_gid not in {0, self._gid}
            ):
                raise CoreStorageUnavailable(_ERROR)
            _no_acl(handle, directory=True)

    @contextmanager
    def create(self):
        self.require_held()
        name = uuid4().hex + ".bak"
        descriptor = os.open(
            name,
            os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o600,
            dir_fd=self._directory,
        )
        with os.fdopen(descriptor, "w+b", buffering=0) as stream:
            # Only this exclusively created file is prepared for the admitted peer.
            # No existing file/directory permissions are changed.
            os.fchown(stream.fileno(), -1, self._gid)
            os.fchmod(stream.fileno(), 0o660)
            os.fsync(self._directory)
            item = _PosixFile(self, name, stream)
            item.require_held()
            try:
                yield item
            finally:
                item._active = False

    def close(self):
        self._active = False


class _PosixFile:
    def __init__(self, owner, name, stream):
        self._owner, self.name, self.stream = owner, name, stream
        self.server_path = owner.location.server_file(name)
        self._identity = _identity(os.fstat(stream.fileno()))
        self._active, self._sealed, self._removed = True, None, False

    def require_held(self):
        if not self._active or self._removed:
            raise CoreStorageUnavailable(_ERROR)
        self._owner.require_held()
        facts = os.fstat(self.stream.fileno())
        visible = os.stat(self.name, dir_fd=self._owner._directory, follow_symlinks=False)
        if (
            _identity(facts) != self._identity
            or _identity(visible) != self._identity
            or not stat.S_ISREG(facts.st_mode)
            or facts.st_nlink != 1
            or facts.st_uid != self._owner._uid
            or facts.st_gid != self._owner._gid
            or stat.S_IMODE(facts.st_mode) != 0o660
        ):
            raise CoreStorageUnavailable(_ERROR)
        _no_acl(self.stream.fileno(), directory=False)
        stamp = (facts.st_size, facts.st_mtime_ns, facts.st_ctime_ns)
        if self._sealed is not None and self._sealed != stamp:
            raise CoreStorageUnavailable("SQL Server native backup media changed.")
        return stamp

    def prepare_server_write(self):
        self.require_held()
        if self._sealed is not None:
            raise CoreStorageUnavailable("Sealed SQL Server media cannot be written again.")
        self.stream.flush()
        os.fsync(self.stream.fileno())

    def seal(self):
        self._sealed = self.require_held()
        if self._sealed[0] <= 0:
            raise CoreStorageUnavailable("SQL Server native backup media is empty.")
        self.stream.seek(0)

    def remove(self):
        self.require_held()
        os.unlink(self.name, dir_fd=self._owner._directory)
        os.fsync(self._owner._directory)
        self._removed = True


@contextmanager
def shared_media(location):
    if type(location) is not SQLServerMediaLocation:
        raise CoreStorageUnavailable(
            "Configure SQL Server's protected shared backup directory first."
        )
    if os.name == "nt":
        from .sqlserver_windows import windows_media

        with windows_media(location) as media:
            yield media
        return
    try:
        with ExitStack() as stack:
            media = _PosixMedia(location, stack)
            try:
                yield media
                media.require_held()
            finally:
                media.close()
    except OSError:
        raise CoreStorageUnavailable(_ERROR) from None
