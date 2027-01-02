"""Closed v2 release support data and host admission; no release or data mutation.

The Core application owns admission. The separately packaged Shell commits to
the canonical profile digest but does not import Core or execute a profile.
Exact qualification observations remain separate from these declared bounds.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.runtime.inspection.windows_architecture import native_windows_architecture

FEATURES = ["eventsource", "indexeddb", "same-origin-fetch", "webcrypto-ecdsa-p256"]
SERVER_DESKTOP_BUILDS = (20348, 26100)
PLATFORMS = {"macos": "darwin", "linux": "linux", "windows": "win32"}
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,3}")
_KERNEL = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+)(?:[-+][0-9A-Za-z._+-]+)?")


class SupportProfileError(ValueError):
    """A release's support profile or its host observations are inadmissible."""


def version(value: object) -> tuple[int, ...]:
    if type(value) is not str or _VERSION.fullmatch(value) is None:
        raise SupportProfileError("Support versions must be bounded numeric dotted versions.")
    parts = tuple(int(item) for item in value.split("."))
    return parts + (0,) * (4 - len(parts))


def architecture(value: object) -> str:
    # Only spelling aliases, never emulation or a substitute native architecture.
    aliases = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}
    if type(value) is not str or value.lower() not in aliases:
        raise SupportProfileError("Unsupported or unknown native architecture.")
    return aliases[value.lower()]


def _object(value: object, keys: set[str]) -> dict:
    if type(value) is not dict or set(value) != keys:
        raise SupportProfileError("Support profile has missing, unknown or malformed fields.")
    return value


def _range(value: object) -> dict:
    bounds = _object(value, {"minimum", "maximum_exclusive"})
    if version(bounds["minimum"]) >= version(bounds["maximum_exclusive"]):
        raise SupportProfileError("Support version range is empty or reversed.")
    return bounds


def version_in_range(bounds: dict, actual: str) -> bool:
    """Test an observed numeric version against a validated support interval."""
    return version(bounds["minimum"]) <= version(actual) < version(bounds["maximum_exclusive"])


def validate_profile(value: object) -> dict:
    """Validate all fields; no defaults can silently broaden a release profile."""
    profile = _object(value, {"architecture", "python", "operating_system", "service", "browser"})
    if profile["architecture"] not in ("arm64", "x86_64"):
        raise SupportProfileError("Support profile requires a canonical native architecture.")
    python = _object(profile["python"], {"implementation", "version"})
    if (
        python["implementation"] != "cpython"
        or type(python["version"]) is not str
        or re.fullmatch(r"3\.14\.(?:0|[1-9][0-9]{0,5})", python["version"]) is None
    ):
        raise SupportProfileError("Support profile requires an exact CPython 3.14 runtime.")
    operating_system = profile["operating_system"]
    if type(operating_system) is not dict:
        raise SupportProfileError("Support profile requires an operating system.")
    name = operating_system.get("name")
    if name not in ("macos", "linux", "windows"):
        raise SupportProfileError("Support profile operating system is unknown.")
    extra = {"libc"} if name == "linux" else {"kind"} if name == "windows" else set()
    if name == "windows" and "server_desktop_builds" in operating_system:
        extra.add("server_desktop_builds")
        builds = operating_system["server_desktop_builds"]
        if (
            profile["architecture"] != "x86_64"
            or operating_system.get("kind") != "client"
            or type(builds) is not list
            or any(type(build) is not int for build in builds)
            or tuple(builds) != SERVER_DESKTOP_BUILDS
        ):
            raise SupportProfileError("Invalid Windows Server Desktop Experience selection.")
    _object(operating_system, {"name", "versions"} | extra)
    _range(operating_system["versions"])
    if name == "linux":
        libc = _object(operating_system["libc"], {"family", "minimum"})
        if libc["family"] not in ("glibc", "musl"):
            raise SupportProfileError("Support profile libc family is unknown.")
        version(libc["minimum"])
    if name == "windows" and operating_system["kind"] not in ("client", "server"):
        raise SupportProfileError("Windows support must distinguish client from Server.")
    service = _object(
        profile["service"], {"manager", "scope"} | ({"minimum"} if name == "linux" else set())
    )
    manager = {"macos": "launchd", "linux": "systemd", "windows": "task-scheduler"}[name]
    if service["manager"] != manager or service["scope"] != "user-login":
        raise SupportProfileError("Support profile native service requirements are unsupported.")
    if name == "linux" and (
        type(service["minimum"]) is not int or not 1 <= service["minimum"] <= 9999
    ):
        raise SupportProfileError("Support profile requires a bounded systemd minimum version.")
    browser = _object(profile["browser"], {"name", "versions", "required_features"})
    if (
        browser["name"] not in ("safari", "chrome", "edge", "firefox")
        or browser["required_features"] != FEATURES
    ):
        raise SupportProfileError("Support profile browser feature requirements are unsupported.")
    _range(browser["versions"])
    return profile


def _os_version(name: str, value: str) -> str:
    if name != "linux":
        return value
    # A distributor suffix is evidence, not an ABI number; prerelease kernels
    # never inherit the final release's admission merely by sharing its prefix.
    match = _KERNEL.fullmatch(value) if type(value) is str else None
    if match is None or re.search(r"(?:[-+.])rc[0-9]", value):
        raise SupportProfileError("Linux kernel version is unknown or prerelease.")
    return match[1]


def server_desktop_version(actual: str) -> bool:
    major, minor, build, _ = version(actual)
    return (major, minor) == (10, 0) and build in SERVER_DESKTOP_BUILDS


