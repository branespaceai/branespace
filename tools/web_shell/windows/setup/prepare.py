"""Prepare an x64 graphical Setup from the exact selected public Windows deliveries."""

import argparse
import hashlib
import json
import re
import shutil
import zipfile
from pathlib import Path

from branespace.app.runtime.inspection.chocolatey_version import package_version
from branespace.app.runtime.web_shell import runtime_support
from tools.web_shell.windows.chocolatey.verifier import FILES as VERIFIER_FILES


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _verify_report(path: Path, fields: dict) -> None:
    report = json.loads(path.read_bytes())
    if report.get("verified") is not True or any(
        report.get(key) != value for key, value in fields.items()
    ):
        raise ValueError(f"{path.parent.name} package verification differs from the selected input")


def _entry(path: Path, name: str, maximum: int) -> bytes:
    with zipfile.ZipFile(path) as archive:
        (entry,) = [info for info in archive.infolist() if info.filename.casefold() == name]
        if entry.filename != name or not 0 < entry.file_size <= maximum:
            raise ValueError(f"Invalid Windows payload entry {name}")
        return archive.read(entry)


def windows_bounds(path: Path, digest: str) -> tuple[str, str, tuple[int, ...]]:
    """Bind the client interval and any Server builds to the selected compatibility record."""
    raw = _entry(path, "release/shell-compatibility.json", 65536)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Windows compatibility record differs from the selected input")
    profile = runtime_support.validate_profile(json.loads(raw)["envelope"]["support_profile"])
    system = profile["operating_system"]
    if (
        profile["architecture"] != "x86_64"
        or system["name"] != "windows"
        or system["kind"] != "client"
    ):
        raise ValueError("Setup requires a Windows x64 client profile")
    low, high = (
        runtime_support.version(system["versions"][key]) for key in ("minimum", "maximum_exclusive")
    )
    if low[3] or high[3]:
        raise ValueError("Windows Setup requires support bounds at build precision")
    servers = tuple(system.get("server_desktop_builds", ()))
    return ".".join(map(str, low)), ".".join(map(str, high)), servers


def _label(path: Path):
    raw = _entry(path, "distribution.json", 8192)
    record = json.loads(raw)
    if (
        record["schema"] != "branespace.application_distribution.v1"
        or record["platform"] != "windows"
        or record["architecture"] != "x86_64"
        or (record["channel"], record["track"], record["origin"])
        != ("production", "stable", "https://branespace.ai")
        or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", record["version"])
        or type(record["revision"]) is not int
        or not 1 <= record["revision"] <= 9999
        or record["installation_owner"] not in {"chocolatey", "direct"}
    ):
        raise ValueError("Expected a recognized production Windows distribution")
    return record, hashlib.sha256(raw).hexdigest()


def _verified_payload(base: Path, row: dict, publisher: str, *, archive_only=False):
    """Only complete, verified deliveries can supply a repair command."""
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", row["compatibility_sha256"]):
        raise ValueError("Invalid selected compatibility digest")
    pins = {}
    for name, field, maximum in (
        ("payload.json", "manifest", 4096),
        ("payload.cat", "catalog", 16 * 1024**2),
        ("BranespaceInstaller.exe", "installer", 64 * 1024**2),
        ("application.zip", "archive", 2**31 - 1),
    ):
        if archive_only and field != "archive":
            continue
        file = base / "payload" / name
        size = file.stat().st_size
        if not 0 < size <= maximum:
            raise ValueError("Unexpected Windows delivery size")
        pins[field] = (size, _digest(file))
    _verify_report(
        base / "payload-verification.json",
        dict(
            schema="branespace.windows_download_observation.v1",
            scope="payload",
            version=row["version"],
            architecture="x86_64",
            compatibility_sha256=row["compatibility_sha256"][7:],
            archive_bytes=pins["archive"][0],
            catalog_signer_sha256=publisher,
            installer_signer_sha256=publisher,
            **{name + "_sha256": digest for name, (_, digest) in pins.items()},
        ),
    )
    return pins


