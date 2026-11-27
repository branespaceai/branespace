"""Windows handle custody for explicitly shared SQL Server backup media."""

import ctypes as c
import os
from contextlib import ExitStack, contextmanager
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .windows import _parts
from .windows_api import WindowsDatabaseApi
from .windows_security import _POINTER, WindowsDatabaseSecurity, _OwnedDescriptor

_ERROR = "SQL Server shared Windows backup media custody is unavailable."
_ADMINS = {"S-1-5-32-544", "S-1-5-18"}
_BROAD = {"S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-32-546"}


class _MediaSecurity(WindowsDatabaseSecurity):
    def __init__(self, service):
        super().__init__(
            c.WinDLL("kernel32", use_last_error=True), c.WinDLL("advapi32", use_last_error=True)
        )
        if service in _BROAD or self._user in _ADMINS | _BROAD:
            raise CoreStorageUnavailable(_ERROR)
        self._allowed = {self._user, service} | _ADMINS
        self._required = {self._user, service}

    def require(self, handle, *, directory):
        owner, control, entries = self.facts(handle)
        seen = {sid for sid, _, _, _ in entries}
        if (
            owner not in self._allowed
            or control & 0x1004 != 0x1004
            or not self._required <= seen <= self._allowed
            or len(seen) != len(entries)
            or any(
                kind != 0 or mask != 0x1F01FF or flags not in ({0, 3} if directory else {0})
                for _, mask, kind, flags in entries
            )
        ):
            raise CoreStorageUnavailable(_ERROR)

    def descriptor(self):
        sddl = f"O:{self._user}D:P" + "".join(f"(A;;FA;;;{sid})" for sid in sorted(self._allowed))
        pointer = _POINTER()
        if not self._api.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, c.byref(pointer), None
        ):
            raise CoreStorageUnavailable(_ERROR)
        return _OwnedDescriptor(pointer, self._kernel.LocalFree)


class _WindowsMedia:
    def __init__(self, location, stack):
        self.location, self._stack, self._active = location, stack, True
        self.api, self._handles = WindowsDatabaseApi(), []
        self.security = _MediaSecurity(location.service_identity)
        parent = None
        parts = _parts(location.local_directory / "placeholder.bak")[:-1]
        for index, name in enumerate(parts):
            parent = stack.enter_context(
                self.api.opened(parent, name, directory=True, writable=index == len(parts) - 1)
            )
            if index == 0:
                self.api.local_volume(parent)
            self._handles.append((parent, self.api.facts(parent).identity))
        self._directory = parent
        self.require_held()

    def require_held(self):
        if not self._active:
            raise CoreStorageUnavailable(_ERROR)
        for handle, identity in self._handles:
            facts = self.api.facts(handle)
            if not facts.directory or facts.identity != identity:
                raise CoreStorageUnavailable(_ERROR)
        self.security.require(self._directory, directory=True)

    @contextmanager
    def create(self):
        self.require_held()
        name = uuid4().hex + ".bak"
        with self.security.descriptor() as security:
            handle = self.api.open(
                self._directory,
                name,
                directory=False,
                create=True,
                writable=True,
                descriptor=security,
            )
        with _stream(self.api, handle, writable=True) as stream:
            # SQL Server opens backup output exclusively. Retain metadata custody
            # during its write, then compare the visible file before accepting it.
            # This handle detects replacement; it does not prevent rename/delete.
            retained = self.api.open(
                self._directory,
                name,
                directory=False,
                metadata_only=True,
            )
            try:
                item = _WindowsFile(self, name, retained, stream)
            except BaseException:
                self.api.close(retained)
                raise
            try:
                if self.api.facts(handle).identity != self.api.facts(retained).identity:
                    raise CoreStorageUnavailable(_ERROR)
                item.require_held()
                yield item
            finally:
                item._active = False
                item.stream.close()
                if item._handle is not None:
                    self.api.close(item._handle)

    def close(self):
        self._active = False


