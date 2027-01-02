"""Render an explicit-release PowerShell bootstrap; publish and execute nothing."""

from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

_VERSION = r"(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:(?:a|b|rc)[1-9][0-9]{0,3})?"
_HEX = r"[0-9a-f]{64}"


def _production_preflight(
    archive: Path | None, archive_bytes: int, archive_sha256: str, compatibility_sha256: str
) -> str:
    from tools.web_shell.windows.setup.prepare import windows_bounds

    if archive is None or archive.stat().st_size != archive_bytes:
        raise ValueError("Select the exact production archive for Windows x64.")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != archive_sha256:
            raise ValueError("The production archive differs from the selected input.")
    minimum, maximum, servers = windows_bounds(archive, compatibility_sha256)
    builds = ",".join(map(str, servers))
    source = (Path(__file__).parents[1] / "setup/WindowsHost.cs").read_text()
    return f"""if ($Action -eq 'Install') {{
    if (-not ('Branespace.WindowsHostV1' -as [type])) {{
        Add-Type -TypeDefinition @'
{source}
'@
    }}
    [Branespace.WindowsHostV1]::CheckWindows([version]'{minimum}', [version]'{maximum}', [int[]]@({builds}))
}}
"""


def render_installer(
    *,
    channel: str,
    base_url: str,
    version: str,
    architecture: str,
    compatibility_sha256: str,
    archive_sha256: str,
    archive_bytes: int,
    signer_sha256: list[str],
    production_archive: Path | None = None,
) -> str:
    """Owner-supplied coordinates and pins are inputs, never discovered from a feed."""
    if channel not in {"staging", "production"} or architecture not in {"x86_64", "arm64"}:
        raise ValueError("Select a native Windows architecture and distribution channel.")
    if not re.fullmatch(_VERSION, version):
        raise ValueError("Select an exact supported release version.")
    parts = urlsplit(base_url)
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError("Invalid release-server port.") from error
    if (
        parts.scheme != "https"
        or base_url != parts.geturl()
        or not parts.hostname
        or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?", parts.netloc)
        or parts.username is not None
        or parts.password is not None
        or (port is not None and not 1 <= port <= 65535)
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"(?:/[A-Za-z0-9._-]+)*", parts.path)
        or any(part in {".", ".."} for part in parts.path.split("/"))
    ):
        raise ValueError(
            "Select a canonical HTTPS release directory without credentials or traversal."
        )
    if architecture == "arm64" and not re.fullmatch(
        rf"/downloads/windows/{channel}/{re.escape(version)}/arm64/[1-9][0-9]{{0,3}}", parts.path
    ):
        raise ValueError("Select the immutable direct Windows ARM64 release directory.")
    if (
        not re.fullmatch(_HEX, compatibility_sha256)
        or not re.fullmatch(_HEX, archive_sha256)
        or type(archive_bytes) is not int
        or not 0 < archive_bytes <= 2**63 - 1
        or not 1 <= len(signer_sha256) <= 8
        or len(set(signer_sha256)) != len(signer_sha256)
        or any(not re.fullmatch(_HEX, value) for value in signer_sha256)
    ):
        raise ValueError("Complete immutable coordinates and unique certificate pins are required.")
    values = {
        "Channel": channel,
        "BaseUrl": base_url,
        "ExpectedVersion": version,
        "ExpectedArchitecture": architecture,
        "ExpectedCompatibilitySha256": compatibility_sha256,
        "ExpectedArchiveSha256": archive_sha256,
    }
    pins = "\n".join(f"${name}='{value}'" for name, value in values.items())
    pins += f"\n[long]$ExpectedArchiveBytes={archive_bytes}\n$AllowedSignerSha256=@("
    pins += ",".join(f"'{value}'" for value in signer_sha256) + ")"
    parameters = (
        "param([string]$ApplicationDirectory='', [string]$PayloadDirectory='',\n"
        "    [ValidateSet('Install','Uninstall','Repair','Status')][string]$Action='Install',\n"
        "    [string]$RepairRequestId='', [switch]$Resume)"
    )
    directory = Path(__file__).parent
    preflight = ""
    if channel == "production" and architecture == "x86_64":
        preflight = _production_preflight(
            production_archive, archive_bytes, archive_sha256, compatibility_sha256
        )
    status = (
        (directory / "pending_action.ps1")
        .read_text()
        .replace("# DIRECT_REPAIR", (directory / "direct_repair.ps1").read_text())
        .replace("# EMBEDDED_STATUS_REPORT", (directory / "inspect_pending.ps1").read_text())
    )
    return _render(
        parameters,
        pins,
        preflight=preflight,
        status=status,
        acquire=(directory / "direct_manifest.ps1").read_text(),
        transaction_start="function Invoke-BranespacePackageTransaction {",
        transaction_end="}\n" + (directory / "complete_direct_repair.ps1").read_text(),
    )


