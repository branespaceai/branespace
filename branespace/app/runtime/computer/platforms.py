"""Closed local-computer identities selected from the Core process host."""

import sys
from dataclasses import dataclass


class UnsupportedComputerHostPlatform(ValueError):
    """No standard local-computer foundation is defined for this host."""


@dataclass(frozen=True, slots=True)
class LocalComputerPlatform:
    platform_family: str
    plugin_id: str
    provider_id: str
    label: str


_HOST_PLATFORMS = {
    host: LocalComputerPlatform(
        platform_family=family,
        plugin_id=f"ai.branespace.provider.computer.local_{family}",
        provider_id=f"ai.branespace.provider.computer.local_{family}.current_user",
        label=f"Local {label} computer resource",
    )
    for host, family, label in (
        ("darwin", "macos", "macOS"),
        ("win32", "windows", "Windows"),
        ("linux", "linux", "Linux"),
    )
}
LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS = frozenset(
    platform.plugin_id for platform in _HOST_PLATFORMS.values()
)


def resolve_local_computer_platform() -> LocalComputerPlatform:
    """Select identity only; existence, readiness and authority remain independent."""
    try:
        return _HOST_PLATFORMS[sys.platform]
    except KeyError:
        raise UnsupportedComputerHostPlatform(
            "Standard local computer setup is not supported on this Core host platform."
        ) from None
