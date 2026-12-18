"""Inspect selected native package bytes without installing or executing payloads.

This closes archive-to-application identity for the Linux repository publisher.
It does not sign, publish, qualify a release, or replace installed-release admission.
The exact digest-verified native hook is spooled privately for ELF dependency
inspection. No archive path is used as an extraction destination.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tarfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from branespace.app.runtime.desktop.files import directory
from shell.package_managers.dnf4 import rpm as dnf4
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery.linux_coordinates import (
    RND_COORDINATES,
    PackageCoordinates,
    package_identity,
)
from tools.web_shell.delivery.linux_package_payload import MAX_BYTES, inventory, inventory_digest
from tools.web_shell.linux.native import inspect_elf
from tools.web_shell.native.commands import run_step
from tools.web_shell.package_apt import build as apt_build
from tools.web_shell.package_linux import dnf_build


def _reject(message: str) -> None:
    raise ReleaseValidationError(message)


def _read(stream: BinaryIO, size: int) -> bytes:
    value = stream.read(size)
    if len(value) != size:
        _reject("Native package payload is truncated")
    return value


def _name(value: str) -> str:
    value = value.removeprefix("./").removesuffix("/")
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or path.as_posix() != value
        or ".." in path.parts
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
        or len(value.encode("utf-8")) > 4096
    ):
        _reject("Native package contains an unsafe path")
    return value


def _tail(stream: BinaryIO) -> None:
    # Native tar/cpio block padding is permitted, not a second archive.
    value = stream.read(10241)
    if len(value) > 10240 or any(value):
        _reject("Native package contains trailing archive data")


def _entry(
    stream: BinaryIO,
    *,
    name: str,
    kind: str,
    mode: int,
    uid: int,
    gid: int,
    size: int,
    expected: dict,
    seen: set[str],
    link: str | None = None,
    capture: tuple[str, BinaryIO] | None = None,
    checksums: dict[str, str] | None = None,
) -> None:
    name = _name(name)
    if name in seen or name not in expected:
        _reject("Native package contains repeated or unexpected paths")
    seen.add(name)
    wanted = expected[name]
    if uid != 0 or gid != 0:
        _reject("Native package contains non-root file ownership")
    if "directory" in wanted:
        if kind != "directory" or mode != wanted["mode"] or size:
            _reject("Native package directory metadata differs")
        return
    if "link" in wanted:
        if kind != "link" or mode != 0o777:
            _reject("Native package link metadata differs")
        if link is None:
            if size != len(wanted["link"].encode()):
                _reject("Native package link size differs")
            link = _read(stream, size).decode("utf-8")
        elif size:
            _reject("Tar link unexpectedly contains payload bytes")
        if link != wanted["link"]:
            _reject("Native package link target differs")
        return
    size_matches = (
        size == wanted["size"] if "size" in wanted else 0 < size <= wanted["maximum_size"]
    )
    if kind != "file" or mode != wanted["mode"] or not size_matches:
        _reject("Native package file metadata differs")
    sha256 = hashlib.sha256()
    # Only Debian records MD5 sums of installed files. Both formats verify SHA-256.
    md5 = hashlib.md5(usedforsecurity=False) if checksums is not None else None
    copy_to = capture[1] if capture is not None and capture[0] == name else None
    remaining = size
    while remaining:
        data = _read(stream, min(remaining, 1024 * 1024))
        sha256.update(data)
        if md5 is not None:
            md5.update(data)
        if copy_to is not None:
            copy_to.write(data)
        remaining -= len(data)
    if sha256.hexdigest() != wanted["sha256"]:
        _reject("Native package file bytes differ")
    if md5 is not None:
        checksums[name] = md5.hexdigest()


def inspect_tar(
    stream: BinaryIO, expected: dict, *, capture: tuple[str, BinaryIO] | None = None
) -> dict[str, str]:
    """Read bounded GNU/USTAR records; never let a tar library extract paths."""
    seen: set[str] = set()
    checksums = {}
    long_name = long_link = None
    while True:
        header = _read(stream, 512)
        if not any(header):
            if any(_read(stream, 512)) or long_name is not None or long_link is not None:
                _reject("Tar end marker is inconsistent")
            _tail(stream)
            break
        try:
            member = tarfile.TarInfo.frombuf(header, "utf-8", "strict")
        except (tarfile.TarError, ValueError, UnicodeError) as error:
            raise ReleaseValidationError("Invalid native tar header") from error
        if member.size < 0:
            _reject("Native tar contains a negative size")
        if member.type in (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK):
            if not 1 < member.size <= 4097:
                _reject("Native tar extended path exceeds its bound")
            raw = _read(stream, member.size)
            if not raw.endswith(b"\0") or b"\0" in raw[:-1]:
                _reject("Native tar extended path is malformed")
            value = raw[:-1].decode("utf-8")
            if member.type == tarfile.GNUTYPE_LONGNAME and long_name is None:
                long_name = value
            elif member.type == tarfile.GNUTYPE_LONGLINK and long_link is None:
                long_link = value
            else:
                _reject("Repeated native tar extended path")
        else:
            kinds = {
                tarfile.REGTYPE: "file",
                tarfile.AREGTYPE: "file",
                tarfile.DIRTYPE: "directory",
                tarfile.SYMTYPE: "link",
            }
            if (
                member.type not in kinds
                or member.uname not in ("", "root")
                or member.gname not in ("", "root")
                or long_link is not None
                and member.type != tarfile.SYMTYPE
            ):
                _reject("Native tar contains unsupported file semantics")
            _entry(
                stream,
                name=long_name if long_name is not None else member.name,
                kind=kinds[member.type],
                mode=member.mode,
                uid=member.uid,
                gid=member.gid,
                size=member.size,
                expected=expected,
                seen=seen,
                link=(long_link if long_link is not None else member.linkname)
                if member.type == tarfile.SYMTYPE
                else None,
                capture=capture,
                checksums=checksums,
            )
            long_name = long_link = None
        if any(_read(stream, -member.size % 512)):
            _reject("Native tar contains nonzero padding")
    if seen != expected.keys():
        _reject("Native tar is missing selected application paths")
    return checksums


def inspect_cpio(
    stream: BinaryIO, expected: dict, *, capture: tuple[str, BinaryIO] | None = None
) -> None:
    """Read the RPM newc profile, rejecting links/special files outside the selection."""
    seen: set[str] = set()
    while True:
        header = _read(stream, 110)
        if header[:6] != b"070701" or not re.fullmatch(rb"[0-9a-fA-F]{104}", header[6:]):
            _reject("Unsupported or malformed native cpio header")
        fields = [int(header[i : i + 8], 16) for i in range(6, 110, 8)]
        _, mode, uid, gid, links, _, size, _, _, rmajor, rminor, namesize, checksum = fields
        if not 2 <= namesize <= 4097 or rmajor or rminor or checksum:
            _reject("Native cpio metadata is outside the regular-file profile")
        raw = _read(stream, namesize)
        if not raw.endswith(b"\0") or b"\0" in raw[:-1]:
            _reject("Native cpio path is malformed")
        name = raw[:-1].decode("utf-8")
        if any(_read(stream, -(110 + namesize) % 4)):
            _reject("Native cpio contains nonzero path padding")
        if name == "TRAILER!!!":
            if size:
                _reject("Native cpio trailer contains payload")
            _tail(stream)
            break
        kind = {stat.S_IFREG: "file", stat.S_IFDIR: "directory", stat.S_IFLNK: "link"}.get(
            stat.S_IFMT(mode)
        )
        if kind is None or kind != "directory" and links != 1:
            _reject("Native cpio contains a special or hard-linked file")
        _entry(
            stream,
            name=name,
            kind=kind,
            mode=stat.S_IMODE(mode),
            uid=uid,
            gid=gid,
            size=size,
            expected=expected,
            seen=seen,
            capture=capture,
        )
        if any(_read(stream, -size % 4)):
            _reject("Native cpio contains nonzero payload padding")
    if seen != expected.keys():
        _reject("Native cpio is missing selected application paths")


def _bytes_record(contents: bytes, mode: int = 0o644) -> dict:
    return {"sha256": hashlib.sha256(contents).hexdigest(), "size": len(contents), "mode": mode}


def payload_selection(
    selected: dict,
    *,
    debian: bool,
    identity: PackageCoordinates = RND_COORDINATES,
    expected_dnf_plugin_sha256: str | None = None,
    expected_apt_hook_sha256: str | None = None,
    dnf4_application: bool = False,
) -> dict:
    digest = expected_apt_hook_sha256 if debian else expected_dnf_plugin_sha256
    foreign = expected_dnf_plugin_sha256 if debian else expected_apt_hook_sha256
    if (
        foreign is not None
        or (dnf4_application and (debian or digest is not None or identity.name != "branespace"))
        or (not dnf4_application and not _digest(digest))
    ):
        _reject("Select the exact built native hook digest for this package format only")
    result = {
        (identity.target.relative_to("/") / name).as_posix(): record
        for name, record in selected.items()
    }
    result[str(identity.command.relative_to("/"))] = {
        "link": str(identity.target / "bin/branespace")
    }
    result[str(identity.menu.relative_to("/"))] = _bytes_record(
        package.entry_contents(identity.target).encode()
    )
    if debian:
        result.update(
            {
                name: {"directory": True, "mode": 0o755}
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
                )
            }
        )
        result[str(identity.apt_hook.relative_to("/"))] = {
            "sha256": expected_apt_hook_sha256,
            "maximum_size": apt_build.MAX_HOOK_BYTES,
            "mode": 0o755,
        }
        result[str(identity.apt_configuration.relative_to("/"))] = _bytes_record(
            apt_build.configuration(identity.name).encode()
        )
    elif not dnf4_application:
        result[str(identity.dnf_plugin.relative_to("/"))] = {
            "sha256": expected_dnf_plugin_sha256,
            "maximum_size": dnf_build.MAX_PLUGIN_BYTES,
            "mode": 0o644,
        }
        result[str(identity.dnf_configuration.relative_to("/"))] = _bytes_record(
            dnf_build.configuration(identity.name).encode()
        )
    return result


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _capture(source: Path, target: Path, expected_sha256: str) -> None:
    if source.resolve(strict=True) != source:
        _reject("Native package input must be canonical")
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as incoming:
        before = os.fstat(incoming.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid not in (0, os.getuid())
            or before.st_mode & 0o7022
            or not 0 < before.st_size <= MAX_BYTES
        ):
            _reject("Native package input is not a bounded owned regular file")
        sha256 = hashlib.sha256()
        remaining = before.st_size
        with target.open("xb") as outgoing:
            while remaining:
                chunk = _read(incoming, min(remaining, 1024 * 1024))
                sha256.update(chunk)
                outgoing.write(chunk)
                remaining -= len(chunk)
        after = os.fstat(incoming.fileno())
        if (
            incoming.read(1)
            or sha256.hexdigest() != expected_sha256
            or any(
                getattr(before, field) != getattr(other, field)
                for other in (after, source.lstat())
                for field in (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_nlink",
                    "st_size",
                    "st_mtime_ns",
                    "st_ctime_ns",
                )
            )
        ):
            _reject("Native package differs from its selected bytes")
    target.chmod(0o600)


def _spool(command: list[str], workspace: Path, label: str, maximum: int) -> Path:
    output = workspace / (label + ".payload")
    # Native decoding writes a bounded private file. Existing process custody
    # handles the deadline, descendants and bounded stderr; no payload enters RAM.
    run_step(
        [
            "/usr/bin/prlimit",
            f"--fsize={maximum}",
            "--",
            "/bin/sh",
            "-c",
            'target=$1; shift; set -C; exec "$@" > "$target"',
            "package-inspection",
            str(output),
            *command,
        ],
        workspace=workspace,
        label=label,
        timeout=180,
    )
    return output


def _payload(command: list[str], workspace: Path, label: str, expected: dict) -> Path:
    maximum = (
        sum(row.get("size", row.get("maximum_size", 4096)) for row in expected.values())
        + len(expected) * 8192
        + 10240
    )
    return _spool(command, workspace, label, maximum)


def _rpm_files(stream: BinaryIO, expected: dict) -> None:
    seen = set()
    while row := stream.readline(8449):
        if len(row) > 8448 or not row.endswith(b"\n"):
            _reject("Native RPM file metadata exceeds its row bound")
        fields = row[:-1].decode("utf-8").split("\t")
        if len(fields) != 7:
            _reject("Native RPM file metadata is malformed")
        path, mode, user, group, link, flags, caps = fields
        name = path.removeprefix("/")
        if (
            not path.startswith("/")
            or name not in expected
            or name in seen
            or (user, group, flags) != ("root", "root", "0")
            or caps not in ("", "(none)")
            or re.fullmatch(r"[0-7]+", mode) is None
        ):
            _reject("Native RPM file authority differs")
        seen.add(name)
        item = expected[name]
        kind = (
            stat.S_IFDIR
            if "directory" in item
            else stat.S_IFLNK
            if "link" in item
            else stat.S_IFREG
        )
        if int(mode, 8) != kind | item.get("mode", 0o777) or link != item.get("link", ""):
            _reject("Native RPM file metadata differs")
    if seen != expected.keys():
        _reject("Native RPM header omits selected paths")


def _rpm_header(
    artifact: Path,
    workspace: Path,
    facts: dict,
    expected: dict,
    native_requires: tuple[str, ...],
    *,
    helper: bool = False,
) -> None:
    identity = package_identity(facts)
    name = dnf4.build.PACKAGE if helper else identity.name

    def query(option: str, label: str) -> str:
        return (
            run_step(
                ["/usr/bin/rpm", "-qp", option, str(artifact)], workspace=workspace, label=label
            )
            .decode()
            .strip()
        )

    arch = {"arm64": "aarch64", "x86_64": "x86_64"}[facts["architecture"]]
    observed_identity = run_step(
        [
            "/usr/bin/rpm",
            "-qp",
            "--qf",
            "%{NAME}\n%{EPOCHNUM}\n%{VERSION}\n%{RELEASE}\n%{ARCH}",
            str(artifact),
        ],
        workspace=workspace,
        label="rpm-identity",
    ).decode()
    if observed_identity != f"{name}\n0\n{identity.native_version}\n{identity.rpm_release}\n{arch}":
        _reject("Native RPM package coordinates differ")
    if query("--scripts", "rpm-scripts") != (
        "" if helper else package.rpm_scripts(identity).strip()
    ):
        _reject("Native RPM contains unadmitted installation behavior")
    for field in (
        "triggers",
        "filetriggers",
        "conflicts",
        "obsoletes",
        "recommends",
        "suggests",
        "supplements",
        "enhances",
    ):
        if query("--" + field, "rpm-" + field):
            _reject("Native RPM contains unadmitted installation behavior")
    if run_step(
        ["/usr/bin/rpm", "-qp", "--qf", "[%{PREFIXES}]", str(artifact)],
        workspace=workspace,
        label="rpm-prefixes",
    ):
        _reject("Native RPM installation paths are relocatable")
    isa = {"aarch64": "aarch-64", "x86_64": "x86-64"}[arch]
    if set(query("--provides", "rpm-provides").splitlines()) != {
        f"{name} = {identity.native_version}-{identity.rpm_release}",
        f"{name}({isa}) = {identity.native_version}-{identity.rpm_release}",
    }:
        _reject("Native RPM exports unadmitted package identities")
    rows = _spool(
        [
            "/usr/bin/rpm",
            "-qp",
            "--qf",
            "[%{FILENAMES}\t%{FILEMODES:octal}\t%{FILEUSERNAME}\t%{FILEGROUPNAME}\t%{FILELINKTOS}\t%{FILEFLAGS}\t%{FILECAPS}\n]",
            str(artifact),
        ],
        workspace,
        "rpm-file-metadata",
        len(expected) * 8448,
    )
    with rows.open("rb") as stream:
        _rpm_files(stream, expected)
    wanted = (
        set(dnf4.helper_requirements(native_requires))
        if helper
        else {
            entry
            for line in package.rpm_spec(facts, native_requires)
            .split("%description", 1)[0]
            .splitlines()
            if line.startswith("Requires: ")
            for entry in line.removeprefix("Requires: ").split(", ")
        }
    )
    required = set(query("--requires", "rpm-requires").splitlines())
    if {row for row in required if not row.startswith("rpmlib(")} != wanted:
        _reject("Native RPM dependencies differ")


def inspect_dnf4_helper(
    artifact: Path, workspace: Path, facts: dict, *, package_sha256: str, library_sha256: str
) -> dict:
    """Check the separately selected companion against the app's exact version, release and ISA."""
    if not dnf4.selected(facts) or not _digest(package_sha256) or not _digest(library_sha256):
        _reject("Select both exact enterprise helper digests")
    workspace.mkdir(mode=0o700)
    captured = workspace / "helper.rpm"
    _capture(artifact, captured, package_sha256)
    derived = workspace / "derived"
    derived.mkdir(mode=0o700)
    dnf4.write_module_files(derived, workspace=workspace)
    expected = {
        str(path.relative_to("/")): _bytes_record((derived / path.name).read_bytes())
        for path in (dnf4.build.PLUGIN, *dnf4.CACHES)
    }
    library = str(dnf4.build.LIBRARY.relative_to("/"))
    expected[library] = {
        "sha256": library_sha256,
        "maximum_size": dnf_build.MAX_PLUGIN_BYTES,
        "mode": 0o644,
    }
    data = _payload(["/usr/bin/rpm2cpio", str(captured)], workspace, "rpm-data", expected)
    native = workspace / dnf4.build.LIBRARY.name
    with data.open("rb") as stream, native.open("xb") as output:
        native.chmod(0o600)
        inspect_cpio(stream, expected, capture=(library, output))
    inspect_elf(
        native,
        workspace=workspace,
        label="dnf4-library",
        expected_machine={"arm64": 183, "x86_64": 62}[facts["architecture"]],
    )
    requirements = dnf_build.rpm_requirements(native, workspace=workspace)
    _rpm_header(captured, workspace, facts, expected, requirements, helper=True)
    return {
        "dnf4_helper_package_sha256": package_sha256,
        "dnf4_library_sha256": library_sha256,
        "dnf4_helper_member_sha256": {"/" + name: row["sha256"] for name, row in expected.items()},
        "dnf4_helper_dependency": dnf4.dependency(facts),
    }


