from __future__ import annotations

import hashlib
import json
import os
import plistlib
import sys
from pathlib import Path
from typing import Any, NoReturn, final

from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_PLATFORM_LINUX,
    COMPUTER_RESOURCE_PLATFORM_MACOS,
    COMPUTER_RESOURCE_PLATFORM_WINDOWS,
)

_MACOS_SYSTEM_VERSION_PATH = Path("/System/Library/CoreServices/SystemVersion.plist")
_MACOS_SYSTEM_VERSION_MAX_BYTES = 65_536
_HOST_PLATFORM_FIELD_MAX_UTF8_BYTES = 128
_HOST_PRINCIPAL_REVISION_MAX_UTF8_BYTES = 255
_HOST_SUPPLEMENTARY_GROUP_LIMIT = 256

COMPUTER_HOST_FACTS_UNAVAILABLE_REASON = "trusted computer host facts unavailable."


class ComputerHostFactsUnavailable(RuntimeError):
    """Raised with a fixed diagnostic when trusted local host facts cannot be read."""


@final
class ComputerHostFacts:
    """One transient, host-derived snapshot used while sealing a computer binding."""

    __slots__ = (
        "_architecture",
        "_host_principal_revision",
        "_platform_build",
        "_platform_family",
        "_platform_release",
    )

    def __init__(
        self,
        *,
        platform_family: str,
        platform_release: str,
        platform_build: str,
        architecture: str,
        host_principal_revision: str,
    ) -> None:
        if type(platform_family) is not str or platform_family not in (
            COMPUTER_RESOURCE_PLATFORM_MACOS,
            COMPUTER_RESOURCE_PLATFORM_LINUX,
            COMPUTER_RESOURCE_PLATFORM_WINDOWS,
        ):
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        object.__setattr__(self, "_platform_family", platform_family)
        object.__setattr__(
            self,
            "_platform_release",
            _bounded_host_text("platform_release", platform_release, empty=False),
        )
        object.__setattr__(
            self,
            "_platform_build",
            _bounded_host_text("platform_build", platform_build, empty=True),
        )
        object.__setattr__(
            self,
            "_architecture",
            _bounded_host_text("architecture", architecture, empty=False),
        )
        object.__setattr__(
            self,
            "_host_principal_revision",
            _bounded_principal_revision(host_principal_revision),
        )

    @property
    def platform_family(self) -> str:
        return self._platform_family

    @property
    def platform_release(self) -> str:
        return self._platform_release

    @property
    def platform_build(self) -> str:
        return self._platform_build

    @property
    def architecture(self) -> str:
        return self._architecture

    @property
    def host_principal_revision(self) -> str:
        """Return the transient revision to the host binding composer only."""

        return self._host_principal_revision

    def __repr__(self) -> str:
        return "<trusted computer host facts>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("ComputerHostFacts is immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("trusted computer host facts are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("trusted computer host facts are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("trusted computer host facts are process-local.")


def resolve_local_computer_host_facts() -> ComputerHostFacts:
    """Dispatch only to an independently implemented native host probe."""

    if sys.platform == "darwin":
        return resolve_local_macos_computer_host_facts()
    if sys.platform == "linux":
        from .linux_host import resolve_local_linux_computer_host_facts

        return resolve_local_linux_computer_host_facts()
    if sys.platform == "win32":
        from .windows_host import resolve_local_windows_computer_host_facts

        return resolve_local_windows_computer_host_facts()
    raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)


def resolve_local_macos_computer_host_facts() -> ComputerHostFacts:
    """Resolve macOS platform and effective-principal facts without provider input."""

    try:
        if sys.platform != "darwin":
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        before_principal = _principal_authority_tuple()
        uname = os.uname()
        if type(uname.sysname) is not str or uname.sysname != "Darwin":
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        system_version = _read_macos_system_version(_MACOS_SYSTEM_VERSION_PATH)
        release = system_version.get("ProductVersion")
        build = system_version.get("ProductBuildVersion")
        architecture = uname.machine
        after_principal = _principal_authority_tuple()
        if before_principal != after_principal:
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        return ComputerHostFacts(
            platform_family=COMPUTER_RESOURCE_PLATFORM_MACOS,
            platform_release=release,
            platform_build=build,
            architecture=architecture,
            host_principal_revision=_principal_revision(before_principal),
        )
    except ComputerHostFactsUnavailable:
        raise
    except Exception:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON) from None


def _read_macos_system_version(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as stream:
            content = stream.read(_MACOS_SYSTEM_VERSION_MAX_BYTES + 1)
        if not content or len(content) > _MACOS_SYSTEM_VERSION_MAX_BYTES:
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
        value = plistlib.loads(content)
    except ComputerHostFactsUnavailable:
        raise
    except Exception:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON) from None
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return value


def _principal_authority_tuple() -> tuple[int, int, int, int, tuple[int, ...]]:
    real_uid = os.getuid()
    effective_uid = os.geteuid()
    real_gid = os.getgid()
    effective_gid = os.getegid()
    supplementary_groups = os.getgroups()
    for value in (real_uid, effective_uid, real_gid, effective_gid):
        if type(value) is not int or value < 0:
            raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if (
        real_uid == 0
        or real_uid != effective_uid
        or real_gid != effective_gid
        or type(supplementary_groups) is not list
        or len(supplementary_groups) > _HOST_SUPPLEMENTARY_GROUP_LIMIT
        or any(type(group) is not int or group < 0 for group in supplementary_groups)
    ):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return (
        real_uid,
        effective_uid,
        real_gid,
        effective_gid,
        tuple(sorted(supplementary_groups)),
    )


def _principal_revision(
    authority: tuple[int, int, int, int, tuple[int, ...]],
) -> str:
    real_uid, effective_uid, real_gid, effective_gid, supplementary_groups = authority
    canonical = json.dumps(
        {
            "effective_gid": effective_gid,
            "effective_uid": effective_uid,
            "real_gid": real_gid,
            "real_uid": real_uid,
            "supplementary_groups": supplementary_groups,
        },
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _bounded_host_text(field_name: str, value: object, *, empty: bool) -> str:
    del field_name
    if type(value) is not str or (not empty and not value):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    if (
        "\x00" in value
        or value != value.strip()
        or _utf8_length(value) > (_HOST_PLATFORM_FIELD_MAX_UTF8_BYTES)
    ):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return value


def _bounded_principal_revision(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or "\x00" in value
        or value != value.strip()
        or _utf8_length(value) > _HOST_PRINCIPAL_REVISION_MAX_UTF8_BYTES
    ):
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)
    return value


def _utf8_length(value: str) -> int:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ComputerHostFactsUnavailable(COMPUTER_HOST_FACTS_UNAVAILABLE_REASON) from None
