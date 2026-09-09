"""Cooperative host ownership for local recovery; the journal remains mutation authority."""

import os
import stat
import time

from branespace.bootstrap.home.paths import ensure_home
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import identity


class OAuthWriterBusy(RuntimeError):
    def __init__(self):
        super().__init__("oauth_writer_busy")


class OAuthWriterUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_writer_unavailable")


class OAuthWriterOwner:
    """No PID, credential or durable state is kept in this empty, never-unlinked lock file."""

    def __init__(self, *, home, authorization_id, wait_seconds=0):
        try:
            import fcntl
        except ImportError:
            raise OAuthWriterUnavailable from None
        identity(authorization_id)
        if type(wait_seconds) not in (int, float) or not 0 <= wait_seconds <= 5:
            raise OAuthWriterUnavailable
        self._descriptor = None
        self._path = ensure_home(home) / "config" / f"oauth-writer.{authorization_id}.lock"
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

    def close(self):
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
