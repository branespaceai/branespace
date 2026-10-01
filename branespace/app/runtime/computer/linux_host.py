"""Independent Linux platform and ordinary-current-principal evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from .host import (
    COMPUTER_HOST_FACTS_UNAVAILABLE_REASON,
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
)

# Linux credentials and capabilities belong to the calling thread. /proc/self
# would instead inspect the thread-group leader during a worker-thread call.
_STATUS_PATH = Path("/proc/thread-self/status")
_USER_NAMESPACE_PATH = "/proc/thread-self/ns/user"
_STATUS_MAX_BYTES = 65_536
_GROUP_LIMIT = 256
_CAPABILITY_FIELDS = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
_STATUS_FIELDS = frozenset(("Uid", "Gid", "Groups", "NoNewPrivs", *_CAPABILITY_FIELDS))
_STATUS_KEYS = frozenset(field.encode("ascii") for field in _STATUS_FIELDS)
_DECIMAL = re.compile(r"[0-9]{1,10}\Z")
_HEX_CAPABILITIES = re.compile(r"[0-9a-fA-F]{16}\Z")


def resolve_local_linux_computer_host_facts() -> ComputerHostFacts:
    """Read kernel facts without environment, provider input, or subprocesses."""

    try:
        if sys.platform != "linux":
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        before = _principal_authority()
        uname = os.uname()
        if type(uname.sysname) is not str or uname.sysname != "Linux":
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        if before != _principal_authority():
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        canonical = json.dumps(
            {"domain": "computer.host.linux.principal.v1", **before},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return ComputerHostFacts(
            platform_family="linux",
            platform_release=uname.release,
            platform_build=uname.version,
            architecture=uname.machine,
            host_principal_revision="sha256:" + hashlib.sha256(canonical).hexdigest(),
        )
    except ComputerHostFactsUnavailable:
        raise
    except Exception:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON) from None


def _principal_authority() -> dict[str, object]:
    namespace_before = _user_namespace_identity()
    status = _read_status()
    uids = _id_values(status["Uid"], count=4)
    gids = _id_values(status["Gid"], count=4)
    groups = _id_values(status["Groups"], count=None)
    syscall_uids = os.getresuid()
    syscall_gids = os.getresgid()
    syscall_groups = os.getgroups()
    ordinary_ids = (os.getuid(), os.geteuid(), os.getgid(), os.getegid())
    if (
        uids[0] == 0
        or len(set(uids)) != 1
        or len(set(gids)) != 1
        or not _syscall_ids_equal(syscall_uids, uids[:3])
        or not _syscall_ids_equal(syscall_gids, gids[:3])
        or not _syscall_ids_equal(ordinary_ids, (uids[0], uids[1], gids[0], gids[1]))
        or type(syscall_groups) is not list
        or any(type(value) is not int for value in syscall_groups)
        or tuple(sorted(syscall_groups)) != groups
    ):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    capabilities: dict[str, int] = {}
    for field in _CAPABILITY_FIELDS:
        value = status[field]
        if _HEX_CAPABILITIES.fullmatch(value) is None:
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        capabilities[field] = int(value, 16)
    if any(capabilities[field] for field in ("CapInh", "CapPrm", "CapEff", "CapAmb")):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if status["NoNewPrivs"] not in ("0", "1"):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if namespace_before != _user_namespace_identity():
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return {
        "uids": uids,
        "gids": gids,
        "groups": groups,
        "capabilities": capabilities,
        "no_new_privs": int(status["NoNewPrivs"]),
        "user_namespace": namespace_before,
    }


def _read_status() -> dict[str, str]:
    with _STATUS_PATH.open("rb") as stream:
        raw = stream.read(_STATUS_MAX_BYTES + 1)
    if not raw or len(raw) > _STATUS_MAX_BYTES or b"\x00" in raw:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    # Unrelated fields include a user-selected process name; they convey no
    # principal authority and need not have an ASCII representation.
    result: dict[str, str] = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        if separator and key in _STATUS_KEYS:
            field = key.decode("ascii")
            if field in result:
                raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
            result[field] = value.decode("ascii").strip()
    if result.keys() != _STATUS_FIELDS:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return result


def _id_values(value: str, *, count: int | None) -> tuple[int, ...]:
    parts = value.split()
    if (count is not None and len(parts) != count) or len(parts) > _GROUP_LIMIT:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if any(_DECIMAL.fullmatch(part) is None or int(part) > 4_294_967_295 for part in parts):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    values = tuple(int(part) for part in parts)
    return tuple(sorted(values)) if count is None else values


def _syscall_ids_equal(actual: object, expected: tuple[int, ...]) -> bool:
    return (
        type(actual) is tuple and all(type(value) is int for value in actual) and actual == expected
    )


def _user_namespace_identity() -> tuple[int, int]:
    stat = os.stat(_USER_NAMESPACE_PATH)
    if any(type(value) is not int or value < 0 for value in (stat.st_dev, stat.st_ino)):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if stat.st_ino == 0:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return stat.st_dev, stat.st_ino