class _WindowsFile:
    def __init__(self, owner, name, handle, stream):
        self._owner, self.name, self._handle, self.stream = owner, name, handle, stream
        self.server_path = owner.location.server_file(name)
        self._identity = owner.api.facts(handle).identity
        self._active, self._sealed, self._removed = True, None, False

    def require_held(self):
        try:
            if not self._active or self._removed:
                raise CoreStorageUnavailable(_ERROR)
            self._owner.require_held()
            facts = self._owner.api.facts(self._handle)
            self._require_file(self._handle, facts)
            # Metadata handles permit native exclusive data access. Reopen only the
            # exact adapter-created name relative to the retained parent directory;
            # a replaced/deleted name must never become the accepted or removed file.
            with self._owner.api.opened(
                self._owner._directory, self.name, directory=False, metadata_only=True
            ) as visible:
                self._require_file(visible, self._owner.api.facts(visible))
            stamp = facts.size, facts.write_time, facts.change_time
            if self._sealed is not None and self._sealed != stamp:
                raise CoreStorageUnavailable("SQL Server native backup media changed.")
            return stamp
        except OSError:
            raise CoreStorageUnavailable(_ERROR) from None

    def _require_file(self, handle, facts):
        if facts.identity != self._identity or facts.directory or facts.links != 1:
            raise CoreStorageUnavailable(_ERROR)
        self._owner.api.no_named_streams(handle, facts)
        self._owner.security.require(handle, directory=False)

    def prepare_server_write(self):
        self.require_held()
        if self._sealed is not None:
            raise CoreStorageUnavailable("Sealed SQL Server media cannot be written again.")
        if not self.stream.closed:
            self.stream.flush()
            os.fsync(self.stream.fileno())
            self.stream.close()
        self.require_held()

    def seal(self):
        self.require_held()
        if self._sealed is not None:
            self.stream.seek(0)
            return
        if not self.stream.closed:
            self.stream.flush()
            os.fsync(self.stream.fileno())
            self.stream.close()
        handle = self._owner.api.open(self._owner._directory, self.name, directory=False)
        self.stream = _stream(self._owner.api, handle, writable=False)
        if self._owner.api.facts(handle).identity != self._identity:
            raise CoreStorageUnavailable(_ERROR)
        self._sealed = self.require_held()
        if self._sealed[0] <= 0:
            raise CoreStorageUnavailable("SQL Server native backup media is empty.")

    def remove(self):
        self.require_held()
        self.stream.close()
        # Cleanup needs a fresh DELETE handle. Revalidate the exact visible
        # identity, permissions and sealed bytes before marking that file.
        self._owner.api.close(self._handle)
        self._handle = None
        with self._owner.api.opened(
            self._owner._directory,
            self.name,
            directory=False,
            delete_access=True,
        ) as handle:
            self._handle = handle
            try:
                self.require_held()
                kernel = c.WinDLL("kernel32", use_last_error=True)
                dispose = kernel.SetFileInformationByHandle
                dispose.argtypes = [c.c_void_p, c.c_int, c.c_void_p, c.c_uint32]
                dispose.restype = c.c_int32
                flags = c.c_uint32(1)  # FILE_DISPOSITION_DELETE, exact checked handle.
                if not dispose(handle, 21, c.byref(flags), c.sizeof(flags)):
                    raise CoreStorageUnavailable(_ERROR)
                self._removed = True
            finally:
                self._handle = None


def _stream(api, handle, *, writable):
    import msvcrt

    try:
        descriptor = msvcrt.open_osfhandle(
            handle, os.O_BINARY | os.O_NOINHERIT | (os.O_RDWR if writable else os.O_RDONLY)
        )
    except BaseException:
        api.close(handle)
        raise
    return os.fdopen(descriptor, "w+b" if writable else "rb", buffering=0)


@contextmanager
def windows_media(location):
    try:
        with ExitStack() as stack:
            media = _WindowsMedia(location, stack)
            try:
                yield media
                media.require_held()
            finally:
                media.close()
    except OSError:
        raise CoreStorageUnavailable(_ERROR) from None
