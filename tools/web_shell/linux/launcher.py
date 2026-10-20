"""Install and inspect the relocatable command in a private Linux R&D payload."""

import sys
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import file_facts, private_directory
from tools.web_shell.linux.python_archive import runtime_inventory
from tools.web_shell.native.commands import run_step


def install_launcher(payload: Path, *, workspace: Path) -> dict:
    private_directory(payload)
    private_directory(workspace)
    if sys.platform != "linux":
        raise ReleaseValidationError("The Linux command must be built on native Linux")
    binary = payload / "bin"
    binary.mkdir(mode=0o700)  # Refuse replacement, including redirected paths.
    path = binary / "branespace"
    run_step(
        [
            "/usr/bin/cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-fPIE",
            "-pie",
            "-Wl,-z,relro,-z,now",
            str(Path(__file__).with_name("Branespace.c")),
            str(Path(__file__).with_name("application_guard.c")),
            str(Path(__file__).with_name("fingerprint.c")),
            str(Path(__file__).parents[1] / "native/application_guard.c"),
            str(Path(__file__).parents[1] / "native/update_custody.c"),
            str(Path(__file__).parents[1] / "native/application_lease.c"),
            str(Path(__file__).parents[1] / "native/update_holder.c"),
            str(Path(__file__).parents[1] / "package_linux/consumer_registry.c"),
            str(Path(__file__).parents[1] / "package_linux/consumer_command.c"),
            str(Path(__file__).parents[1] / "package_linux/owner_inspection.c"),
            str(Path(__file__).parents[1] / "package_linux/owner_update.c"),
            str(Path(__file__).parents[1] / "package_linux/transaction.c"),
            str(Path(__file__).parents[1] / "package_retirement/guard.c"),
            str(Path(__file__).parents[1] / "package_retirement/recovery.c"),
            str(Path(__file__).parents[1] / "package_retirement/recovery_files.c"),
            str(Path(__file__).parents[1] / "package_retirement/recovery_database.c"),
            "-o",
            str(path),
        ],
        workspace=workspace,
        label="native-command-build",
        timeout=30,
    )
    if file_facts(path, label="Linux command launcher").header[:7] != b"\x7fELF\x02\x01\x01":
        raise ReleaseValidationError("The Linux command build did not produce an ELF64 image")
    path.chmod(0o700)
    return runtime_inventory(binary)


def probe_launcher(payload: Path, *, workspace: Path, label: str, version: str) -> None:
    output = (
        run_step(
            [str(payload / "bin/branespace"), "--version"],
            workspace=workspace,
            label="launcher-" + label,
            timeout=30,
        )
        .decode("utf-8")
        .strip()
    )
    if output != f"branespace {version}":
        raise ReleaseValidationError("Linux command launcher reports a different Core version")
