"""Prepare unsigned R&D Debian/RPM packages from an explicitly selected application.

No candidate code is executed. This command never signs, downloads, installs,
registers services or opens an instance. Fixed branespace-rd coordinates reserve
the output for disposable tests. Preparation includes the native APT or DNF5
update hook. Public release labels and lifecycle qualification remain separate work.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from branespace.app.runtime.desktop.application import APP_SCHEMA
from branespace.app.runtime.desktop.files import directory
from branespace.app.runtime.web_shell.runtime_support import validate_observations, validate_profile
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_package_payload import copy_payload, inventory, inventory_digest
from tools.web_shell.linux.desktop_entry import entry_contents
from tools.web_shell.linux.native import file_facts, inspect_elf
from tools.web_shell.native.commands import run_step
from tools.web_shell.package_apt import build as apt_build
from tools.web_shell.package_linux import dnf_build

TARGET = Path("/opt/branespace-rd")
COMMAND = Path("/usr/bin/branespace-rd")
MENU = Path("/usr/share/applications/branespace-rd.desktop")


def initialize_consumers_script() -> str:
    """Fixed native initialization only; never run Python as the package owner."""
    return (
        "set -eu\n"
        f'result=$("{TARGET}/bin/branespace" --branespace-package-consumers initialize)\n'
        'if [ "$result" != 1 ]; then\n'
        "    printf '%s\\n' 'Branespace package registration could not be initialized.' >&2\n"
        "    exit 1\n"
        "fi\n"
    )


def deb_postinst() -> str:
    return (
        '#!/bin/sh\nset -eu\ncase "${1-}" in\n'
        '    configure) [ -z "${2-}" ] || exit 0 ;;\n'
        "    abort-upgrade|abort-remove|abort-deconfigure) exit 0 ;;\n"
        "    *) exit 1 ;;\n"
        "esac\n" + initialize_consumers_script()
    )


def rpm_postinstall() -> str:
    # RPM passes the number of installed package instances. During an upgrade
    # the DNF coordinator already owns the registry and replacement hold.
    return (
        'set -eu\ncase "${1-}" in\n'
        "    1) ;;\n"
        "    2) exit 0 ;;\n"
        "    *) exit 1 ;;\n"
        "esac\n" + initialize_consumers_script()
    )


def rpm_scripts() -> str:
    # --scripts exposes both the interpreter and every executable scriptlet.
    # Admit precisely this block; additional hooks/interpreters remain rejected.
    return "postinstall scriptlet (using /bin/sh):\n" + rpm_postinstall()


def coordinates(app: Path) -> dict:
    """Project the already selected v2 Linux requirements without widening them."""

    def read(name):
        raw = read_regular_input(app / name, label="package release input")
        return raw, json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)

    try:
        raw, record = read("release/shell-compatibility.json")
        lock_bytes, lock = read("release/compatibility-lock.json")
        _, manifest = read("desktop.json")
        profile = validate_profile(record["envelope"]["support_profile"])
        validate_observations(
            profile=profile, envelope=record["envelope"], host=lock["qualified_host"]
        )
        if (
            record["schema_id"] != "branespace.web_shell_compatibility.v2"
            or type(record["schema_version"]) is not int
            or record["schema_version"] != 2
            or profile["operating_system"]["name"] != "linux"
            or profile["operating_system"]["libc"]["family"] != "glibc"
            or record["core"]["compatibility_lock_sha256"]
            != "sha256:" + hashlib.sha256(lock_bytes).hexdigest()
            or manifest
            != {
                "schema": APP_SCHEMA,
                "compatibility_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
            }
        ):
            raise ReleaseValidationError("Package requires consistent v2 Linux/glibc inputs")
        for name in ("bin/branespace", "bin/branespace-desktop"):
            path = app / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_mode & 0o111:
                raise ReleaseValidationError("Package application launcher is missing")
        return {
            "architecture": profile["architecture"],
            "glibc_minimum": profile["operating_system"]["libc"]["minimum"],
            "systemd_minimum": profile["service"]["minimum"],
            "compatibility_sha256": hashlib.sha256(raw).hexdigest(),
        }
    except (KeyError, TypeError, ValueError) as error:
        raise ReleaseValidationError("Package release coordinates are inconsistent") from error


def rpm_spec(facts: dict, native_requires: tuple[str, ...] = ()) -> str:
    arch = {"arm64": "aarch64", "x86_64": "x86_64"}[facts["architecture"]]
    return f"""# Disposable package fixture, not a release license declaration.
