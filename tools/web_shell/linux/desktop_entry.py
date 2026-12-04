"""Prepare the Linux window and an explicit, inert desktop-menu entry.

The future installer owns publication into the user's applications directory.
This tool never registers a service, changes a database or overwrites an entry.
"""

import argparse
import os
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux.native import private_directory
from tools.web_shell.linux.python_archive import runtime_inventory


def install_desktop(payload: Path) -> dict:
    private_directory(payload)
    private_directory(payload / "bin")
    command = read_regular_input(payload / "bin/branespace", label="Linux native command")
    if command[:7] != b"\x7fELF\x02\x01\x01":
        raise ReleaseValidationError("The desktop entry requires the prepared native Linux command")
    desktop = payload / "desktop"
    desktop.mkdir(mode=0o700)
    for source, destination, mode in (
        (Path(__file__).parents[1] / "native/desktop_ui.py", desktop / "desktop_ui.py", 0o600),
        (
            Path(__file__).parents[3] / "shell/desktop/icons/branespace.png",
            desktop / "branespace.png",
            0o600,
        ),
        (
            Path(__file__).parents[1] / "native/desktop_text.json",
            desktop / "desktop_text.json",
            0o600,
        ),
        (
            payload / "bin/branespace",
            payload / "bin/branespace-desktop",
            0o700,
        ),
    ):
        raw = (
            command
            if source == payload / "bin/branespace"
            else read_regular_input(source, label="Linux desktop source")
        )
        with destination.open("xb") as stream:
            stream.write(raw)
        destination.chmod(mode)
    return runtime_inventory(desktop)


def entry_contents(application: Path) -> str:
    """Quote as a Desktop Entry Exec value, never as shell source."""
    value = str(application / "bin/branespace-desktop")
    if not application.is_absolute() or "=" in value or any(ord(c) < 32 for c in value):
        raise ReleaseValidationError("Desktop entry needs an absolute, representable app path")
    quoted = "".join("\\" + char if char in '\\"`$' else char for char in value)
    # Desktop string escaping is decoded before Exec quoting/field expansion.
    quoted = quoted.replace("\\", "\\\\").replace("%", "%%")
    icon = str(application / "desktop/branespace.png").replace("\\", "\\\\")
    return (
        "[Desktop Entry]\nType=Application\nVersion=1.5\nName=Branespace\n"
        "Comment=Open your personal Branespace workspace\n"
        # GIO checks the executable before expanding %%. A fixed system exec
        # trampoline keeps literal percent signs in the application argument.
        # '=' remains refused above because env treats it as an assignment.
        f'Exec=/usr/bin/env -- "{quoted}"\n'
        f"Icon={icon}\n"
        "Terminal=false\nCategories=Utility;\nStartupWMClass=Branespace\n"
    )


def write_entry(application: Path, output: Path) -> None:
    private_directory(application)
    launcher = application / "bin/branespace-desktop"
    if launcher.is_symlink() or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ReleaseValidationError("The application has no executable desktop launcher")
    if not output.is_absolute() or output.suffix != ".desktop":
        raise ReleaseValidationError("Desktop entry output must be an absolute .desktop path")
    private_directory(output.parent)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(entry_contents(application))
    output.chmod(0o600)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_entry(args.application, args.output)


if __name__ == "__main__":
    main()
