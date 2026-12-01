"""Disposable public Windows Server Chocolatey lifecycle. Every returned field is public."""

import base64
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(os.environ["RUNNER_TEMP"]) / "branespace-community-verifier"
BASE = "https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1/chocolatey/"
GALLERY = "https://community.chocolatey.org/api/v2/"
APP = Path(os.environ["PROGRAMFILES"]) / "Branespace"
LIB = Path(os.environ["CHOCOLATEYINSTALL"]) / "lib"
REPORT = {
    "checks": {},
    "research_only": True,
    "recipe_source": "c09e886eaeb0c0b15daaa278ae616df3fd7e55c5",
}
FEED = ROOT / "local-feed"
FLOOR = (14, 44, 35228)
EXPECTED = {
    "payload.json": "4ed6e6ac78e470b457dea3650c03cd0f6490a495c183f060c431b42ba2648369",
    "application.zip": "33d8b7f30ae232316c824e934aa8dfe6df2fd49a46cdeb5f28c5182714bbc386",
    "branespace.0.1.0.1.nupkg": "96c740a56f57f97cf579889984e2e6c2858cdb56e66a2689e958aaca9d2e7ec1",
}
SIGNER = "c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af"
TOOLS = [
    "tools/branespace.ps1",
    "tools/chocolateyInstall.ps1",
    "tools/chocolateyUninstall.ps1",
    "tools/payload.json",
]


def mark(stage, result):
    REPORT["checks"][stage] = result
    (ROOT / "result.json").write_text(json.dumps(REPORT, indent=2) + "\n", encoding="utf-8")
    print(stage, json.dumps(result), flush=True)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(stage, argv, *, timeout=210, codes=(0,)):
    now = time.monotonic()
    p = subprocess.run(argv, capture_output=True, timeout=timeout)
    text = (p.stdout + p.stderr).decode("utf-8", errors="replace")
    indicators = {
        "dependency_absent": r"Unable to resolve dependency|Unable to find package .?vcredist",
        "community_version_used": r" branespace .* from (?:the )?source.*community\.chocolatey",
        "missing_system_runtime": r"missing MSVCP140\.dll",
        "release_download_failed": (
            r"release server did not return|release file exceeds|not successful: 4\d\d"
        ),
        "sha_or_signature_refused": (
            r"signature.*(?:invalid|not valid)|did not retain the selected inputs|certificate chain"
        ),
        "native_shared_install_completed": r"Branespace 0\.1\.0 installed\.",
        "native_shared_remove_completed": r"Branespace 0\.1\.0 removed; instance data retained\.",
        "native_installer_failed": r"Native installer exit [0-9]+|Branespace installation did not complete",
        "permission_refused": r"access (?:is )?denied|unauthorizedaccessexception",
        "package_missing": r"package was not found|unable to find package|not installed",
        "dependency_installed": r"install of vcredist140 was successful",
        "dependency_current": r"vcredist140.*already installed",
        "resolver_package_source_mapping": r"PackageSourceMapping|Package source mapping",
    }
    details = {
        "exit": p.returncode,
        "seconds": round(time.monotonic() - now, 2),
        "categories": [k for k, s in indicators.items() if re.search(s, text, re.I)],
    }
    native = re.search(r"Native installer exit (\d+):.*?phase=([a-z-]+)", text, re.I | re.S)
    if native:
        details.update(native_exit=int(native.group(1)), native_phase=native.group(2)[:48])
    mark(stage, details)
    if p.returncode not in codes:
        raise RuntimeError(stage + " returned " + str(p.returncode))
    return text


