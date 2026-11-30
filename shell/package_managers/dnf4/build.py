"""Build the fixed native transaction coordinator for the DNF4 distro plugin."""

import sys
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import private_directory
from tools.web_shell.native.commands import run_step
from tools.web_shell.package_linux.dnf_build import coordinator_objects

PLUGIN = Path("/usr/lib/python3.12/site-packages/dnf-plugins/branespace_transaction.py")
LIBRARY = Path("/usr/libexec/branespace-dnf4-transaction.so")
PACKAGE = "branespace-dnf4-transaction"


def build_library(destination: Path, *, workspace: Path) -> None:
    private_directory(destination.parent)
    private_directory(workspace)
    if sys.platform != "linux" or destination.exists() or destination.is_symlink():
        raise ReleaseValidationError("DNF4 integration requires a new native Linux output")
    here = Path(__file__).parent
    sources = here.parents[2] / "tools/web_shell/package_linux"
    objects = coordinator_objects(sources, workspace, recovery_database=True)
    cleanup = workspace / "dnf4-cleanup.o"
    run_step(
        [
            "/usr/bin/cc",
            "-std=c11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            "-c",
            str(here / "cleanup.c"),
            "-o",
            str(cleanup),
        ],
        workspace=workspace,
        label="dnf4-cleanup-build",
        timeout=30,
    )
    run_step(
        [
            "/usr/bin/g++",
            "-std=c++20",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            "-shared",
            "-Wl,-z,relro,-z,now,-z,defs",
            "-Wl,--as-needed",
            str(here / "operation.cpp"),
            str(sources / "manager_session.cpp"),
            str(sources / "rpm_stage.cpp"),
            str(cleanup),
            *objects,
            "-lrpm",
            "-lrpmio",
            "-o",
            str(destination),
        ],
        workspace=workspace,
        label="dnf4-transaction-build",
        timeout=60,
    )
    destination.chmod(0o644)
