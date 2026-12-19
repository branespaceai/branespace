"""Bind one prepared desktop runtime to exact Core and plugin inputs.

This is the platform-neutral input record consumed by a v2 Web Shell tuple.
It supplies no qualification or publication authority. The legacy engineering
candidate lock and its acceptance evidence remain a separate unchanged format.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from branespace.app.runtime.desktop.files import directory, write_bytes  # noqa: E402
from branespace.app.runtime.web_shell.installed_core import (  # noqa: E402
    DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
    WebShellReleaseError,
    canonical_json_bytes,
    capture_release_file,
    sha256,
    validate_desktop_release_inputs,
    validate_desktop_runtime_binding,
)
from branespace.app.runtime.web_shell.runtime_support import (  # noqa: E402
    RuntimeHost,
    architecture,
    current_host,
)
from branespace.kernel.domain.substrate.json_values import (  # noqa: E402
    json_object_without_duplicate_keys,
)


def create_desktop_release_inputs(
    *,
    core_commit: str,
    core_wheel: bytes,
    preparation: bytes,
    starter_inventory: bytes,
    dependency_lock: bytes,
    observed_host: RuntimeHost,
) -> bytes:
    """Derive byte identities; never inherit another platform's release claims."""
    try:
        prepared = json.loads(preparation, object_pairs_hook=json_object_without_duplicate_keys)
        version = prepared["packages"]["branespace"]["version"]
    except (KeyError, TypeError, ValueError, UnicodeError) as error:
        raise WebShellReleaseError("Prepared Core package coordinate is unavailable.") from error
    if type(observed_host) is not RuntimeHost:
        raise WebShellReleaseError("An exact native host observation is required.")
    host = dataclasses.asdict(observed_host)
    host["operating_system_version"] = host.pop("os_version")
    host["architecture"] = architecture(host["architecture"])
    record = {
        "schema_id": DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
        "schema_version": 1,
        "release": {"product": "branespace", "version": version},
        "source_pins": {"core": {"repository_id": "branespace", "commit": core_commit}},
        "observed_host": host,
        "artifacts": {
            name: {"sha256": sha256(raw)}
            for name, raw in (
                ("core_wheel", core_wheel),
                ("runtime_preparation", preparation),
                ("starter_inventory", starter_inventory),
                ("dependency_lock", dependency_lock),
            )
        },
    }
    validate_desktop_release_inputs(record)
    validate_desktop_runtime_binding(
        record, preparation_bytes=preparation, starter_bytes=starter_inventory
    )
    return canonical_json_bytes(record)


def _starter_inventory(runtime: Path, host: RuntimeHost) -> Path:
    root = runtime.parent if host.operating_system == "windows" else runtime.parent / "starter"
    return root / "starter-plugins.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--core-wheel", type=Path, required=True)
    parser.add_argument("--dependency-lock", type=Path, required=True)
    parser.add_argument("--core-commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    runtime = args.runtime.resolve(strict=True)
    if runtime != Path(sys.prefix).resolve(strict=True):
        parser.error("Run this command with the selected prepared runtime's Python interpreter.")
    host = current_host()
    paths = {
        "core_wheel": args.core_wheel,
        "preparation": runtime / "desktop-runtime.json",
        "starter_inventory": _starter_inventory(runtime, host),
        "dependency_lock": args.dependency_lock,
    }
    captured = {name: capture_release_file(path, role=name) for name, path in paths.items()}
    raw = create_desktop_release_inputs(
        core_commit=args.core_commit,
        observed_host=host,
        **{name: value.contents for name, value in captured.items()},
    )
    for name, path in paths.items():
        if capture_release_file(path, role=name) != captured[name]:
            raise WebShellReleaseError("A selected desktop input changed during capture.")
    if not args.output.is_absolute() or args.output.exists() or args.output.is_symlink():
        parser.error("Choose a fresh absolute output path in an existing private directory.")
    directory(args.output.parent, private=True)
    write_bytes(args.output, raw)
    if capture_release_file(args.output, role="Desktop release inputs").contents != raw:
        raise WebShellReleaseError("Desktop input record readback differs.")
    print(json.dumps({"qualified": False, "sha256": sha256(raw), "path": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