%global debug_package %{{nil}}
%global __os_install_post %{{nil}}
%global _build_id_links none
%global _binary_payload w1.gzdio
%global _binary_filedigest_algorithm 8
Name: branespace-rd
Version: 0.0.0
Release: 0.rd1
Summary: Disposable Branespace package rehearsal
License: R&D fixture; see bundled license notices
BuildArch: {arch}
AutoReqProv: no
Requires: glibc >= {facts["glibc_minimum"]}, systemd >= {facts["systemd_minimum"]}
Requires: libgcc, libstdc++, zlib, libX11, libXft, fontconfig, freetype, libXrender, xdg-utils, dbus-daemon
Requires: /bin/sh
Requires: dnf5 >= 5.4.6.0, libdnf5 >= 5.4.6.0, rpm-libs >= 6.0.2
{"".join(f"Requires: {row}\n" for row in native_requires)}

%description
Private installation/update R&D only; not qualified or eligible for distribution.
First-party code retains AGPL-3.0-only; third-party notices remain unchanged.
No instances or services are registered. Existing instances use normal update controls.

%install
mkdir -p "%{{buildroot}}/opt" "%{{buildroot}}/usr/bin" "%{{buildroot}}/usr/share/applications"
cp -a --no-preserve=ownership "$RPM_SOURCE_DIR/payload" "%{{buildroot}}{TARGET}"
ln -s "{TARGET}/bin/branespace" "%{{buildroot}}{COMMAND}"
install -m 644 "$RPM_SOURCE_DIR/branespace-rd.desktop" "%{{buildroot}}{MENU}"
install -D -m 644 "$RPM_SOURCE_DIR/branespace-rd.so" "%{{buildroot}}{dnf_build.PLUGIN}"
install -D -m 644 "$RPM_SOURCE_DIR/branespace-rd.conf" "%{{buildroot}}{dnf_build.CONFIGURATION}"

