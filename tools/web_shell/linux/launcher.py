"""Install and inspect the relocatable command in a private Linux R&D payload."""

from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import private_directory
from tools.web_shell.linux.python_archive import runtime_inventory
from tools.web_shell.native.commands import run_step


def install_launcher(payload: Path) -> dict:
    private_directory(payload)
    binary = payload / "bin"
    binary.mkdir(mode=0o700)  # Refuse replacement, including redirected paths.
    path = binary / "branespace"
    path.write_bytes(
        read_regular_input(
            Path(__file__).with_name("branespace.sh"), label="Linux command launcher"
        )
    )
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