def version(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", text):
        raise ValueError("Invalid public package version")
    return tuple(map(int, text.split(".")))


def metadata(raw):
    node = ET.fromstring(raw).find("{*}metadata")
    return (
        node.findtext("{*}id"),
        node.findtext("{*}version"),
        [item.attrib for item in node.findall("{*}dependencies/{*}dependency")],
    )


def vcredist_state():
    path = LIB / "vcredist140" / "vcredist140.nuspec"
    registered = metadata(path.read_bytes())[1] if path.is_file() else None
    if registered is not None:
        version(registered)
    dll = Path(os.environ["SYSTEMROOT"]) / "System32" / "msvcp140.dll"
    if not dll.is_file():
        return {"registered": registered, "system_dll": False}
    ps = (
        "$d=(Get-Item -LiteralPath ([IO.Path]::Combine([Environment]::SystemDirectory,'msvcp140.dll'))).VersionInfo;"
        "Write-Output ('{0}.{1}.{2}.{3}' -f $d.FileMajorPart,$d.FileMinorPart,$d.FileBuildPart,$d.FilePrivatePart)"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
        check=True,
        stdout=subprocess.PIPE,
        timeout=30,
    )
    value = result.stdout.decode().strip()
    version(value)
    return {
        "registered": registered,
        "system_dll": True,
        "dll_version": value,
        "dll_sha256": sha(dll),
    }


def app_state():
    return {
        "program_files": APP.exists(),
        "package_registered": (LIB / "branespace").exists(),
        "private_instance": (Path.home() / ".branespace").exists(),
    }


def public_inputs():
    payload = ROOT / "published"
    payload.mkdir()
    for name, digest in EXPECTED.items():
        dest = payload / name
        command(
            "download_" + name,
            [
                "curl.exe",
                "--fail",
                "--silent",
                "--show-error",
                "--proto",
                "=https",
                "--max-time",
                "180",
                "--output",
                str(dest),
                BASE + name,
            ],
        )
        if sha(dest) != digest:
            raise ValueError("Published file mismatch")
    FEED.mkdir()
    rendered = ROOT / "rendered"
    args = [
        "--manifest",
        str(payload / "payload.json"),
        "--sha256",
        EXPECTED["payload.json"],
        "--revision",
        "1",
        "--production-archive",
        str(payload / "application.zip"),
        "--signer-sha256",
        SIGNER,
        "--community",
    ]
    script = [sys.executable, "-B", "-m", "tools.web_shell.windows.signing.chocolatey_recipe"]
    command("render", [*script, "render", *args, "--output", str(rendered)])
    if (
        sha(rendered / "branespace.nuspec")
        != "51118787449b58bb0cf5efa7fee7379806649b7fd921a7ef52f6f4fd09da2cb9"
    ):
        raise ValueError("Community recipe is different from the selected R&D subject")
    with zipfile.ZipFile(payload / "branespace.0.1.0.1.nupkg") as published:
        if not all((rendered / n).read_bytes() == published.read(n) for n in TOOLS):
            raise ValueError("Issued payload or program changed")
    command(
        "pack",
        [
            "choco.exe",
            "pack",
            str(rendered / "branespace.nuspec"),
            "--outputdirectory",
            str(FEED),
            "--no-progress",
        ],
    )
    package = FEED / "branespace.0.1.0.1.nupkg"
    digest = sha(package)
    command(
        "admit",
        [*script, "admit-production", *args, "--package", str(package), "--package-sha256", digest],
    )
    with zipfile.ZipFile(package) as archive:
        if (
            len(archive.namelist()) != 8
            or ".signature.p7s" in archive.namelist()
            or metadata(archive.read("branespace.nuspec"))
            != ("branespace", "0.1.0.1", [{"id": "vcredist140", "version": "14.44.35228"}])
        ):
            raise ValueError("Unexpected local package coordinate")
    mark(
        "selected",
        {
            "unsigned_rnd_sha256": digest,
            "issued_project_sha256": EXPECTED["branespace.0.1.0.1.nupkg"],
            "native_prague_input": "eadf326d40d6620f6dfb4804eeea6b755a3e13b90a30646e725c2f00fd24277d",
            "matching_original_tool_count": 4,
        },
    )
    return payload, rendered, package


def fresh_resolution(payload, pkg):
    # The fresh NuGet output directory tests real resolution independently of any
    # machine packages already present on a hosted development image.
    nuget = ROOT / "nuget.exe"
    with zipfile.ZipFile(payload / "application.zip") as a:
        nuget.write_bytes(a.read("desktop/nuget.exe"))
    config = ET.Element("configuration")
    sources = ET.SubElement(config, "packageSources")
    ET.SubElement(sources, "clear")
    ET.SubElement(sources, "add", key="candidate", value=str(FEED))
    ET.SubElement(sources, "add", key="gallery", value=GALLERY)
    mapping = ET.SubElement(config, "packageSourceMapping")
    ET.SubElement(
        ET.SubElement(mapping, "packageSource", key="candidate"), "package", pattern="branespace"
    )
    ET.SubElement(ET.SubElement(mapping, "packageSource", key="gallery"), "package", pattern="*")
    conf = ROOT / "NuGet.Config"
    ET.ElementTree(config).write(conf, encoding="utf-8", xml_declaration=True)
    target = ROOT / "resolution"
    command(
        "fresh_resolver",
        [
            str(nuget),
            "install",
            "branespace",
            "-Version",
            "0.1.0.1",
            "-ConfigFile",
            str(conf),
            "-OutputDirectory",
            str(target),
            "-PackageSaveMode",
            "nupkg",
            "-DependencyVersion",
            "Highest",
            "-NoHttpCache",
            "-DirectDownload",
            "-NonInteractive",
            "-Verbosity",
            "quiet",
        ],
        timeout=240,
    )
    roots = list(target.glob("branespace.0.1.0.1/*.nupkg"))
    deps = list(target.glob("vcredist140.*/*.nupkg"))
    if len(roots) != 1 or sha(roots[0]) != sha(pkg) or len(deps) != 1:
        raise ValueError("Ambiguous dependency resolution")
    with zipfile.ZipFile(deps[0]) as z:
        depid, depver, _ = metadata(z.read("vcredist140.nuspec"))
    if depid.lower() != "vcredist140" or version(depver) < FLOOR:
        raise ValueError("Dependency floor refused")
    return depver, deps[0]


def check_gallery(path, ver):
    url = GALLERY + "Packages(Id='vcredist140',Version='" + ver + "')"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/atom+xml", "User-Agent": "Branespace-Chocolatey-RD/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        data = res.read(100000)
    prop = ET.fromstring(data).find(".//{*}properties")
    if (
        prop.findtext("{*}IsApproved") != "true"
        or prop.findtext("{*}PackageHashAlgorithm") != "SHA512"
    ):
        raise ValueError("Dependency not approved")
    with path.open("rb") as f:
        actual = base64.b64encode(hashlib.file_digest(f, "sha512").digest()).decode()
    if prop.findtext("{*}PackageHash") != actual:
        raise ValueError("Gallery dependency bytes differ")
    return {
        "version": ver,
        "gallery_sha512_matches": True,
        "sha256": sha(path),
        "size": path.stat().st_size,
    }


def main():
    ROOT.mkdir()
    before = app_state()
    facts = sys.getwindowsversion()
    if before["program_files"] or before["package_registered"] or before["private_instance"]:
        raise ValueError("Branespace was already present")
    if facts.product_type != 3 or not ctypes.windll.shell32.IsUserAnAdmin():
        raise ValueError("Expected disposable Windows Server administrator")
    mark(
        "host",
        {
            "windows_build": facts.build,
            "product_type": facts.product_type,
            "runner_image": os.environ.get("IMAGEOS"),
            "x64": os.environ.get("PROCESSOR_ARCHITECTURE") == "AMD64",
            "before": before,
        },
    )
    mark("runtime_before", vcredist_state())
    payload, rendered, pkg = public_inputs()
    try:
        ver, file = fresh_resolution(payload, pkg)
        mark("fresh_gallery", check_gallery(file, ver))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        mark(
            "fresh_dependency_observer",
            str(error)[:120]
            if isinstance(error, (RuntimeError, ValueError))
            else type(error).__name__,
        )
    command(
        "chocolatey_install",
        [
            "choco.exe",
            "install",
            "branespace",
            "--version=0.1.0.1",
            "--source",
            f"{FEED};{GALLERY}",
            "--yes",
            "--no-progress",
        ],
        timeout=420,
        codes=(0, 3010, 1641),
    )
    try:
        after_install = app_state()
        if (
            not after_install["program_files"]
            or not after_install["package_registered"]
            or after_install["private_instance"]
        ):
            raise ValueError("Fresh installation state unavailable")
        path = LIB / "branespace"
        if metadata((path / "branespace.nuspec").read_bytes())[2] != [
            {"id": "vcredist140", "version": "14.44.35228"}
        ]:
            raise ValueError("Chocolatey installed the wrong source")
        if not all(sha(path / n) == sha(rendered / n) for n in TOOLS):
            raise ValueError("Installed recipe differs")
        native_names = [
            "distribution.json",
            "release/shell-compatibility.json",
            "bin/Branespace.exe",
            "bin/BranespaceService.exe",
            "runtime/python.exe",
        ]
        with zipfile.ZipFile(payload / "application.zip") as a:
            if not all(hashlib.sha256(a.read(n)).hexdigest() == sha(APP / n) for n in native_names):
                raise ValueError("Installed native files differ")
        runtime = vcredist_state()
        if (
            not runtime["system_dll"]
            or not runtime["registered"]
            or version(runtime["registered"]) < FLOOR
            or version(runtime["dll_version"]) < FLOOR
        ):
            raise ValueError("Installed system prerequisite differs")
        previous = REPORT["checks"]["runtime_before"]
        provenance = (
            "retained_preloaded_package"
            if previous["registered"] == runtime["registered"]
            else "new_package_resolution"
        )
        registered_pkgs = list((LIB / "vcredist140").glob("*.nupkg"))
        if len(registered_pkgs) == 1:
            mark("installed_gallery", check_gallery(registered_pkgs[0], runtime["registered"]))
        mark(
            "installed",
            {
                "dependency_state": provenance,
                "state": after_install,
                "verified_native_files": len(native_names),
                "verified_recipe_files": len(TOOLS),
                "runtime": runtime,
            },
        )
    finally:
        command(
            "chocolatey_uninstall",
            ["choco.exe", "uninstall", "branespace", "--yes", "--no-progress"],
            timeout=300,
            codes=(0, 3010, 1641),
        )
    after = app_state()
    if after != before:
        raise ValueError("Uninstall failed to restore fresh application state")
    mark("uninstalled", {"state": after, "runtime": vcredist_state()})
    mark("complete", True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if ROOT.exists():
            safe = (
                str(error)
                if isinstance(error, (ValueError, RuntimeError))
                else type(error).__name__
            )
            mark("failure", safe[:150])
        raise SystemExit(1) from None
