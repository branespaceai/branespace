"""Render and inspect the exact selected Chocolatey recipe before requesting a signature."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.release_foundation.bundle_io import read_regular_input
from tools.web_shell.windows.chocolatey.render import VC_RUNTIME_MINIMUM, render_package
from tools.web_shell.windows.signing.production_recipe import ORIGIN, verify_production_archive

HERE = Path(__file__).resolve().parent
TOOLS = ("branespace.ps1", "chocolateyInstall.ps1", "chocolateyUninstall.ps1", "payload.json")


def render_recipe(
    *,
    manifest: Path,
    sha256: str,
    revision: int,
    output: Path,
    production_archive: Path | None = None,
    signer_sha256: list[str] | None = None,
    community: bool = False,
) -> str:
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
    if (production_archive is None) != (signer_sha256 is None):
        raise ValueError(
            "Production requires the selected archive and an independent signer policy"
        )
    if production_archive is not None:
        verify_production_archive(production_archive, value, revision, signer_sha256)
        origin, channel, pins = ORIGIN, "production", signer_sha256
    else:
        target = json.loads((HERE.parent / "pipeline/rnd-target.json").read_bytes())["distribution"]
        if target["channel"] != "staging":
            raise ValueError("The R&D signing target must select staging")
        origin, channel = target["origin"], "staging"
        pins = [
            json.loads((HERE.parent / "pipeline/native-inputs.json").read_bytes())["signer_sha256"]
        ]
    base = (
        f"{origin}/downloads/windows/{channel}/{selection['version']}/x86_64/{revision}/chocolatey"
    )
    version = render_package(
        output=output,
        payload_manifest=manifest,
        production_archive=production_archive,
        revision=revision,
        channel=channel,
        base_url=base,
        signer_sha256=pins,
        community=community,
        **selection,
    )
    if (output / "tools/payload.json").read_bytes() != raw:
        raise ValueError("The recipe contains a different payload manifest")
    return version


def _metadata(raw: bytes, *, packed: bool = False, community: bool = False) -> dict[str, str]:
    if len(raw) > 16384 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported package metadata")
    document = ET.fromstring(raw)
    namespace = document.tag.removesuffix("package")
    namespaces = {
        "{http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd}",
        "{http://schemas.microsoft.com/packaging/2011/10/nuspec.xsd}",
        "{http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd}",
    }
    if packed and community:
        # Chocolatey 2.7.4 emits this schema for the Community package with its dependency.
        namespaces.add("{http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd}")
    if namespace not in namespaces or document.tag != namespace + "package":
        raise ValueError("Unsupported package metadata namespace")
    nodes = document.findall(namespace + "metadata")
    if len(nodes) != 1 or nodes[0].attrib or document.attrib or (packed and len(document) != 1):
        raise ValueError("Ambiguous package metadata")
    fields = {}
    for node in nodes[0]:
        name = node.tag.removeprefix(namespace)
        if node.tag != namespace + name or name in fields or node.attrib:
            raise ValueError("Unsupported package metadata field")
        if name == "dependencies":
            if (
                len(node) != 1
                or (node.text or "").strip()
                or node[0].tag != namespace + "dependency"
                or len(node[0])
                or (node[0].text or "").strip()
                or (node[0].tail or "").strip()
                or node[0].attrib != {"id": "vcredist140", "version": VC_RUNTIME_MINIMUM}
            ):
                raise ValueError("Unsupported Chocolatey dependency")
            fields[name] = VC_RUNTIME_MINIMUM
            continue
        if len(node):
            raise ValueError("Unsupported package metadata field")
        value = node.text or ""
        # Chocolatey's native packer supplies a trailing slash for bare-host URLs.
        if name.endswith("Url") and re.fullmatch(r"https?://[^/?#]+/", value):
            value = value[:-1]
        fields[name] = value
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
        observed = _metadata(
            archive.read("branespace.nuspec"), packed=True, community="dependencies" in expected
        )
        if observed != expected:
            raise ValueError("The packed recipe metadata differs")
        for name in TOOLS:
            if archive.read("tools/" + name) != (recipe / "tools" / name).read_bytes():
                raise ValueError("The packed recipe differs from the trusted renderer")
    return hashlib.sha256(raw).hexdigest()


def admit_production_recipe(
    *,
    manifest: Path,
    sha256: str,
    revision: int,
    production_archive: Path,
    signer_sha256: list[str],
    package: Path,
    package_sha256: str,
    community: bool = False,
) -> str:
    """Match the independently approved package to the frozen archive and trusted renderer."""
    if not re.fullmatch("[0-9a-f]{64}", package_sha256):
        raise ValueError("An independently selected unsigned package SHA-256 is required")
    with tempfile.TemporaryDirectory(prefix="branespace-recipe-admission-") as directory:
        recipe = Path(directory) / "recipe"
        render_recipe(
            manifest=manifest,
            sha256=sha256,
            revision=revision,
            output=recipe,
            production_archive=production_archive,
            signer_sha256=signer_sha256,
            community=community,
        )
        observed = capture_recipe(recipe=recipe, package=package)
    if observed != package_sha256:
        raise ValueError("The packed recipe differs from the independently approved bytes")
    return observed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    render = commands.add_parser("render")
    render.add_argument("--output", type=Path, required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("--recipe", type=Path, required=True)
    capture.add_argument("--package", type=Path, required=True)
    admit = commands.add_parser("admit-production")
    admit.add_argument("--package", type=Path, required=True)
    admit.add_argument("--package-sha256", required=True)
    for command in (render, admit):
        command.add_argument(
            "--community", action="store_true", help="Select the Community recipe."
        )
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--sha256", required=True)
        command.add_argument("--revision", type=int, required=True)
        command.add_argument("--production-archive", type=Path, required=command is admit)
        command.add_argument("--signer-sha256", action="append", required=command is admit)
    args = vars(parser.parse_args())
    operation = args.pop("operation")
    operations = {
        "render": render_recipe,
        "capture": capture_recipe,
        "admit-production": admit_production_recipe,
    }
    print(operations[operation](**args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