%post -p /bin/sh
{rpm_postinstall()}
%files
%defattr(-,root,root,-)
{TARGET}
{COMMAND}
{MENU}
{dnf_build.PLUGIN}
{dnf_build.CONFIGURATION}
"""


def deb_control(facts: dict, native_requires: tuple[str, ...] = ()) -> str:
    arch = {"arm64": "arm64", "x86_64": "amd64"}[facts["architecture"]]
    dependencies = apt_build.validate_requirements(native_requires)
    return (
        "Package: branespace-rd\nVersion: 0.0.0~rd1\nSection: utils\nPriority: optional\n"
        f"Architecture: {arch}\nMaintainer: Branespace <noreply@branespace.ai>\n"
        f"Depends: libc6 (>= {facts['glibc_minimum']}), systemd (>= {facts['systemd_minimum']}), "
        "libgcc-s1, libstdc++6, zlib1g, libx11-6, libxft2, libfontconfig1, libfreetype6, "
        "libxrender1, xdg-utils, dbus, apt (>= 3.0.3)"
        + (", " + ", ".join(dependencies) if dependencies else "")
        + "\nDescription: Disposable Branespace installation/update rehearsal\n"
        " Private R&D only; not qualified or eligible for distribution.\n"
        " First-party AGPL-3.0-only and third-party notices remain unchanged.\n"
        " No instances or services are registered. Existing instances use normal update controls.\n"
    )


def _write(path: Path, contents: str, *, public: bool = False) -> None:
    with path.open("x", encoding="utf-8") as stream:
        stream.write(contents)
    path.chmod(0o644 if public else 0o600)


def _archive_command(
    command: list[str],
    *,
    workspace: Path,
    label: str,
    source: Path | None = None,
    destination: Path | None = None,
    cwd: Path | None = None,
) -> None:
    """Keep large local archives off captured stdout; retain bounded-step errors."""
    progress = workspace / "progress.json"
    progress.write_text(json.dumps({"phase": label, "state": "running"}) + "\n")
    try:
        with (workspace / (label + ".log")).open("xb") as log:
            incoming = source.open("rb") if source else None
            outgoing = destination.open("xb") if destination else None
            try:
                result = subprocess.run(
                    command,
                    stdin=incoming or subprocess.DEVNULL,
                    stdout=outgoing or log,
                    stderr=log,
                    cwd=cwd or workspace,
                    env={"HOME": str(workspace), "PATH": "/usr/bin:/bin", "LANG": "C"},
                    timeout=180,
                    umask=0o077,
                )
                if result.returncode:
                    raise ReleaseValidationError(f"{label} failed; see private preparation log")
            finally:
                if incoming:
                    incoming.close()
                if outgoing:
                    outgoing.close()
    except BaseException:
        progress.write_text(json.dumps({"phase": label, "state": "failed"}) + "\n")
        raise
    progress.write_text(json.dumps({"phase": label, "state": "passed"}) + "\n")


def _rpm(app: Path, workspace: Path, facts: dict, selected: dict) -> tuple[Path, Path]:
    for name in ("SOURCES", "SPECS", "BUILD", "BUILDROOT", "RPMS", "SRPMS"):
        (workspace / name).mkdir(mode=0o700)
    payload = workspace / "SOURCES/payload"
    copy_payload(app, payload, selected)
    _write(workspace / "SOURCES/branespace-rd.desktop", entry_contents(TARGET), public=True)
    native = workspace / "dnf-build"
    native.mkdir(mode=0o700)
    plugin = workspace / "SOURCES/branespace-rd.so"
    dnf_build.build_plugin(plugin, workspace=native)
    inspect_elf(
        plugin,
        workspace=native,
        label="dnf-plugin",
        expected_machine={"arm64": 183, "x86_64": 62}[facts["architecture"]],
    )
    if not 0 < plugin.stat().st_size <= dnf_build.MAX_PLUGIN_BYTES:
        raise ReleaseValidationError("DNF integration exceeds its native package bound")
    _write(
        workspace / "SOURCES/branespace-rd.conf",
        dnf_build.configuration("branespace-rd"),
        public=True,
    )
    spec = workspace / "SPECS/branespace-rd.spec"
    _write(spec, rpm_spec(facts, dnf_build.rpm_requirements(plugin, workspace=native)))
    run_step(
        ["/usr/bin/rpmbuild", "-bb", "--define", f"_topdir {workspace}", str(spec)],
        workspace=workspace,
        label="rpm-build",
        timeout=300,
    )
    packages = list((workspace / "RPMS").rglob("*.rpm"))
    if len(packages) != 1:
        raise ReleaseValidationError("RPM build did not produce exactly one package")
    package = packages[0]
    for query in ("scripts", "triggers"):
        observed = (
            run_step(
                ["/usr/bin/rpm", "-qp", "--" + query, str(package)],
                workspace=workspace,
                label="rpm-" + query,
            )
            .decode()
            .strip()
        )
        if observed != (rpm_scripts().strip() if query == "scripts" else ""):
            raise ReleaseValidationError("RPM contains unadmitted runtime scripts or triggers")
    provides = (
        run_step(
            ["/usr/bin/rpm", "-qp", "--provides", str(package)],
            workspace=workspace,
            label="rpm-provides",
        )
        .decode()
        .splitlines()
    )
    if any(not line.startswith("branespace-rd") for line in provides):
        raise ReleaseValidationError("RPM exports private runtime libraries")
    # Validate the complete header before extracting this locally built archive.
    paths = workspace / "rpm-paths.txt"
    _archive_command(
        ["/usr/bin/rpm", "-qpl", str(package)],
        workspace=workspace,
        label="rpm-paths",
        destination=paths,
    )
    names = set(read_regular_input(paths, label="RPM file list").decode().splitlines())
    expected = {str(TARGET / name) for name in selected} | {
        str(COMMAND),
        str(MENU),
        str(dnf_build.PLUGIN),
        str(dnf_build.CONFIGURATION),
    }
    if names != expected:
        raise ReleaseValidationError("RPM contains unexpected installation paths")
    archive = workspace / "payload.cpio"
    _archive_command(
        ["/usr/bin/rpm2cpio", str(package)],
        workspace=workspace,
        label="rpm-archive",
        destination=archive,
    )
    extracted = workspace / "extracted"
    extracted.mkdir(mode=0o700)
    _archive_command(
        ["/usr/bin/cpio", "-id", "--no-absolute-filenames", "--quiet"],
        workspace=workspace,
        label="rpm-extract",
        source=archive,
        cwd=extracted,
    )
    return package, extracted


def _debian_checksums(payload: Path) -> str:
    rows = []
    for path in sorted(payload.rglob("*")):
        relative = path.relative_to(payload).as_posix()
        if path.is_symlink() or not path.is_file() or relative.startswith("DEBIAN/"):
            continue
        with path.open("rb") as stream:
            # Debian's ordinary installed-file verification convention. Acquisition
            # and this preparation's exact inventory continue to use SHA-256.
            digest = hashlib.file_digest(
                stream, lambda: hashlib.md5(usedforsecurity=False)
            ).hexdigest()
        rows.append(f"{digest}  {relative}\n")
    return "".join(rows)


def _deb(app: Path, workspace: Path, facts: dict, selected: dict) -> tuple[Path, Path]:
    hook = workspace / "branespace-rd-apt"
    apt_build.build_hook(hook, workspace=workspace)
    inspect_elf(
        hook,
        workspace=workspace,
        label="apt-hook",
        expected_machine={"arm64": 183, "x86_64": 62}[facts["architecture"]],
    )
    if not 0 < hook.stat().st_size <= apt_build.MAX_HOOK_BYTES:
        raise ReleaseValidationError("APT integration exceeds its native package bound")
    dependencies = apt_build.debian_requirements(hook, workspace=workspace)
    payload = workspace / "payload"
    (payload / "opt").mkdir(parents=True, mode=0o700)
    copy_payload(app, payload / TARGET.relative_to("/"), selected)
    for path in (COMMAND, MENU, apt_build.HOOK, apt_build.CONFIGURATION):
        (payload / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
    (payload / COMMAND.relative_to("/")).symlink_to(TARGET / "bin/branespace")
    _write(payload / MENU.relative_to("/"), entry_contents(TARGET), public=True)
    (payload / apt_build.HOOK.relative_to("/")).write_bytes(hook.read_bytes())
    (payload / apt_build.HOOK.relative_to("/")).chmod(0o755)
    _write(
        payload / apt_build.CONFIGURATION.relative_to("/"),
        apt_build.configuration("branespace-rd"),
        public=True,
    )
    control = payload / "DEBIAN"
    control.mkdir(mode=0o755)
    _write(control / "control", deb_control(facts, dependencies), public=True)
    checksums = _debian_checksums(payload)
    _write(control / "md5sums", checksums, public=True)
    _write(control / "postinst", deb_postinst(), public=True)
    (control / "postinst").chmod(0o755)
    # Ancestor directories belong to the OS; no private-mode /opt or /usr in the archive.
    for name in (
        ".",
        "opt",
        "usr",
        "usr/bin",
        "usr/libexec",
        "usr/share",
        "usr/share/applications",
        "etc",
        "etc/apt",
        "etc/apt/apt.conf.d",
    ):
        (payload / name).chmod(0o755)
    package = workspace / "branespace-rd.deb"
    run_step(
        [
            "/usr/bin/dpkg-deb",
            "--build",
            "--root-owner-group",
            "-Zgzip",
            "-z1",
            str(payload),
            str(package),
        ],
        workspace=workspace,
        label="deb-build",
        timeout=300,
    )
    extracted = workspace / "extracted"
    run_step(
        ["/usr/bin/dpkg-deb", "--raw-extract", str(package), str(extracted)],
        workspace=workspace,
        label="deb-extract",
    )
    if set(p.name for p in (extracted / "DEBIAN").iterdir()) != {"control", "md5sums", "postinst"}:
        raise ReleaseValidationError("Debian archive contains unexpected maintainer files")
    if (extracted / "DEBIAN/control").read_text() != deb_control(facts, dependencies):
        raise ReleaseValidationError("Debian archive metadata changed")
    if (extracted / "DEBIAN/md5sums").read_text() != checksums:
        raise ReleaseValidationError("Debian archive checksums changed")
    if (extracted / "DEBIAN/postinst").read_text() != deb_postinst():
        raise ReleaseValidationError("Debian archive initialization changed")
    expected = {str(TARGET.relative_to("/") / name) for name in selected} | {
        "opt",
        "usr",
        "usr/bin",
        "usr/libexec",
        "usr/share",
        "usr/share/applications",
        "etc",
        "etc/apt",
        "etc/apt/apt.conf.d",
        "DEBIAN",
        "DEBIAN/control",
        "DEBIAN/md5sums",
        "DEBIAN/postinst",
        str(COMMAND.relative_to("/")),
        str(MENU.relative_to("/")),
        str(apt_build.HOOK.relative_to("/")),
        str(apt_build.CONFIGURATION.relative_to("/")),
    }
    if {p.relative_to(extracted).as_posix() for p in extracted.rglob("*")} != expected:
        raise ReleaseValidationError("Debian archive contains unexpected installation paths")
    return package, extracted


def prepare(*, app: Path, workspace: Path, expected_sha256: str, package_format: str) -> dict:
    if sys.platform != "linux" or os.getuid() == 0:
        raise ReleaseValidationError("Prepare Linux packages as an unprivileged Linux user")
    if package_format not in {"deb", "rpm"}:
        raise ReleaseValidationError("Choose deb or rpm")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ReleaseValidationError("Supply the inspected application digest")
    # RPM expands macros in native build paths. A closed path alphabet also keeps
    # rpm's own build scripts independent of shell metacharacter interpretation.
    if (
        not workspace.is_absolute()
        or workspace.exists()
        or workspace.is_symlink()
        or workspace.parent.resolve() != workspace.parent
        or re.fullmatch(r"/[A-Za-z0-9_./-]+", str(workspace)) is None
        or ".." in workspace.parts
        or workspace.is_relative_to(app)
    ):
        raise ReleaseValidationError(
            "Choose a new canonical, separate package workspace with simple path characters"
        )
    directory(workspace.parent)
    selected = inventory(app)
    if inventory_digest(selected) != expected_sha256:
        raise ReleaseValidationError("Application differs from the explicitly inspected digest")
    facts = coordinates(app)
    workspace.mkdir(mode=0o700)
    try:
        _write(
            workspace / "application-inventory.json", json.dumps(selected, sort_keys=True) + "\n"
        )
        build = _rpm if package_format == "rpm" else _deb
        package, extracted = build(app, workspace, facts, selected)
        if inventory(extracted / TARGET.relative_to("/")) != selected or inventory(app) != selected:
            raise ReleaseValidationError("Built package changed the selected application")
        if os.readlink(extracted / COMMAND.relative_to("/")) != str(TARGET / "bin/branespace"):
            raise ReleaseValidationError("Built package changed its command target")
        if (extracted / MENU.relative_to("/")).read_text() != entry_contents(TARGET):
            raise ReleaseValidationError("Built package changed its desktop entry")
        integration = {}
        if package_format == "rpm":
            built = file_facts(workspace / "SOURCES/branespace-rd.so", label="Built DNF hook")
            unpacked = file_facts(
                extracted / dnf_build.PLUGIN.relative_to("/"), label="Packaged DNF hook"
            )
            configuration = extracted / dnf_build.CONFIGURATION.relative_to("/")
            if built != unpacked or configuration.read_text() != dnf_build.configuration(
                "branespace-rd"
            ):
                raise ReleaseValidationError("Built package changed its DNF integration")
            integration["dnf_plugin_sha256"] = built.sha256
        else:
            built = file_facts(workspace / "branespace-rd-apt", label="Built APT hook")
            unpacked = file_facts(
                extracted / apt_build.HOOK.relative_to("/"), label="Packaged APT hook"
            )
            configuration = extracted / apt_build.CONFIGURATION.relative_to("/")
            if built != unpacked or configuration.read_text() != apt_build.configuration(
                "branespace-rd"
            ):
                raise ReleaseValidationError("Built package changed its APT integration")
            integration["apt_hook_sha256"] = built.sha256
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result = {
            "mode": "R&D",
            "release_qualified": False,
            "publication_eligible": False,
            "package_format": package_format,
            "package": str(package),
            "package_sha256": digest,
            "package_bytes": package.stat().st_size,
            "application_sha256": expected_sha256,
            "application_entries": len(selected),
            "archive_payload_verified": True,
            "package_consumer_initialization_only": False,
            "apt_update_hook": package_format == "deb",
            "dnf5_update_hook": package_format == "rpm",
            "release_admission_executed": False,
            **integration,
            **facts,
        }
        _write(workspace / "preparation.json", json.dumps(result, indent=2) + "\n")
        return result
    except BaseException as error:
        _write(workspace / "failure.json", json.dumps({"error_type": type(error).__name__}) + "\n")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("--application", required=True, type=Path)
    build = commands.add_parser("prepare")
    build.add_argument("--application", required=True, type=Path)
    build.add_argument("--workspace", required=True, type=Path)
    build.add_argument("--expected-application-sha256", required=True)
    build.add_argument("--format", choices=("deb", "rpm"), required=True)
    args = parser.parse_args()
    try:
        if args.action == "inspect":
            captured = inventory(args.application)
            result = {
                "application_sha256": inventory_digest(captured),
                "entries": len(captured),
                **coordinates(args.application),
            }
        else:
            result = prepare(
                app=args.application,
                workspace=args.workspace,
                expected_sha256=args.expected_application_sha256,
                package_format=args.format,
            )
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Linux package preparation failed: {error}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
