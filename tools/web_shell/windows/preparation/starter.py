"""Portable, explicitly pinned starter catalogs for the Windows build stage.

Capture runs on the existing POSIX Git builder. The native Windows stage consumes
one explicitly hashed archive and later checks it using the real Core catalog
reader. This prepares inert sources only; no plugin is installed or activated.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import stat
import zipfile
from pathlib import Path

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import tree

WINDOWS_COMPUTER_PLUGIN = "ai.branespace.provider.computer.local_windows"
INVENTORY = "starter-plugins.json"


def _validate(contents: dict[str, bytes | None]) -> dict:
    tree.tree_paths(contents)
    if any(raw is None for raw in contents.values()) or INVENTORY not in contents:
        raise ReleaseValidationError("Windows starter archive inventory is incomplete")
    try:
        inventory = json.loads(
            contents[INVENTORY], object_pairs_hook=json_object_without_duplicate_keys
        )
    except (ValueError, UnicodeError) as error:
        raise ReleaseValidationError("Windows starter inventory is malformed") from error
    if (
        not isinstance(inventory, dict)
        or set(inventory) != {"schema", "release_qualified", "plugins", "files"}
        or inventory["schema"] != "branespace.desktop_starter_inventory.v1"
        or inventory["release_qualified"] is not False
        or not isinstance(inventory["plugins"], dict)
        or WINDOWS_COMPUTER_PLUGIN not in inventory["plugins"]
        or not isinstance(inventory["files"], dict)
        or set(inventory["files"]) != set(contents) - {INVENTORY}
    ):
        raise ReleaseValidationError("Windows starter inventory identity differs")
    for name, claim in inventory["files"].items():
        raw = contents[name]
        if (
            not isinstance(claim, dict)
            or set(claim) != {"sha256", "size", "executable"}
            or type(claim["executable"]) is not bool
            or type(claim["size"]) is not int
            or claim["size"] != len(raw)
            or claim["sha256"] != "sha256:" + hashlib.sha256(raw).hexdigest()
            or not name.startswith(("plugins/", "plugin-licenses/"))
        ):
            raise ReleaseValidationError("Windows starter payload differs from its inventory")
    return inventory


def read_starter(archive_path: Path, expected_sha256: str) -> tuple[dict[str, bytes], dict]:
    raw = read_regular_input(archive_path, label="Windows starter catalog archive")
    return read_starter_bytes(raw, expected_sha256)


def read_starter_bytes(raw: bytes, expected_sha256: str) -> tuple[dict[str, bytes], dict]:
    """Read the same closed source inventory from a captured build archive."""
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ReleaseValidationError("Windows starter archive differs from its explicit pin")
    contents, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if not 1 <= len(archive.infolist()) <= 8192:
                raise ReleaseValidationError("Windows starter archive exceeds its entry bound")
            for entry in archive.infolist():
                total += entry.file_size
                if (
                    entry.is_dir()
                    or entry.filename in contents
                    or entry.orig_filename != entry.filename
                    or entry.flag_bits & 1
                    or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                    or stat.S_IFMT(entry.external_attr >> 16) not in {0, stat.S_IFREG}
                    or not 0 <= entry.file_size <= 32 * 1024 * 1024
                    or total > 64 * 1024 * 1024
                ):
                    raise ReleaseValidationError("Windows starter archive entry is unsupported")
                contents[entry.filename] = archive.read(entry)
    except (zipfile.BadZipFile, OSError, ValueError) as error:
        raise ReleaseValidationError("Windows starter archive is unreadable") from error
    return contents, _validate(contents)


def capture_starter(sources: tuple, output: Path) -> dict:
    # Git custody and POSIX permissions stay with the existing source owner.
    # Native consumers do not import that implementation or run Git.
    from tools.web_shell.distribution.starter_plugins import capture_starter_plugins

    if not output.is_absolute() or output.parent.resolve(strict=True) != output.parent:
        raise ReleaseValidationError("Starter capture requires a canonical absolute output")
    output.mkdir(mode=0o700)
    source = output / "captured"
    source.mkdir(mode=0o700)
    capture_starter_plugins(sources, source, computer_plugin_id=WINDOWS_COMPUTER_PLUGIN)
    contents = {
        p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob("*") if p.is_file()
    }
    inventory = _validate(contents)
    bundle = output / "windows-starter.zip"
    with zipfile.ZipFile(bundle, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, raw in sorted(contents.items()):
            # Match the desktop payload writer's fixed ZIP timestamp for reproducible owner builds.
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, raw, compress_type=zipfile.ZIP_DEFLATED)
    bundle.chmod(0o600)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    captured, verified = read_starter(bundle, digest)
    if captured != contents or verified != inventory:
        raise ReleaseValidationError("Windows starter archive readback differs")
    report = {
        "qualified": False,
        "archive": bundle.name,
        "sha256": digest,
        "files": len(contents),
        "plugins": len(inventory["plugins"]),
        "computer_plugin": WINDOWS_COMPUTER_PLUGIN,
    }
    path = output / "capture.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    path.chmod(0o600)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        nargs=3,
        action="append",
        required=True,
        metavar=("REPOSITORY", "COMMIT", "CATALOG"),
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from tools.web_shell.distribution.starter_plugins import PluginSource

    try:
        report = capture_starter(
            tuple(
                PluginSource(Path(root), commit, catalog) for root, commit, catalog in args.source
            ),
            args.output,
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Windows starter capture failed: {error}\n")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
