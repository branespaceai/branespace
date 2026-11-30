"""Build the native APT integration without installing or executing it."""

import platform
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.web_shell.runtime_support import version
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import private_directory
from tools.web_shell.native.commands import run_step

HOOK = Path("/usr/libexec/branespace-rd-apt")
CONFIGURATION = Path("/etc/apt/apt.conf.d/60branespace-rd")
MAX_HOOK_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class AptDistribution:
    loader_package: str
    apt_minimum: str
    apt_next_major: str
    glibc: str
    systemd: int


APT_DISTRIBUTIONS = {
    "debian/13": AptDistribution("libapt-pkg7.0", "3.0.3", "4~", "2.41", 257),
    "ubuntu/24.04": AptDistribution("libapt-pkg6.0t64", "2.8.4ubuntu0.1", "3~", "2.39", 255),
    "ubuntu/26.04": AptDistribution("libapt-pkg7.0", "3.2.1ubuntu0.1", "4~", "2.43", 259),
}


def distribution_from_os_release(os_release: Mapping[str, str]) -> str:
    distribution = f"{os_release.get('ID', '')}/{os_release.get('VERSION_ID', '')}"
    if distribution not in APT_DISTRIBUTIONS:
        raise ReleaseValidationError("The native APT distribution or release is unsupported")
    return distribution


def host_distribution() -> str:
    try:
        return distribution_from_os_release(platform.freedesktop_os_release())
    except OSError as error:
        raise ReleaseValidationError("The native APT distribution is unavailable") from error


def add_distribution(facts: dict) -> None:
    """Preserve the authenticated application minima and reject an incompatible target."""
    distribution = host_distribution()
    selected = APT_DISTRIBUTIONS[distribution]
    if (
        version(facts["glibc_minimum"]) > version(selected.glibc)
        or facts["systemd_minimum"] > selected.systemd
    ):
        raise ReleaseValidationError(
            f"The selected application's glibc or systemd requirement exceeds {distribution}"
        )
    facts["apt_distribution"] = distribution


def manager_requirements(distribution: str, native_requires: tuple[str, ...]) -> tuple[str, str]:
    selected = APT_DISTRIBUTIONS.get(distribution)
    loader_packages = [
        row.partition(" ")[0] for row in native_requires if row.startswith("libapt-pkg")
    ]
    if selected is None or loader_packages != [selected.loader_package]:
        raise ReleaseValidationError("The selected distribution and native APT hook ABI differ")
    return f"apt (>= {selected.apt_minimum})", f"apt (<< {selected.apt_next_major})"


def validate_requirements(rows: tuple[str, ...]) -> tuple[str, ...]:
    if (
        not isinstance(rows, tuple)
        or len(rows) > 128
        or any(
            not isinstance(row, str)
            or re.fullmatch(
                r"[a-z0-9][a-z0-9+.-]{1,127}(?: \(>= [0-9][A-Za-z0-9.+~:-]{0,127}\))?", row
            )
            is None
            for row in rows
        )
    ):
        raise ReleaseValidationError("APT hook has unsupported native loader requirements")
    return tuple(sorted(set(rows)))


def debian_requirements(hook: Path, *, workspace: Path) -> tuple[str, ...]:
    """Inspect ELF symbols using native dpkg metadata; never execute the hook."""
    private_directory(workspace)
    probe = workspace / "apt-dependencies"
    probe.mkdir(mode=0o700)
    (probe / "debian").mkdir(mode=0o700)
    control = probe / "debian/control"
    control.write_text(
        "Source: branespace-rd\nSection: utils\nPriority: optional\n"
        "Maintainer: Branespace <noreply@branespace.ai>\n\n"
        "Package: branespace-rd\nArchitecture: any\nDescription: native dependency inspection\n"
    )
    control.chmod(0o600)
    raw = run_step(
        ["/usr/bin/dpkg-shlibdeps", "-O", "-e" + str(hook)],
        workspace=probe,
        label="apt-native-requires",
        timeout=15,
    )
    prefix = b"shlibs:Depends="
    if not raw.startswith(prefix) or not raw.endswith(b"\n") or raw.count(b"\n") != 1:
        raise ReleaseValidationError("APT hook has unsupported native loader requirements")
    try:
        rows = tuple(raw[len(prefix) : -1].decode("ascii").split(", "))
    except UnicodeError as error:
        raise ReleaseValidationError(
            "APT hook has unsupported native loader requirements"
        ) from error
    return validate_requirements(rows)


def configuration(package_name: str) -> str:
    if package_name not in {"branespace-rd", "branespace"}:
        raise ReleaseValidationError("Unsupported native APT package identity")
    command = f"/usr/libexec/{package_name}-apt"
    retirement = f"/usr/libexec/{package_name}-apt-retirement/post"
    return (
        f'DPkg::Pre-Install-Pkgs {{ "{command} pre"; }};\n'
        f'DPkg::Tools::Options::{command}::Version "3";\n'
        f'DPkg::Tools::Options::{command}::InfoFD "0";\n'
        f'APT::Install::Post-Invoke-Success {{ "if test -x {command}; then '
        f'{command} post; else {retirement} post-remove; fi"; }};\n'
    )


def build_hook(destination: Path, *, workspace: Path, package_name="branespace-rd") -> None:
    configuration(package_name)
    private_directory(destination.parent)
    private_directory(workspace)
    if sys.platform != "linux" or destination.exists() or destination.is_symlink():
        raise ReleaseValidationError("APT integration requires a new native Linux output")
    sources = Path(__file__).parent
    objects = native_objects(workspace)
    run_step(
        [
            "/usr/bin/g++",
            "-std=c++20",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-fPIE",
            "-pie",
            "-Wl,-z,relro,-z,now",
            "-Wl,--as-needed",
            f'-DBRANE_PACKAGE_NAME="{package_name}"',
            f'-DBRANE_APT_DISTRIBUTION="{host_distribution()}"',
            *(
                str(sources / name)
                for name in (
                    "hook.cpp",
                    "protocol.cpp",
                    "authentication.cpp",
                    "signature.cpp",
                    "deb_stage.cpp",
                    "installed.cpp",
                    "bridge.cpp",
                )
            ),
            str(sources.parent / "package_linux/manager_session.cpp"),
            str(sources.parent / "package_retirement/apt.cpp"),
            *objects,
            "-lapt-pkg",
            "-larchive",
            "-o",
            str(destination),
        ],
        workspace=workspace,
        label="apt-hook-build",
        timeout=30,
    )
    destination.chmod(0o755)


def native_objects(workspace: Path) -> list[str]:
    """The hook and its disposable bridge fixture use the same native custody."""
    private_directory(workspace)
    sources = Path(__file__).parent.parent
    objects = []
    for relative in (
        "linux/fingerprint.c",
        "native/application_guard.c",
        "native/application_lease.c",
        "native/update_custody.c",
        "package_linux/consumer_registry.c",
        "package_linux/owner_inspection.c",
        "package_linux/owner_update.c",
        "package_retirement/guard.c",
        "package_retirement/recovery_files.c",
        "package_retirement/owners.c",
    ):
        source = sources / relative
        output = workspace / (source.stem + ".o")
        if output.exists() or output.is_symlink():
            raise ReleaseValidationError("APT build workspace is not new")
        run_step(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-c",
                str(source),
                "-o",
                str(output),
            ],
            workspace=workspace,
            label="apt-" + source.stem + "-build",
            timeout=30,
        )
        objects.append(str(output))
    return objects