def _debian_checksums(checksums: dict[str, str]) -> bytes:
    # Match the package builder's path-component ordering, not string ordering
    # (for example, a/b precedes a.py with pathlib).
    return "".join(
        f"{checksums[name]}  {name}\n" for name in sorted(checksums, key=PurePosixPath)
    ).encode()


def inspect_package(
    *,
    app: Path,
    artifact: Path,
    workspace: Path,
    package_format: str,
    expected_application_sha256: str,
    expected_package_sha256: str,
    expected_dnf_plugin_sha256: str | None = None,
    expected_apt_hook_sha256: str | None = None,
    dnf4_helper_artifact: Path | None = None,
    expected_dnf4_helper_sha256: str | None = None,
    expected_dnf4_library_sha256: str | None = None,
    package_name: str = "branespace-rd",
    package_revision: int | None = None,
) -> dict:
    if sys.platform != "linux" or os.getuid() == 0:
        _reject("Inspect native packages as an unprivileged Linux user")
    if package_format not in ("deb", "rpm") or any(
        not re.fullmatch(r"[0-9a-f]{64}", value)
        for value in (expected_application_sha256, expected_package_sha256)
    ):
        _reject("Select the package format and exact application/package digests")
    if (
        not workspace.is_absolute()
        or workspace.exists()
        or workspace.is_symlink()
        or workspace.parent.resolve() != workspace.parent
        or workspace.is_relative_to(app)
    ):
        _reject("Choose a new canonical inspection workspace outside the application")
    directory(workspace.parent)
    selected = inventory(app)
    if inventory_digest(selected) != expected_application_sha256:
        _reject("Application differs from the selected inventory")
    facts = package.coordinates(app, package_name=package_name, package_revision=package_revision)
    identity = package.native_coordinates(app, package_format, facts)
    enterprise = dnf4.selected(facts)
    if enterprise:
        if (
            dnf4_helper_artifact is None
            or not _digest(expected_dnf4_helper_sha256)
            or not _digest(expected_dnf4_library_sha256)
        ):
            _reject("The enterprise RPM requires the exact companion artifact and digests")
    elif any(
        value is not None
        for value in (
            dnf4_helper_artifact,
            expected_dnf4_helper_sha256,
            expected_dnf4_library_sha256,
        )
    ):
        _reject("The DNF4 helper belongs only to an enterprise RPM")
    workspace.mkdir(mode=0o700)
    captured = workspace / ("application." + package_format)
    try:
        _capture(artifact, captured, expected_package_sha256)
        expected = payload_selection(
            selected,
            debian=package_format == "deb",
            identity=identity,
            expected_dnf_plugin_sha256=expected_dnf_plugin_sha256,
            expected_apt_hook_sha256=expected_apt_hook_sha256,
            dnf4_application=enterprise,
        )
        integration = {}
        if package_format == "deb":
            data = _payload(
                ["/usr/bin/dpkg-deb", "--fsys-tarfile", str(captured)],
                workspace,
                "deb-data",
                expected,
            )
            hook = workspace / "apt-hook"
            with data.open("rb") as stream, hook.open("xb") as native:
                hook.chmod(0o600)
                checksums = inspect_tar(
                    stream, expected, capture=(str(identity.apt_hook.relative_to("/")), native)
                )
            inspect_elf(
                hook,
                workspace=workspace,
                label="apt-hook",
                expected_machine={"arm64": 183, "x86_64": 62}[facts["architecture"]],
            )
            requirements = apt_build.debian_requirements(hook, workspace=workspace)
            metadata = {
                ".": {"directory": True, "mode": 0o755},
                "control": _bytes_record(package.deb_control(facts, requirements).encode()),
                "md5sums": _bytes_record(_debian_checksums(checksums)),
                "postinst": {
                    **_bytes_record(package.deb_postinst(identity).encode()),
                    "mode": 0o755,
                },
            }
            control = _payload(
                ["/usr/bin/dpkg-deb", "--ctrl-tarfile", str(captured)],
                workspace,
                "deb-control",
                metadata,
            )
            with control.open("rb") as stream:
                inspect_tar(stream, metadata)
            integration = {
                "apt_hook_sha256": expected_apt_hook_sha256,
                "apt_native_requirements": list(requirements),
            }
        elif enterprise:
            data = _payload(["/usr/bin/rpm2cpio", str(captured)], workspace, "rpm-data", expected)
            with data.open("rb") as stream:
                inspect_cpio(stream, expected)
            _rpm_header(captured, workspace, facts, expected, ())
            integration = inspect_dnf4_helper(
                dnf4_helper_artifact,
                workspace / "dnf4-helper",
                facts,
                package_sha256=expected_dnf4_helper_sha256,
                library_sha256=expected_dnf4_library_sha256,
            )
        else:
            data = _payload(["/usr/bin/rpm2cpio", str(captured)], workspace, "rpm-data", expected)
            plugin = workspace / "dnf-plugin"
            with data.open("rb") as stream, plugin.open("xb") as native:
                plugin.chmod(0o600)
                inspect_cpio(
                    stream, expected, capture=(str(identity.dnf_plugin.relative_to("/")), native)
                )
            requirements = dnf_build.rpm_requirements(plugin, workspace=workspace)
            _rpm_header(captured, workspace, facts, expected, requirements)
            integration = {"dnf_plugin_sha256": expected_dnf_plugin_sha256}
        if inventory(app) != selected:
            _reject("Selected application changed during package inspection")
        result = {
            "package_format": package_format,
            "package_sha256": expected_package_sha256,
            "application_sha256": expected_application_sha256,
            "archive_payload_verified": True,
            "release_admission_executed": False,
            "publication_eligible": False,
            **integration,
            **facts,
        }
        (workspace / "inspection.json").write_text(json.dumps(result, indent=2) + "\n")
        return result
    except BaseException as error:
        (workspace / "failure.json").write_text(
            json.dumps(
                {
                    "error_type": type(error).__name__,
                    "detail": str(error) if isinstance(error, ReleaseValidationError) else None,
                }
            )
            + "\n"
        )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "artifact", "workspace"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--package-format", choices=("deb", "rpm"), required=True)
    parser.add_argument("--expected-application-sha256", required=True)
    parser.add_argument("--expected-package-sha256", required=True)
    parser.add_argument(
        "--expected-dnf-plugin-sha256", help="Exact built DNF5 hook for a Fedora RPM"
    )
    parser.add_argument("--dnf4-helper-artifact", type=Path)
    parser.add_argument("--expected-dnf4-helper-sha256")
    parser.add_argument("--expected-dnf4-library-sha256")
    parser.add_argument(
        "--expected-apt-hook-sha256", help="Required for DEB: exact built native APT hook"
    )
    parser.add_argument(
        "--package-name", choices=("branespace-rd", "branespace"), default="branespace-rd"
    )
    parser.add_argument("--package-revision", type=int)
    print(json.dumps(inspect_package(**vars(parser.parse_args())), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
