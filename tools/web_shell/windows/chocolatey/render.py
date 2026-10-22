"""Prepare an explicit-release Chocolatey recipe without packaging or publishing."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.web_shell.windows.delivery.render import render_installer


def render_package(*, output: Path, **selection: object) -> str:
    """Use the same authenticated bootstrap as direct PowerShell installation."""
    bootstrap = render_installer(**selection)
    version = str(selection["version"])
    match = re.fullmatch(r"(.+?)(a|b|rc)([1-9][0-9]{0,3})", version)
    if match:
        label = {"a": "alpha", "b": "beta", "rc": "rc"}[match[2]]
        version = f"{match[1]}-{label}{int(match[3]):04d}"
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
    parser.add_argument("--archive-bytes", type=int, required=True)
    parser.add_argument("--signer-sha256", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    print(render_package(**vars(parser.parse_args())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
