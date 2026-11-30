"""Build the native DNF5 integration without installing or loading the plugin."""

import re
import shlex
import sys
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import private_directory
from tools.web_shell.native.commands import run_step

PLUGIN = Path("/usr/lib64/libdnf5/plugins/branespace-rd.so")
CONFIGURATION = Path("/etc/dnf/libdnf5-plugins/branespace-rd.conf")
MAX_PLUGIN_BYTES = 16 * 1024 * 1024


def configuration(package_name: str) -> str:
    if package_name not in {"branespace-rd", "branespace"}:
        raise ReleaseValidationError("Unsupported native package identity")
    return f"[main]\nname={package_name}\nenabled=yes\n"


def rpm_requirements(plugin: Path, *, workspace: Path) -> tuple[str, ...]:
    """Derive native loader dependencies from exact ELF bytes without loading them."""
    rows = (
        run_step(
            ["/usr/lib/rpm/rpmdeps", "--requires", str(plugin)],
            workspace=workspace,
            label="dnf-native-requires",
            timeout=10,
        )
        .decode()
        .splitlines()
    )
    if (
        not rows
        or len(rows) > 128
        or any(
            re.fullmatch(
                r"(?:[A-Za-z0-9_.+-]+\.so(?:\.[0-9]+)*\([A-Za-z0-9_.]*\)\(64bit\)|rtld\(GNU_HASH\))",
                row,
            )
            is None
            for row in rows
        )
    ):
        raise ReleaseValidationError("DNF hook has unsupported native loader requirements")
    return tuple(sorted(set(rows)))


def build_plugin(destination: Path, *, workspace: Path, package_name="branespace-rd") -> None:
    configuration(package_name)
    private_directory(destination.parent)
    private_directory(workspace)
    if sys.platform != "linux" or destination.exists() or destination.is_symlink():
        raise ReleaseValidationError("DNF integration requires a new native Linux output")
    sources = Path(__file__).parent
    flags = shlex.split(
        run_step(
            ["/usr/bin/pkg-config", "--cflags", "--libs", "libdnf5"],
            workspace=workspace,
            label="dnf-library-flags",
            timeout=10,
        ).decode()
    )
    objects = coordinator_objects(sources, workspace)
    run_step(
        [
            "/usr/bin/g++",
            "-std=c++20",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-fPIC",
            "-shared",
            "-Wl,-z,relro,-z,now",
            "-Wl,--as-needed",
            f'-DBRANE_PACKAGE_NAME="{package_name}"',
            str(sources / "dnf_plugin.cpp"),
            str(sources / "manager_session.cpp"),
            str(sources / "rpm_stage.cpp"),
            *objects,
            *flags,
            "-o",
            str(destination),
        ],
        workspace=workspace,
        label="dnf-plugin-build",
        timeout=30,
    )
    destination.chmod(0o644)


def coordinator_objects(
    sources: Path, workspace: Path, *, recovery_database: bool = False
) -> list[str]:
    objects = []
    for source in (
        sources.parent / "linux/fingerprint.c",
        sources.parent / "native/application_guard.c",
        sources.parent / "native/application_lease.c",
        sources.parent / "native/update_custody.c",
        sources / "consumer_registry.c",
        sources / "owner_inspection.c",
        sources / "owner_update.c",
        sources.parent / "package_retirement/guard.c",
        sources.parent / "package_retirement/recovery_files.c",
        sources.parent / "package_retirement/owners.c",
        *(
            (sources.parent / "package_retirement/recovery_database.c",)
            if recovery_database
            else ()
        ),
    ):
        output = workspace / (source.stem + ".o")
        if output.exists() or output.is_symlink():
            raise ReleaseValidationError("DNF build workspace is not new")
        run_step(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-fPIC",
                "-c",
                str(source),
                "-o",
                str(output),
            ],
            workspace=workspace,
            label="dnf-" + source.stem + "-build",
            timeout=30,
        )
        objects.append(str(output))
    return objects