def _supports_os(system: dict, actual: str, windows_kind: str | None) -> bool:
    if system["name"] == "windows":
        if windows_kind == "server_desktop":
            if system["kind"] == "client":
                return "server_desktop_builds" in system and server_desktop_version(actual)
            # Historical Server-only engineering profiles retain their own bounds.
        elif windows_kind != system["kind"]:
            return False
    return version_in_range(system["versions"], _os_version(system["name"], actual))


def validate_observations(*, profile: object, envelope: Mapping, host: Mapping) -> None:
    """Correlate exact evidence without making that host the runtime allowlist."""
    support = validate_profile(profile)
    runtime = envelope.get("runtime")
    operating_system = envelope.get("operating_system")
    browser = envelope.get("browser")
    if not all(isinstance(value, Mapping) for value in (runtime, operating_system, browser)):
        raise SupportProfileError("Release support observations are incomplete.")
    name = support["operating_system"]["name"]
    if (
        runtime.get("implementation") != support["python"]["implementation"]
        or runtime.get("version") != support["python"]["version"]
        or runtime.get("platform") != PLATFORMS[name]
        or architecture(runtime.get("architecture")) != support["architecture"]
        or host.get("python_implementation") != "CPython"
        or host.get("python_version") != support["python"]["version"]
        or architecture(host.get("architecture")) != support["architecture"]
        or operating_system
        != {
            "name": host.get("operating_system"),
            "version": host.get("operating_system_version"),
            "architecture": host.get("architecture"),
        }
        or operating_system.get("name") != name
        or not _supports_os(
            support["operating_system"],
            operating_system.get("version"),
            host.get("windows_kind", support["operating_system"].get("kind")),
        )
        or browser.get("name") != support["browser"]["name"]
        or not version_in_range(support["browser"]["versions"], browser.get("version"))
        or ("platform" in browser and browser["platform"] != PLATFORMS[name])
        or (
            "architecture" in browser
            and architecture(browser["architecture"]) != support["architecture"]
        )
    ):
        raise SupportProfileError(
            "Exact release observations differ from the declared support profile."
        )


@dataclass(frozen=True)
class RuntimeHost:
    operating_system: str
    os_version: str
    architecture: str
    python_implementation: str
    python_version: str
    libc_family: str = ""
    libc_version: str = ""
    windows_kind: str = ""
    systemd_version: int = 0


def host_architecture() -> str:
    """Observe native Windows identity without trusting inherited environment fields."""
    if sys.platform != "win32":
        return platform.machine()
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        return {"x86_64": "AMD64", "arm64": "ARM64"}.get(native_windows_architecture(kernel), "")
    except AttributeError, OSError:
        return ""


def _windows_kind() -> str:
    """Distinguish member/standalone GUI servers from DCs and headless installations."""
    try:
        product = sys.getwindowsversion().product_type
        if product == 1:
            return "client"
        if product == 3:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
                0,
                winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY,
            ) as key:
                value, kind = winreg.QueryValueEx(key, "InstallationType")
                if kind == winreg.REG_SZ and value == "Server":
                    return "server_desktop"
    except AttributeError, ImportError, OSError:
        pass
    return ""


def current_host() -> RuntimeHost:
    """Observe the running interpreter and native OS; unknown facts stay unknown.

    systemctl's version describes the installed service implementation. Whether
    a same-user manager is usable and linger is disabled remains service admission.
    """
    name = {value: key for key, value in PLATFORMS.items()}.get(sys.platform, "")
    os_version = ""
    libc_family, libc_version, windows_kind, systemd_version = "", "", "", 0
    if name == "macos":
        os_version = platform.mac_ver()[0]
    elif name == "windows":
        os_version = platform.win32_ver()[1]
        windows_kind = _windows_kind()
    elif name == "linux":
        os_version = platform.release()
        # confstr reports the loaded GNU libc, not the minimum symbol referenced
        # by the Python executable. Never infer musl from failure to find glibc.
        try:
            observed = os.confstr("CS_GNU_LIBC_VERSION") or ""
            match = re.fullmatch(r"glibc ([0-9]+(?:\.[0-9]+){1,3})", observed)
            if match:
                libc_family, libc_version = "glibc", match[1]
        except AttributeError, OSError, ValueError:
            pass
        try:
            result = subprocess.run(
                ["/usr/bin/systemctl", "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            )
            match = re.match(rb"systemd ([0-9]{1,4})(?: |\n)", result.stdout[:128])
            if result.returncode == 0 and match:
                systemd_version = int(match[1])
        except OSError, subprocess.TimeoutExpired:
            pass
    return RuntimeHost(
        name,
        os_version,
        host_architecture(),
        platform.python_implementation(),
        platform.python_version(),
        libc_family,
        libc_version,
        windows_kind,
        systemd_version,
    )


def require_supported_host(profile: object, host: RuntimeHost) -> None:
    support = validate_profile(profile)
    os_support = support["operating_system"]
    name = os_support["name"]
    admitted = (
        host.operating_system == name
        and architecture(host.architecture) == support["architecture"]
        and host.python_implementation == "CPython"
        and host.python_version == support["python"]["version"]
        and _supports_os(os_support, host.os_version, host.windows_kind)
    )
    if name == "linux":
        admitted = (
            admitted
            and host.libc_family == os_support["libc"]["family"]
            and version(host.libc_version) >= version(os_support["libc"]["minimum"])
            and type(host.systemd_version) is int
            and host.systemd_version >= support["service"]["minimum"]
        )
    if not admitted:
        raise SupportProfileError(
            "This host is outside the selected release's OS, CPU, Python or native-service support. "
            "Choose a compatible release; no instance data was changed."
        )
