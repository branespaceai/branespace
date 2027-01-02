"""Prepare an explicit-release Chocolatey recipe without packaging or publishing."""

from __future__ import annotations

import argparse
from pathlib import Path
from xml.etree import ElementTree as ET

from branespace.app.runtime.inspection.chocolatey_version import package_version
from tools.web_shell.windows.delivery.render import render_installer

from .manifest import capture_manifest

VC_RUNTIME_MINIMUM = "14.44.35228"


def render_package(
    *,
    output: Path,
    revision: int,
    payload_manifest: Path,
    community: bool = False,
    **selection: object,
) -> str:
    """Use the same authenticated bootstrap as direct PowerShell installation."""
    version = package_version(selection["version"], revision)
    bootstrap = render_installer(**selection)
    manifest = capture_manifest(payload_manifest, selection)
    package = ET.Element(
        "package", xmlns="http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd"
    )
    metadata = ET.SubElement(package, "metadata")
    for name, value in {
        "id": "branespace",
        "version": version,
        "title": "Branespace",
        "authors": "Branespace",
        "owners": "Branespace",
        "projectUrl": "https://branespace.ai",
        "packageSourceUrl": "https://github.com/branespaceai/branespace",
        "licenseUrl": "https://github.com/branespaceai/branespace/blob/main/LICENSE",
        "requireLicenseAcceptance": "false",
        "docsUrl": "https://docs.branespace.ai",
        "tags": "branespace ai local-first",
        "summary": "Branespace application and background runtime",
        "description": (
            "Install Branespace for Windows with authenticated application files. "
            "Choose your instance database during setup. Application updates coordinate "
            "with registered instances; uninstall preserves instance data."
        ),
    }.items():
        ET.SubElement(metadata, name).text = value
    if community:
        ET.SubElement(metadata, "iconUrl").text = "https://branespace.ai/favicon.png"
        ET.SubElement(metadata, "releaseNotes").text = (
            "The Community package installs the Microsoft Visual C++ v14 runtime "
            "required by the Windows x64 application."
        )
        ET.SubElement(
            ET.SubElement(metadata, "dependencies"),
            "dependency",
            id="vcredist140",
            version=VC_RUNTIME_MINIMUM,
        )
    ET.SubElement(ET.SubElement(package, "files"), "file", src=r"tools\**", target="tools")
    ET.indent(package, space="  ")
    # Validate all release inputs before creating the fresh output. Existing recipes
    # and packages are never silently replaced.
    output.mkdir()
    tools = output / "tools"
    tools.mkdir()
    (output / "branespace.nuspec").write_bytes(
        ET.tostring(package, encoding="utf-8", xml_declaration=True)
    )
    (tools / "branespace.ps1").write_text(bootstrap, encoding="utf-8", newline="\n")
    (tools / "payload.json").write_bytes(manifest)
    source = Path(__file__).parent
    for name in ("chocolateyInstall.ps1", "chocolateyUninstall.ps1"):
        (tools / name).write_text((source / name).read_text(), encoding="utf-8", newline="\n")
    return version


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "channel",
        "base-url",
        "version",
        "architecture",
        "compatibility-sha256",
        "archive-sha256",
    ):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--payload-manifest", type=Path, required=True)
    parser.add_argument("--production-archive", type=Path, help="Required for production x64")
    parser.add_argument(
        "--community", action="store_true", help="Render the Community feed recipe."
    )
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--archive-bytes", type=int, required=True)
    parser.add_argument("--signer-sha256", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    print(render_package(**vars(parser.parse_args())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