def _render(
    parameters: str,
    pins: str,
    *,
    preflight="",
    manifest="",
    verified="",
    finish="",
    acquire=None,
    operation=None,
    status="",
    transaction_start="",
    transaction_end="",
) -> str:
    directory = Path(__file__).parent
    replacements = {
        "# COMMAND_PARAMETERS": parameters,
        "# ACQUIRE_MANIFEST": acquire or "    Copy-BranespaceInput 'payload.json' 4096",
        "# INSTALL_OPERATION": operation or (directory / "operation.ps1").read_text(),
        "# RELEASE_PINS": pins,
        "# PENDING_STATUS": status,
        "# MANIFEST_SELECTION": manifest,
        "# VERIFIED_SELECTION": verified,
        "# COMMAND_FINISH": finish,
        "# TRANSACTION_START": transaction_start,
        "# TRANSACTION_END": transaction_end,
        "# EMBEDDED_VERIFIER": (directory.parents[1] / "delivery/verify_windows.ps1").read_text(),
        "# EMBEDDED_STAGING": (directory / "staging.cs").read_text(),
        "# PRODUCTION_WINDOWS\n": preflight,
    }
    script = (directory / "install.ps1").read_text()
    for marker, source in replacements.items():
        if script.count(marker) != 1:
            raise ValueError("The installer template has an ambiguous insertion point.")
        script = script.replace(marker, source)
    return script


def render_updater(application: Path) -> str:
    """Bundle the installed publisher policy; an index cannot supply code or pins."""
    import base64
    import json

    from branespace.app.runtime.desktop import inputs
    from branespace.app.runtime.inspection.application_updates import read_distribution

    distribution = read_distribution(application)
    if (
        distribution is None
        or distribution.platform != "windows"
        or distribution.architecture not in {"x86_64", "arm64"}
        or (distribution.architecture == "arm64" and distribution.installation_owner != "direct")
    ):
        raise ValueError("The updater requires a prepared Windows distribution")
    current = inputs.read_json(application / "distribution.json")
    template = current | {
        "version": "~VERSION~",
        "revision": "~REVISION~",
        "compatibility_sha256": "sha256:~COMPAT~",
    }
    raw = json.dumps(template, sort_keys=True) + "\n"
    encoded = base64.b64encode(raw.encode()).decode()
    values = {
        "InstalledConfigurationSha256": distribution.configuration_sha256,
        "UpdateOrigin": distribution.origin,
        "Channel": distribution.channel,
        "InstalledVersion": distribution.version,
        "InstalledOwner": distribution.installation_owner,
        "ExpectedArchitecture": distribution.architecture,
        "DistributionTemplate": encoded,
    }
    constants = "\n".join(f"${name}='{value}'" for name, value in values.items())
    constants += f"\n[int]$InstalledRevision={distribution.revision}\n$AllowedSignerSha256=@("
    constants += ",".join(f"'{pin}'" for pin in distribution.signer_sha256) + ")\n"
    directory = Path(__file__).parent
    parameters = (
        "param([Parameter(Mandatory=$true)][string]$Selection, [int]$DesktopProcess=0, "
        "[long]$DesktopStarted=0, [switch]$Interactive)\n"
        "$Action='Install';$PayloadDirectory='';$RepairRequestId='';$ApplicationDirectory=''"
    )
    options = {}
    extra = ""
    if distribution.installation_owner == "chocolatey":
        from tools.web_shell.windows.chocolatey.verifier import EXECUTABLE_SHA256

        chocolatey = directory.parent / "chocolatey"
        extra = "\n".join(
            (chocolatey / name).read_text() for name in ("nuget.ps1", "admission.ps1", "update.ps1")
        ).replace("# PINNED_VERIFIER", EXECUTABLE_SHA256)
        extra = extra.replace("# PROTECTED_MANAGER", (chocolatey / "protected.cs").read_text())
        options = {
            "acquire": (chocolatey / "acquire.ps1")
            .read_text()
            .replace("# PINNED_VERIFIER", EXECUTABLE_SHA256),
            "operation": (chocolatey / "operation.ps1").read_text(),
        }
    script = _render(
        parameters,
        constants + (directory / "update.ps1").read_text() + "\n" + extra,
        manifest=(directory / "update_manifest.ps1").read_text(),
        verified=(directory / "update_policy.ps1").read_text(),
        **options,
    )
    script = script.replace(
        "Set-StrictMode -Version Latest", "try {\nSet-StrictMode -Version Latest", 1
    )
    return script + (
        "\n} catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }\n"
        "finally { if ($Interactive) {[void](Read-Host 'Press Enter to close the Branespace installer')} }\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in (
        "channel",
        "base-url",
        "version",
        "architecture",
        "compatibility-sha256",
        "archive-sha256",
    ):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--archive-bytes", type=int, required=True)
    parser.add_argument("--production-archive", type=Path, help="Required for production x64")
    parser.add_argument("--signer-sha256", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = vars(parser.parse_args())
    output = arguments.pop("output")
    script = render_installer(**arguments)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(script)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
