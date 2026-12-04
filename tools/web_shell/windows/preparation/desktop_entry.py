"""Copy the shared desktop window into one disposable private Windows app.

This R&D command only prepares files. It does not start the application, create
shortcuts/tasks, choose storage, grant browser access or authenticate a release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from branespace.app.runtime.desktop.files import directory, write_bytes
from branespace.app.runtime.desktop.inputs_windows import read_bytes
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.delivery.render import render_updater
from tools.web_shell.windows.preparation.distribution import write_distribution


def prepare_desktop(application: Path, *, distribution: dict | None = None) -> dict:
    if sys.platform != "win32":
        raise ReleaseValidationError("Prepare the Windows desktop on its native host")
    directory(application, private=True)
    desktop = application / "desktop"
    if desktop.exists() or desktop.is_symlink():
        raise ReleaseValidationError("Desktop preparation requires a new desktop directory")
    images = {}
    for name in ("python.exe", "pythonw.exe"):
        raw = read_bytes(application / "runtime" / name, 16 * 1024 * 1024)
        if not raw.startswith(b"MZ"):
            raise ReleaseValidationError("The prepared app is missing a Windows interpreter")
        images[name] = hashlib.sha256(raw).hexdigest()
    source = Path(__file__).parents[2] / "native/desktop_ui.py"
    contents = read_regular_input(source, label="shared desktop window source")
    text = read_regular_input(source.with_name("desktop_text.json"), label="shared desktop text")
    icon = read_regular_input(
        Path(__file__).parents[4] / "shell/desktop/icons/branespace.png", label="desktop icon"
    )
    if not 0 < len(contents) <= 64 * 1024 or not 0 < len(text) <= 64 * 1024:
        raise ReleaseValidationError("Desktop window source exceeds its preparation bound")
    report = {
        "mode": "R&D Windows desktop preparation",
        "release_qualified": False,
        "publication_eligible": False,
        "desktop_source_sha256": hashlib.sha256(contents).hexdigest(),
        "desktop_text_sha256": hashlib.sha256(text).hexdigest(),
        "desktop_icon_sha256": hashlib.sha256(icon).hexdigest(),
        "interpreters": images,
    }
    directory(desktop, private=True, create=True)
    # Preserve partial output if either publication fails; do not silently repeat
    # or replace it. Native private writes retain the existing NTFS custody.
    write_bytes(desktop / "desktop_ui.py", contents)
    write_bytes(desktop / "desktop_text.json", text)
    write_bytes(desktop / "branespace.png", icon)
    if distribution is not None:
        write_distribution(application, distribution)
        updater = render_updater(application).encode()
        if not 0 < len(updater) <= 64 * 1024:
            raise ReleaseValidationError("Desktop updater exceeds its preparation bound")
        write_bytes(desktop / "update.ps1", updater)
        report["updater_sha256"] = hashlib.sha256(updater).hexdigest()
    write_bytes(desktop / "preparation.json", (json.dumps(report, sort_keys=True) + "\n").encode())
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application", type=Path, required=True)
    parser.add_argument(
        "--distribution",
        type=Path,
        help="Owner-selected update origin, track, revision and certificate pins",
    )
    args = parser.parse_args()
    try:
        configuration = None
        if args.distribution is not None:
            raw = read_regular_input(args.distribution, label="Windows update configuration")
            if len(raw) > 8192:
                raise ReleaseValidationError("Windows update configuration exceeds its bound")
            configuration = json.loads(raw)
            if type(configuration) is not dict:
                raise ReleaseValidationError("Explicit Windows distribution must be an object")
        report = prepare_desktop(args.application, distribution=configuration)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Desktop preparation failed: {error}\n")
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
