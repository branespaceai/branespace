"""Keep a native macOS/Linux application lease in explicitly spawned children.

This descriptor is operational custody, not release authentication or authority
for data, effects, installation or storage maintenance. It never enters a plugin
request. Source/venv launches have no packaged lease to propagate.
"""

from __future__ import annotations

import os
import re
import stat
import sys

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