def prepare(output: Path, direct: Path, chocolatey: Path, previous: list[Path]):
    records = [
        (base, *_label(base / "payload/application.zip"))
        for base in (direct, chocolatey, *previous)
    ]
    (_, target, _), (_, managed, managed_hash) = records[:2]
    expected = target | {"installation_owner": "chocolatey"}
    if target["installation_owner"] != "direct" or expected != managed:
        raise ValueError("The direct and Chocolatey releases must match")
    version, revision = target["version"], target["revision"]
    package = package_version(version, revision)
    (publisher,) = target["signer_sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", publisher):
        raise ValueError("A Windows publisher fingerprint is required")
    entries = []
    pins = {}
    direct_releases = []
    seen = set()
    for base, row, digest in records:
        owner = row["installation_owner"]
        identity = (owner, row["revision"])
        if (
            row["version"] != version
            or row["revision"] > revision
            or row["signer_sha256"] != target["signer_sha256"]
            or identity in seen
        ):
            raise ValueError("Unrecognized update source")
        seen.add(identity)
        entries.append(f"{digest} {owner} {package_version(version, row['revision'])}")
        # Historical managed releases are recognition-only. A direct repair
        # needs the original signed payload, even when Setup itself is newer.
        archive_only = base != chocolatey and owner == "chocolatey"
        if owner == "direct" and base != direct:
            parts = ("payload.json", "payload.cat", "BranespaceInstaller.exe")
            count = sum((base / "payload" / name).is_file() for name in parts)
            if count not in (0, len(parts)):
                raise ValueError("Incomplete Windows repair payload")
            archive_only = count == 0
        payload = _verified_payload(base, row, publisher, archive_only=archive_only)
        if archive_only:
            continue
        if owner == "direct":
            values = [row["revision"], digest, row["compatibility_sha256"][7:]]
            for file in ("manifest", "catalog", "installer", "archive"):
                values.extend(payload[file])
            direct_releases.append("new DirectRelease(" + ", ".join(map(json.dumps, values)) + ")")
        else:
            for field, (size, sha) in payload.items():
                pins[f"MANAGED_{field.upper()}_SHA"] = sha
                pins[f"MANAGED_{field.upper()}_BYTES"] = size
    script, recipe = direct / "install.ps1", chocolatey / f"branespace.{package}.nupkg"
    if not 0 < recipe.stat().st_size <= 16 * 1024**2 or not 0 < script.stat().st_size <= 262144:
        raise ValueError("Unexpected installer resource size")
    compatibility = target["compatibility_sha256"][7:]
    script_sha, recipe_sha = _digest(script), _digest(recipe)
    _verify_report(
        direct / "owner-verification.json",
        dict(
            schema="branespace.windows_bootstrap_signature.v1",
            signed_sha256=script_sha,
            signed_bytes=script.stat().st_size,
            timestamped=True,
            signer_sha256=publisher,
        ),
    )
    _verify_report(
        chocolatey / "owner-verification.json",
        dict(
            schema="branespace.chocolatey_package_observation.v1",
            version=version,
            revision=revision,
            package_version=package,
            compatibility_sha256=compatibility,
            package_sha256=recipe_sha,
            package_bytes=recipe.stat().st_size,
            allowed_signer_sha256=[publisher],
        ),
    )
    bounds = windows_bounds(direct / "payload/application.zip", compatibility)
    if windows_bounds(chocolatey / "payload/application.zip", compatibility) != bounds:
        raise ValueError("The Windows installers require different operating systems")
    windows_min, windows_max, server_builds = bounds
    directory = Path(__file__).parent
    text = (
        (directory / "Program.cs").read_text() + "\n" + (directory / "WindowsHost.cs").read_text()
    )
    recovery = (directory / "Recovery.cs").read_text()
    verifier_bytes, verifier_sha = VERIFIER_FILES["desktop/nuget.exe"]
    pins.update(
        {
            "WINDOWS_MIN": windows_min,
            "WINDOWS_MAX": windows_max,
            "SERVER_DESKTOP_BUILDS": ", ".join(map(str, server_builds)),
            "PACKAGE_VERSION": package,
            "DIRECT_ORIGIN": f"https://branespace.ai/downloads/windows/production/{version}/x86_64/{revision}",
            "PACKAGE_SHA256": recipe_sha,
            "PACKAGE_BYTES": recipe.stat().st_size,
            "DIRECT_RELEASES": ",\n        ".join(direct_releases),
            "MANAGED_LABEL": managed_hash,
            "PUBLISHER": publisher,
            "COMPATIBILITY": compatibility,
            "NUGET_SHA256": verifier_sha,
            "NUGET_BYTES": verifier_bytes,
            "PRODUCT_VERSION": version,
            "REVISION": revision,
        }
    )
    for key, value in pins.items():
        if f"@{key}@" not in text and f"@{key}@" not in recovery:
            raise ValueError(f"Unknown Setup input {key}")
        text = text.replace(f"@{key}@", str(value))
        recovery = recovery.replace(f"@{key}@", str(value))
    if re.search(r"@[A-Z_]+@", text + recovery):
        raise ValueError("Setup contains an unbound release input")
    output.mkdir()
    (output / "Program.cs").write_text(text, encoding="utf-8-sig")
    (output / "Recovery.cs").write_text(recovery, encoding="utf-8-sig")
    (output / "owners.txt").write_text("\n".join(sorted(set(entries))) + "\n", encoding="ascii")
    shutil.copyfile(script, output / "install.ps1")
    for source in (
        directory / "build.ps1",
        directory.parent / "chocolatey/protected.cs",
        directory.parent / "delivery/staging.cs",
        directory.parent / "launchers/BranespaceInstaller.manifest",
        directory.parent / "launchers/Branespace.ico",
    ):
        shutil.copyfile(source, output / source.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "direct", "chocolatey"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--previous", action="append", type=Path, default=[])
    prepare(**vars(parser.parse_args()))
