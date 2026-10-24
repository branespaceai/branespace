"""Render and inspect the exact staging recipe before signing credentials are used."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.release_foundation.bundle_io import read_regular_input
from tools.web_shell.windows.chocolatey.render import render_package

HERE = Path(__file__).resolve().parent
TOOLS = ("branespace.ps1", "chocolateyInstall.ps1", "chocolateyUninstall.ps1", "payload.json")


def render_recipe(*, manifest: Path, sha256: str, revision: int, output: Path) -> str:
    raw = read_regular_input(manifest, label="selected Windows payload manifest")
    if not 1 <= len(raw) <= 4096 or hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError("The manifest differs from its independent selection")
    try:
        value = json.loads(raw)
        selection = {
            name: value[name]
            for name in (
                "version",
                "architecture",
                "compatibility_sha256",
                "archive_sha256",
                "archive_bytes",
            )
        }
    except KeyError, TypeError, ValueError:
        raise ValueError("A complete payload selection is required") from None
    target = json.loads((HERE.parent / "pipeline/rnd-target.json").read_bytes())["distribution"]
    pin = json.loads((HERE.parent / "pipeline/native-inputs.json").read_bytes())["signer_sha256"]
    if target["channel"] != "staging":
        raise ValueError("This signing rehearsal supports staging only")
    base = f"{target['origin']}/downloads/windows/staging/{selection['version']}/x86_64/{revision}/chocolatey"
    return render_package(
        output=output,
        payload_manifest=manifest,
        revision=revision,
        channel="staging",
        base_url=base,
        signer_sha256=[pin],
        **selection,
    )


def _metadata(raw: bytes, *, packed: bool = False) -> dict[str, str]:
    if len(raw) > 16384 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported package metadata")
    document = ET.fromstring(raw)
    namespace = document.tag.removesuffix("package")
    if (
        namespace
        not in {
            "{http://schemas.microsoft.com/packaging/2011/10/nuspec.xsd}",
            "{http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd}",
        }
        or document.tag != namespace + "package"
    ):
        raise ValueError("Unsupported package metadata namespace")
    nodes = document.findall(namespace + "metadata")
    if len(nodes) != 1 or nodes[0].attrib or document.attrib or (packed and len(document) != 1):
        raise ValueError("Ambiguous package metadata")
    fields = {}
    for node in nodes[0]:
        name = node.tag.removeprefix(namespace)
        if node.tag != namespace + name or name in fields or node.attrib or len(node):
            raise ValueError("Unsupported package metadata field")
        value = node.text or ""
        # Chocolatey's native packer supplies a trailing slash for bare-host URLs.
        fields[name] = value.rstrip("/") if name.endswith("Url") else value
    return fields


def capture_recipe(*, recipe: Path, package: Path) -> str:
    """Check the packer's output against the trusted renderer without executing it."""
    raw = read_regular_input(package, label="unsigned Chocolatey recipe")
    if not 1 <= len(raw) <= 16 * 1024**2:
        raise ValueError("The recipe package exceeds its bound")
    expected = _metadata((recipe / "branespace.nuspec").read_bytes())
    if package.name != f"branespace.{expected['version']}.nupkg":
        raise ValueError("The packed recipe identity differs")
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        required = {"_rels/.rels", "[Content_Types].xml", "branespace.nuspec"}
        required.update("tools/" + name for name in TOOLS)
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        extras = set(names) - required
        if (
            len(entries) != 8
            or len(set(names)) != 8
            or len(extras) != 1
            or not required.issubset(names)
            or re.fullmatch(
                r"package/services/metadata/core-properties/[0-9a-f]{32}\.psmdcp",
                next(iter(extras)),
            )
            is None
            or any(not 1 <= entry.file_size <= 1024**2 for entry in entries)
        ):
            raise ValueError("The unsigned recipe inventory differs")
        if _metadata(archive.read("branespace.nuspec"), packed=True) != expected:
            raise ValueError("The packed recipe metadata differs")
        for name in TOOLS:
            if archive.read("tools/" + name) != (recipe / "tools" / name).read_bytes():
                raise ValueError("The packed recipe differs from the trusted renderer")
    return hashlib.sha256(raw).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    render = commands.add_parser("render")
    render.add_argument("--manifest", type=Path, required=True)
    render.add_argument("--sha256", required=True)
    render.add_argument("--revision", type=int, required=True)
    render.add_argument("--output", type=Path, required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("--recipe", type=Path, required=True)
    capture.add_argument("--package", type=Path, required=True)
    args = vars(parser.parse_args())
    operation = args.pop("operation")
    print(render_recipe(**args) if operation == "render" else capture_recipe(**args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
