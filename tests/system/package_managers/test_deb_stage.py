"""Inert native DEB staging in an explicitly disposable Linux fixture."""

import gzip
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and Path("/usr/include/apt-pkg/tagfile.h").exists()
    and Path("/usr/include/archive.h").exists(),
    "explicit disposable native APT build fixture only",
)
class DebStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = Path(tempfile.mkdtemp(prefix="brane-deb-build-"))
        cls.addClassCleanup(shutil.rmtree, cls.build)
        cls.binary = cls.build / "deb-stage"
        sources = Path(__file__).resolve().parents[3] / "tools/web_shell"
        for command in (
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(sources / "linux/fingerprint.c"),
                "-o",
                str(cls.build / "fingerprint.o"),
            ],
            [
                "/usr/bin/g++",
                "-std=c++20",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(Path(__file__).with_name("deb_stage_fixture.cpp")),
                str(sources / "package_apt/deb_stage.cpp"),
                str(cls.build / "fingerprint.o"),
                "-lapt-pkg",
                "-larchive",
                "-o",
                str(cls.binary),
            ],
        ):
            result = subprocess.run(command, capture_output=True, timeout=30)
            if result.returncode:
                raise AssertionError(result.stderr.decode())
        cls.build.chmod(0o755)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="brane-deb-stage-")))
        self.root.chmod(0o755)
        self.payload = self.root / "payload"
        self.app = self.payload / "opt/branespace-rd"
        (self.app / "bin").mkdir(parents=True)
        for name in ("branespace", "branespace-desktop"):
            launcher = self.app / "bin" / name
            launcher.write_text(f"#!/bin/sh\ntouch '{self.root}/executed'\n")
            launcher.chmod(0o755)
        (self.app / "empty").touch()
        (self.app / "version").write_text("1")
        (self.app / "alias").symlink_to("version")
        (self.payload / "usr/bin").mkdir(parents=True)
        (self.payload / "usr/bin/branespace-rd").symlink_to("/opt/branespace-rd/bin/branespace")
        control = self.payload / "DEBIAN"
        control.mkdir()
        self.control = control / "control"
        self.control.write_text(
            "Package: branespace-rd\nVersion: 1\nArchitecture: arm64\n"
            "X-Branespace-APT-Distribution: debian/13\n"
            "Maintainer: Fixture <noreply@example.invalid>\nDescription: Inert staging test\n"
        )
        (control / "postinst").write_text(f"#!/bin/sh\ntouch '{self.root}/script-ran'\n")
        (control / "postinst").chmod(0o755)

    def package(self, compression="gzip"):
        package = self.root / (str(uuid4()) + ".deb")
        result = subprocess.run(
            [
                "dpkg-deb",
                "--build",
                "--root-owner-group",
                "-Z" + compression,
                str(self.payload),
                str(package),
            ],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return package

    def stage(
        self, package, *, success=True, digest=None, version="1", distribution="debian/13", uid=None
    ):
        workspace = self.root / ("staged-" + str(uuid4()))

        def as_user():
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)

        result = subprocess.run(
            [
                str(self.binary),
                str(package),
                str(workspace),
                digest or hashlib.sha256(package.read_bytes()).hexdigest(),
                "branespace-rd",
                version,
                "arm64",
                distribution,
            ],
            capture_output=True,
            timeout=15,
            preexec_fn=as_user if uid is not None else None,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr.decode())
        if success:
            from branespace.app.runtime.desktop import bundles

            lines = result.stdout.decode().splitlines()
            self.assertEqual(
                lines[:2], [str(workspace / "application"), bundles.fingerprint(self.app)]
            )
            self.assertEqual((workspace / "package.deb").stat().st_mode & 0o7777, 0o400)
            self.assertEqual(workspace.stat().st_mode & 0o7777, 0o755)
        else:
            self.assertEqual(result.returncode, 75)
            if workspace.exists():
                self.assertEqual(workspace.stat().st_mode & 0o7777, 0o700)
        self.assertFalse((self.root / "executed").exists())
        self.assertFalse((self.root / "script-ran").exists())
        return workspace, result

    @staticmethod
    def members(package):
        raw = package.read_bytes()
        assert raw.startswith(b"!<arch>\n")
        result, offset = [], 8
        while offset < len(raw):
            header = raw[offset : offset + 60]
            size = int(header[48:58])
            result.append(
                (
                    header[:16].decode().strip().removesuffix("/"),
                    raw[offset + 60 : offset + 60 + size],
                )
            )
            offset += 60 + size + size % 2
        return result

    def rewrite(self, package, transform):
        output = self.root / (str(uuid4()) + ".deb")
        raw = bytearray(b"!<arch>\n")
        for name, content in transform(self.members(package)):
            raw += f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(content):<10}`\n".encode()
            raw += content
            if len(content) % 2:
                raw += b"\n"
        output.write_bytes(raw)
        return output

    def tar_mutation(self, package, mutate, *, format=tarfile.GNU_FORMAT):
        def change(members):
            for name, content in members:
                if name != "data.tar.gz":
                    yield name, content
                    continue
                buffer = io.BytesIO()
                with (
                    tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as source,
                    tarfile.open(fileobj=buffer, mode="w", format=format) as target,
                ):
                    entries = [
                        (entry, source.extractfile(entry).read() if entry.isfile() else None)
                        for entry in source
                    ]
                    for entry, data in mutate(entries):
                        target.addfile(entry, io.BytesIO(data) if data is not None else None)
                yield name, gzip.compress(buffer.getvalue())

        return self.rewrite(package, change)

    def test_native_gzip_xz_and_zstd_preserve_bytes_without_execution(self):
        for compression in ("gzip", "xz", "zstd"):
            with self.subTest(compression=compression):
                workspace, result = self.stage(self.package(compression))
                self.assertEqual(result.stdout.decode().splitlines()[-1], "0")
                self.assertEqual((workspace / "application/alias").readlink(), Path("version"))
                self.assertEqual(
                    (workspace / "control-metadata/postinst").stat().st_mode & 0o7777, 0o600
                )

    def test_large_regular_file_is_streamed(self):
        with (self.app / "runtime-bytes").open("wb") as stream:
            for _ in range(64):
                stream.write(bytes(range(256)) * 256)
        self.stage(self.package())

    def test_long_gnu_names_and_supported_ustar_prefixes_preserve_paths(self):
        filename = "long-name-" + "a" * 160
        (self.app / filename).write_text("long native name")
        (self.app / "long-link").symlink_to(filename)
        self.stage(self.package())
        (self.app / filename).unlink()
        (self.app / "long-link").unlink()
        directory = self.app / ("d" * 80)
        directory.mkdir()
        (directory / "data").write_text("ustar prefix")
        self.stage(
            self.tar_mutation(self.package(), lambda entries: entries, format=tarfile.USTAR_FORMAT)
        )

    def test_native_hook_requires_the_complete_fixed_configuration(self):
        hook = self.payload / "usr/libexec/branespace-rd-apt"
        configuration = self.payload / "etc/apt/apt.conf.d/60branespace-rd"
        hook.parent.mkdir(parents=True)
        hook.write_text("native fixture bytes")
        hook.chmod(0o755)
        self.stage(self.package(), success=False)
        configuration.parent.mkdir(parents=True)
        configuration.write_text(
            'DPkg::Pre-Install-Pkgs { "/usr/libexec/branespace-rd-apt pre"; };\n'
            'DPkg::Tools::Options::/usr/libexec/branespace-rd-apt::Version "3";\n'
            'DPkg::Tools::Options::/usr/libexec/branespace-rd-apt::InfoFD "0";\n'
            'APT::Install::Post-Invoke-Success { "/usr/libexec/branespace-rd-apt post"; };\n'
        )
        workspace, result = self.stage(self.package())
        self.assertEqual(result.stdout.decode().splitlines()[-1], "1")
        self.assertEqual((workspace / "apt-hook").read_bytes(), hook.read_bytes())
        self.assertEqual((workspace / "apt-hook").stat().st_mode & 0o7777, 0o600)
        configuration.write_text(configuration.read_text() + "// changed integration\n")
        self.stage(self.package(), success=False)
        hook.unlink()
        self.stage(self.package(), success=False)

    def test_input_link_or_unsafe_parent_cannot_supply_a_candidate(self):
        package = self.package()
        linked = self.root / "linked.deb"
        linked.symlink_to(package.name)
        self.stage(linked, success=False)
        linked.unlink()
        os.link(package, linked)
        self.stage(linked, success=False)
        linked.unlink()
        self.root.chmod(0o777)
        self.stage(package, success=False)

    def test_unsupported_control_files_cannot_be_silently_ignored(self):
        (self.control.parent / "triggers").write_text("interest /opt/branespace-rd\n")
        self.stage(self.package(), success=False)

    def test_hash_and_identity_mismatch_refuse_publication(self):
        package = self.package()
        self.stage(package, distribution="ubuntu/24.04", success=False)
        self.stage(package, distribution="", success=False)
        self.control.write_text(
            self.control.read_text().replace("X-Branespace-APT-Distribution: debian/13\n", "")
        )
        self.stage(self.package(), success=False)
        self.stage(package)
        self.stage(package, success=False, digest="a" * 64)
        self.stage(package, success=False, version="2")

    def test_control_coordinates_cannot_be_duplicated(self):
        package = self.package()

        def change(members):
            for name, content in members:
                if name != "control.tar.gz":
                    yield name, content
                    continue
                buffer = io.BytesIO()
                with (
                    tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as source,
                    tarfile.open(fileobj=buffer, mode="w") as target,
                ):
                    for entry in source:
                        data = source.extractfile(entry).read() if entry.isfile() else None
                        if entry.name.removeprefix("./") == "control":
                            data += b"Package: branespace-rd\n"
                            entry.size = len(data)
                        target.addfile(entry, io.BytesIO(data) if data is not None else None)
                yield name, gzip.compress(buffer.getvalue())

        self.stage(self.rewrite(package, change), success=False)

    def test_extra_and_duplicate_ar_members_are_refused(self):
        package = self.package()
        self.stage(self.rewrite(package, lambda members: [*members, members[-1]]), success=False)
        self.stage(
            self.rewrite(package, lambda members: [*members, ("extra", b"x")]), success=False
        )
        self.stage(self.rewrite(package, lambda members: list(reversed(members))), success=False)

    def test_corrupt_and_truncated_archives_remain_private(self):
        package = self.package()
        raw = package.read_bytes()
        for size in (4, len(raw) - 200):
            bad = self.root / (str(uuid4()) + ".deb")
            bad.write_bytes(raw[:size])
            self.stage(bad, success=False)

    def test_escaping_links_hardlinks_and_privileged_modes_are_refused(self):
        package = self.package()

        def mutate(entries, defect):
            for entry, data in entries:
                if entry.name.removeprefix("./") == "opt/branespace-rd/alias":
                    if defect == "hardlink":
                        entry.type = tarfile.LNKTYPE
                        entry.linkname = "opt/branespace-rd/version"
                    elif defect == "escape":
                        entry.linkname = "../../outside"
                if defect == "mode" and entry.name.endswith("/version"):
                    entry.mode = 0o4755
                yield entry, data

        for defect in ("escape", "hardlink", "mode"):
            with self.subTest(defect=defect):
                self.stage(
                    self.tar_mutation(
                        package, lambda entries, defect=defect: mutate(entries, defect)
                    ),
                    success=False,
                )

    def test_unrelated_indirect_and_repeated_paths_are_refused(self):
        package = self.package()
        for path in (
            "./etc/unrelated",
            "./opt/branespace-rd/../outside",
            "./opt/branespace-rd/version",
        ):

            def mutate(entries, path=path):
                yield from entries
                entry = tarfile.TarInfo(path)
                entry.mode, entry.size = 0o644, 1
                yield entry, b"x"

            self.stage(self.tar_mutation(package, mutate), success=False)

    def test_extended_metadata_cannot_redirect_an_allowed_file(self):
        def mutate(entries):
            for entry, data in entries:
                if entry.name.endswith("/version"):
                    entry.pax_headers = {"path": "../../outside"}
                yield entry, data

        self.stage(
            self.tar_mutation(self.package(), mutate, format=tarfile.PAX_FORMAT), success=False
        )

    def test_ustar_prefix_cannot_redirect_an_allowed_file(self):
        def mutate(entries):
            for entry, data in entries:
                if entry.name.endswith("/version"):
                    entry.name = "x" * 90 + "/opt/branespace-rd/version"
                yield entry, data

        package = self.tar_mutation(self.package(), mutate, format=tarfile.USTAR_FORMAT)
        result = subprocess.run(
            ["dpkg-deb", "--contents", str(package)], capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertIn(b"x" * 90 + b"/opt/branespace-rd/version", result.stdout)
        self.stage(package, success=False)

    def test_ordinary_account_cannot_stage_package(self):
        self.stage(self.package(), success=False, uid=65534)
