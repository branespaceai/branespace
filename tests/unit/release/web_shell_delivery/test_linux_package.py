import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.runtime_support import FEATURES
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery import linux_package_inspection as inspection
from tools.web_shell.delivery import linux_repository as repository
from tools.web_shell.delivery.linux_installer import render_installer
from tools.web_shell.delivery.linux_package_inspection import inspect_cpio, inspect_tar
from tools.web_shell.delivery.linux_package_payload import copy_payload, inventory, inventory_digest


class LinuxInstallerPreparationTests(unittest.TestCase):
    def render(self, **overrides):
        return render_installer(
            **{
                "channel": "staging",
                "base_url": "https://releases.example.test/linux",
                "fingerprint": "A" * 40,
                "architecture": "arm64",
                "release_version": "0.1.0rc1",
                "deb_version": "0.1.0~rc1-1",
                "rpm_version": "0.1.0",
                "rpm_release": "0.1.rc1",
                **overrides,
            }
        )

    def run_script(self, *arguments, script=None):
        return subprocess.run(
            ["/bin/bash", "-s", "--", *arguments],
            input=script or self.render(),
            text=True,
            capture_output=True,
            timeout=5,
        )

    def test_complete_script_parses_and_help_identifies_exact_selection(self):
        script = self.render()
        parsed = subprocess.run(["/bin/bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0.1.0rc1 (staging, arm64)", result.stdout)
        self.assertNotIn("# RELEASE_PINS", script)

    def test_omitted_wrong_or_extra_version_arguments_stop_before_system_access(self):
        for args in (
            (),
            ("--version", "latest"),
            ("--version", "0.1.0rc1", "extra"),
            ("--help", "extra"),
        ):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Specify --version 0.1.0rc1", result.stderr)

    def test_incomplete_piped_download_cannot_execute_a_partial_installer(self):
        script = self.render().split("    work=$(mktemp", 1)[0]
        result = self.run_script("--version", "0.1.0rc1", script=script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("syntax error", result.stderr)
        self.assertNotIn("installation stopped", result.stderr)

    def test_rejects_unpinned_or_ambiguous_trust_inputs(self):
        invalid = (
            {"channel": "latest"},
            {"fingerprint": "A" * 16},
            {"fingerprint": "a" * 40},
            {"fingerprint": "A" * 40 + "\n"},
            {"architecture": "i386"},
            {"package": "bash"},
            {"package": "branespace-rd", "channel": "production"},
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.render(**value)

    def test_rejects_transport_and_configuration_injection(self):
        for url in (
            "http://example.test/linux",
            "https://user:password@example.test/linux",
            "https://example.test:8443/linux",
            "https://example.test/linux?channel=latest",
            "https://example.test/linux#pin",
            "https://example.test/../linux",
            "https://example.test/%0aenabled=0",
            "https://example.test/linux\nother",
            "https://example.test/$basearch",
            "https://example.test/linux/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.render(base_url=url)
        for field in ("release_version", "deb_version", "rpm_version", "rpm_release"):
            for value in ("", "latest", "0.1;touch /tmp/unwanted", "0.1\n", "--nogpgcheck"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.render(**{field: value})


class LinuxArchiveInspectionTests(unittest.TestCase):
    def setUp(self):
        self.data = b"print('selected application')\n"
        self.expected = {
            ".": {"directory": True, "mode": 0o755},
            "bin": {"directory": True, "mode": 0o755},
            "bin/app": {
                "size": len(self.data),
                "sha256": hashlib.sha256(self.data).hexdigest(),
                "mode": 0o755,
            },
            "entry": {"link": "bin/app"},
        }

    def tar(self, *, alter=None, duplicate=False, omit=None, trailing=b""):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as archive:
            for name, record in self.expected.items():
                if name == omit:
                    continue
                member = tarfile.TarInfo(name)
                member.uid = member.gid = 0
                member.uname = member.gname = "root"
                member.mode = record.get("mode", 0o777)
                contents = self.data if "size" in record else b""
                member.size = len(contents)
                if "directory" in record:
                    member.type = tarfile.DIRTYPE
                elif "link" in record:
                    member.type = tarfile.SYMTYPE
                    member.linkname = record["link"]
                if alter and name == "bin/app":
                    alter(member)
                archive.addfile(member, io.BytesIO(contents))
                if duplicate and name == "bin/app":
                    archive.addfile(member, io.BytesIO(contents))
        return io.BytesIO(stream.getvalue() + trailing)

    def cpio(self, *, alter=None, omit=None, duplicate=False, trailing=b""):
        result = bytearray()
        entries = [*self.expected, "TRAILER!!!"]
        if duplicate:
            entries.insert(-1, "bin/app")
        for index, name in enumerate(entries):
            if name == omit:
                continue
            record = self.expected.get(name, {})
            contents = self.data if "size" in record else record.get("link", "").encode()
            mode = 0o040755 if "directory" in record else 0o120777 if "link" in record else 0o100755
            encoded = name.encode() + b"\0"
            fields = [index, mode, 0, 0, 1, 0, len(contents), 0, 0, 0, 0, len(encoded), 0]
            if alter and name == "bin/app":
                alter(fields)
            result.extend(b"070701" + b"".join(f"{field:08x}".encode() for field in fields))
            result.extend(encoded)
            result.extend(b"\0" * (-len(result) % 4))
            result.extend(contents)
            result.extend(b"\0" * (-len(result) % 4))
        return io.BytesIO(bytes(result) + trailing)

    def test_exact_native_payload_profiles_preserve_every_byte_mode_and_link(self):
        checksums = inspect_tar(self.tar(), self.expected)
        self.assertEqual(
            checksums, {"bin/app": hashlib.md5(self.data, usedforsecurity=False).hexdigest()}
        )
        inspect_cpio(self.cpio(), self.expected)

    def test_native_hook_uses_exact_digest_with_bounded_streaming(self):
        expected = {name: dict(row) for name, row in self.expected.items()}
        expected["bin/app"].pop("size")
        expected["bin/app"]["maximum_size"] = 16 * 1024 * 1024
        for archive, inspect in ((self.tar, inspect_tar), (self.cpio, inspect_cpio)):
            captured = io.BytesIO()
            inspect(archive(), expected, capture=("bin/app", captured))
            self.assertEqual(captured.getvalue(), self.data)
        expected["bin/app"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseValidationError, "file bytes differ"):
            inspect_cpio(self.cpio(), expected)
        expected["bin/app"]["maximum_size"] = len(self.data) - 1
        with self.assertRaisesRegex(ReleaseValidationError, "metadata differs"):
            inspect_cpio(self.cpio(), expected)

    def test_rpm_selection_requires_an_explicit_hook_and_fixed_configuration(self):
        from tools.web_shell.package_linux import dnf_build

        for digest in (None, "", "unknown", "A" * 64):
            with self.subTest(digest=digest), self.assertRaises(ReleaseValidationError):
                inspection.payload_selection({}, debian=False, expected_dnf_plugin_sha256=digest)
        with self.assertRaises(ReleaseValidationError):
            inspection.payload_selection({}, debian=True, expected_dnf_plugin_sha256="a" * 64)
        expected = inspection.payload_selection(
            {}, debian=False, expected_dnf_plugin_sha256="a" * 64
        )
        self.assertEqual(expected[str(dnf_build.PLUGIN.relative_to("/"))]["sha256"], "a" * 64)
        self.assertEqual(
            expected[str(dnf_build.CONFIGURATION.relative_to("/"))],
            inspection._bytes_record(dnf_build.configuration("branespace-rd").encode()),
        )

    def test_native_hook_dependency_rows_cannot_inject_package_directives(self):
        from tools.web_shell.package_linux import dnf_build

        good = b"libdnf5.so.2()(64bit)\nlibc.so.6(GLIBC_2.38)(64bit)\nrtld(GNU_HASH)\n"
        with patch.object(dnf_build, "run_step", return_value=good):
            self.assertEqual(
                dnf_build.rpm_requirements(Path("fixture"), workspace=Path("unused")),
                tuple(sorted(good.decode().splitlines())),
            )
        for data in (b"", b"other-package\n", b"%post\n", good + b"Requires: shell\n", good * 44):
            with (
                self.subTest(data=data[:40]),
                patch.object(dnf_build, "run_step", return_value=data),
                self.assertRaisesRegex(ReleaseValidationError, "loader requirements"),
            ):
                dnf_build.rpm_requirements(Path("fixture"), workspace=Path("unused"))

    def test_debian_selection_requires_its_own_hook_and_fixed_configuration(self):
        from tools.web_shell.package_apt import build as apt_build

        for digest in (None, "", "unknown", "A" * 64):
            with self.subTest(digest=digest), self.assertRaises(ReleaseValidationError):
                inspection.payload_selection({}, debian=True, expected_apt_hook_sha256=digest)
        with self.assertRaises(ReleaseValidationError):
            inspection.payload_selection({}, debian=False, expected_apt_hook_sha256="a" * 64)
        expected = inspection.payload_selection({}, debian=True, expected_apt_hook_sha256="a" * 64)
        self.assertEqual(expected[str(apt_build.HOOK.relative_to("/"))]["mode"], 0o755)
        self.assertEqual(expected[str(apt_build.HOOK.relative_to("/"))]["sha256"], "a" * 64)
        self.assertEqual(
            expected[str(apt_build.CONFIGURATION.relative_to("/"))],
            inspection._bytes_record(apt_build.configuration("branespace-rd").encode()),
        )

    def test_debian_dependencies_cannot_inject_control_fields(self):
        from tools.web_shell.package_apt import build as apt_build

        good = b"shlibs:Depends=libapt-pkg7.0 (>= 3.0~), libc6 (>= 2.38)\n"
        for raw in (
            good,
            b"",
            good + b"other=value\n",
            b"shlibs:Depends=libc6\nPre-Depends: evil\n",
            b"shlibs:Depends=${evil}\n",
            b"shlibs:Depends=libc6 (>= 2.38) | evil\n",
        ):
            with (
                tempfile.TemporaryDirectory() as temporary,
                patch.object(apt_build, "run_step", return_value=raw),
            ):
                workspace = Path(temporary).resolve()
                workspace.chmod(0o700)
                if raw == good:
                    self.assertEqual(
                        apt_build.debian_requirements(Path("unused"), workspace=workspace),
                        ("libapt-pkg7.0 (>= 3.0~)", "libc6 (>= 2.38)"),
                    )
                else:
                    with (
                        self.subTest(raw=raw),
                        self.assertRaisesRegex(ReleaseValidationError, "loader requirements"),
                    ):
                        apt_build.debian_requirements(Path("unused"), workspace=workspace)

    def test_duplicate_missing_extra_and_changed_payloads_are_refused(self):
        for build, inspect in ((self.tar, inspect_tar), (self.cpio, inspect_cpio)):
            for parameters in (
                {"duplicate": True},
                {"omit": "bin/app"},
                {"trailing": b"another archive"},
            ):
                with (
                    self.subTest(format=build.__name__, parameters=parameters),
                    self.assertRaises(ReleaseValidationError),
                ):
                    inspect(build(**parameters), self.expected)
            stream = build()
            self.data = self.data.replace(b"selected", b"tampered")
            with self.subTest(format=build.__name__), self.assertRaises(ReleaseValidationError):
                inspect(build(), self.expected)
            self.data = b"print('selected application')\n"
            reduced = dict(self.expected)
            del reduced["entry"]
            with self.assertRaises(ReleaseValidationError):
                inspect(stream, reduced)

    def test_tar_rejects_traversal_privilege_links_devices_and_foreign_owners(self):
        for field, value in (
            ("name", "../outside"),
            ("name", "/outside"),
            ("mode", 0o4755),
            ("uid", 1000),
            ("uname", "another-user"),
            ("type", tarfile.LNKTYPE),
            ("type", tarfile.CHRTYPE),
            ("type", tarfile.GNUTYPE_SPARSE),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ReleaseValidationError):
                inspect_tar(
                    self.tar(alter=lambda item, f=field, v=value: setattr(item, f, v)),
                    self.expected,
                )

    def test_cpio_rejects_set_id_hard_links_devices_and_foreign_owners(self):
        for index, value in ((1, 0o104755), (1, 0o020600), (2, 1000), (3, 1000), (4, 2), (9, 1)):
            with self.subTest(index=index, value=value), self.assertRaises(ReleaseValidationError):
                inspect_cpio(
                    self.cpio(alter=lambda fields, i=index, v=value: fields.__setitem__(i, v)),
                    self.expected,
                )

    def test_variable_metadata_sizes_are_checked_before_reading_payload(self):
        header = tarfile.TarInfo("pax")
        header.type = tarfile.XHDTYPE
        header.size = 2**31
        with self.assertRaisesRegex(ReleaseValidationError, "unsupported file semantics"):
            inspect_tar(io.BytesIO(header.tobuf()), self.expected)
        header.type = tarfile.GNUTYPE_LONGNAME
        with self.assertRaisesRegex(ReleaseValidationError, "extended path exceeds"):
            inspect_tar(io.BytesIO(header.tobuf()), self.expected)
        with self.assertRaisesRegex(ReleaseValidationError, "metadata differs"):
            inspect_cpio(
                self.cpio(alter=lambda fields: fields.__setitem__(6, 2**31)), self.expected
            )

    def test_large_files_are_streamed_and_long_gnu_names_are_supported(self):
        self.data = b"a" * (3 * 1024 * 1024 + 1)
        name = "bin/" + "a" * 150
        self.expected = {
            name: {
                "size": len(self.data),
                "sha256": hashlib.sha256(self.data).hexdigest(),
                "mode": 0o755,
            }
        }

        class BoundedReads(io.BytesIO):
            def read(inner, size=-1):
                if not 0 <= size <= 1024 * 1024:
                    raise AssertionError("Unbounded package payload read")
                return super().read(size)

        inspect_tar(BoundedReads(self.tar().getvalue()), self.expected)
        inspect_cpio(BoundedReads(self.cpio().getvalue()), self.expected)

    def test_truncation_bad_headers_and_partial_extended_names_are_refused(self):
        for stream, inspect in ((self.tar(), inspect_tar), (self.cpio(), inspect_cpio)):
            value = stream.getvalue()
            for truncated in (value[:10], value[:300]):
                with (
                    self.subTest(inspect=inspect.__name__),
                    self.assertRaises(ReleaseValidationError),
                ):
                    inspect(io.BytesIO(truncated), self.expected)

    def test_debian_checksums_keep_native_path_component_order(self):
        with tempfile.TemporaryDirectory() as root:
            payload = Path(root)
            (payload / "a").mkdir()
            (payload / "a/b").write_bytes(b"nested")
            (payload / "a.py").write_bytes(b"sibling")
            checksums = {
                "a.py": hashlib.md5(b"sibling", usedforsecurity=False).hexdigest(),
                "a/b": hashlib.md5(b"nested", usedforsecurity=False).hexdigest(),
            }
            self.assertEqual(
                inspection._debian_checksums(checksums),
                package._debian_checksums(payload).encode(),
            )
            self.assertTrue(
                inspection._debian_checksums(checksums).splitlines()[0].endswith(b"a/b")
            )

    def test_rpm_large_file_manifest_streams_rows_and_accepts_native_absent_capabilities(self):
        expected = {f"app/{index:05d}/" + "a" * 200: {"mode": 0o644} for index in range(8000)}
        data = "".join(f"/{name}\t100644\troot\troot\t\t0\t(none)\n" for name in expected).encode()
        self.assertGreater(len(data), 1024 * 1024)

        class BoundedRows(io.BytesIO):
            def readline(inner, size=-1):
                if not 0 <= size <= 8449:
                    raise AssertionError("Unbounded metadata read")
                return super().readline(size)

        inspection._rpm_files(BoundedRows(data), expected)

    def test_rpm_rejects_header_privilege_ghost_files_relocation_and_duplicates(self):
        expected = {"app/bin": {"mode": 0o755}}
        original = ["/app/bin", "100755", "root", "root", "", "0", "(none)"]
        valid = "\t".join(original).encode() + b"\n"
        inspection._rpm_files(io.BytesIO(valid), expected)
        for index, value in (
            (0, "app/bin"),
            (0, "/elsewhere/bin"),
            (1, "104755"),
            (2, "nobody"),
            (3, "nobody"),
            (4, "/outside"),
            (5, "64"),
            (6, "cap_net_admin=ep"),
        ):
            fields = original.copy()
            fields[index] = value
            with self.subTest(index=index), self.assertRaises(ReleaseValidationError):
                inspection._rpm_files(io.BytesIO("\t".join(fields).encode() + b"\n"), expected)
        for data in (valid * 2, b"", valid[:-1], b"a" * 8449, b"invalid\n"):
            with self.assertRaises(ReleaseValidationError):
                inspection._rpm_files(io.BytesIO(data), expected)


class LinuxRepositoryPreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-feed-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "app"
        self.app.mkdir(mode=0o700)
        self.key = self.root / "key"
        self.key.mkdir(mode=0o700)
        self.workspace = self.root / "repository"
        self.facts = {
            "architecture": "arm64",
            "glibc_minimum": "2.41",
            "systemd_minimum": 257,
            "apt_native_requirements": ["libapt-pkg7.0 (>= 3.0~)", "libarchive13t64 (>= 3.7.4)"],
        }

    def prepare(self, **overrides):
        arguments = {
            "app": self.app,
            "artifact": self.root / "input.deb",
            "workspace": self.workspace,
            "package_format": "deb",
            "expected_application_sha256": "a" * 64,
            "expected_package_sha256": "b" * 64,
            "signing_home": self.key,
            "fingerprint": "A" * 40,
            "valid_until": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            **overrides,
        }
        with patch.object(repository.sys, "platform", "linux"):
            return repository.prepare_repository(**arguments)

    def test_failed_package_or_release_admission_never_reaches_the_signing_key(self):
        for failure in ("package", "release"):
            self.workspace = self.root / failure
            with (
                patch.object(repository, "inspect_package", return_value=self.facts) as archive,
                patch.object(repository, "_verify_release") as release,
                patch.object(repository, "run_step") as native,
            ):
                (archive if failure == "package" else release).side_effect = ReleaseValidationError(
                    "fixture rejection"
                )
                with self.assertRaises(ReleaseValidationError):
                    self.prepare()
                native.assert_not_called()
                if failure == "package":
                    release.assert_not_called()
                self.assertTrue((self.workspace / "failure.json").exists())
                self.assertFalse((self.workspace / "public").exists())

    def test_release_verification_requires_exact_result_and_no_instance_creation(self):
        digest = inventory_digest(inventory(self.app))
        for answer, creates_home in (
            (b'{"state":"failed"}', False),
            (b'{"state":"verified","extra":true}', False),
            (b'{"state":"verified"}', True),
        ):

            def native(command, *, response=answer, create=creates_home, **_):
                if create:
                    Path(command[-1]).mkdir(mode=0o700)
                return response

            with (
                patch.object(repository, "run_step", side_effect=native),
                self.assertRaises(ReleaseValidationError),
            ):
                repository._verify_release(self.app, self.root, digest)

    def test_custody_expiry_and_native_macro_inputs_fail_before_commands(self):
        for overrides in (
            {"valid_until": 1},
            {"fingerprint": "A" * 16},
            {"fingerprint": "A" * 40 + "\n"},
            {"workspace": self.key / "output"},
            {"signing_home": self.app},
            {"workspace": self.root / "native%macro"},
        ):
            with (
                patch.object(repository, "inspect_package") as inspect,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare(**overrides)
            inspect.assert_not_called()
        self.key.chmod(0o755)
        with (
            patch.object(repository, "inspect_package") as inspect,
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        inspect.assert_not_called()

    def test_one_pinned_public_identity_allows_subkeys_but_not_another_root(self):
        listing = f"pub:::::::::\nfpr:::::::::{'A' * 40}:\nsub:::::::::\nfpr:::::::::{'B' * 40}:\n".encode()
        repository._key_identity(listing, "A" * 40)
        for contents in (
            b"",
            listing.replace(b"A", b"C"),
            listing + listing,
            b"sub:\nfpr:::::::::" + b"A" * 40,
        ):
            with self.assertRaises(ReleaseValidationError):
                repository._key_identity(contents, "A" * 40)

    def test_rpm_verification_uses_armored_key_and_rejects_unsigned_success(self):
        key = self.root / "public.asc"
        key.write_bytes(b"binary key fixture")
        with patch.object(repository, "run_step") as run, self.assertRaises(ReleaseValidationError):
            repository._verify_rpm(self.root / "package.rpm", key, self.root)
        run.assert_not_called()
        key.write_bytes(b"-----BEGIN PGP PUBLIC KEY BLOCK-----\nfixture\n")
        with (
            patch.object(
                repository, "run_step", side_effect=[b"", b"", b"package.rpm: digests OK\n"]
            ) as run,
            self.assertRaisesRegex(ReleaseValidationError, "did not confirm a signature"),
        ):
            repository._verify_rpm(self.root / "package.rpm", key, self.root)
        self.assertEqual(run.call_args_list[1].args[0][-2:], ["--import", str(key)])

    def test_apt_catalog_binds_package_bytes_expiry_and_content_addressed_indexes(self):
        root = self.root / "public/staging/apt/arm64"
        root.mkdir(parents=True)
        package_bytes = b"selected native package"
        artifact = self.root / "input.deb"
        artifact.write_bytes(package_bytes)
        issued = datetime(2026, 10, 19, tzinfo=UTC)
        release = repository._apt_catalog(
            root, artifact, self.facts, issued, issued + timedelta(hours=2)
        )
        self.assertIn("Valid-Until: Mon, 19 Oct 2026 02:00:00 GMT", release.read_text())
        self.assertIn("Acquire-By-Hash: yes", release.read_text())
        digest = hashlib.sha256(package_bytes).hexdigest()
        self.assertEqual((root / f"pool/{digest}.deb").read_bytes(), package_bytes)
        index = release.parent / "main/binary-arm64/Packages"
        self.assertIn(f"Filename: pool/{digest}.deb\n", index.read_text())
        self.assertIn("libapt-pkg7.0 (>= 3.0~), libarchive13t64 (>= 3.7.4)", index.read_text())
        compressed = index.with_name("Packages.gz")
        self.assertEqual(gzip.decompress(compressed.read_bytes()), index.read_bytes())
        for path in (index, compressed):
            sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(
                (path.parent / "by-hash/SHA256" / sha256).read_bytes(), path.read_bytes()
            )
            self.assertIn(f" {sha256} {path.stat().st_size} ", release.read_text())
        public = self.root / "public"
        plan = repository._publication_plan(public)
        ranks = {"immutable": 0, "index-alias": 1, "catalog": 2}
        self.assertEqual(
            [ranks[row["role"]] for row in plan], sorted(ranks[row["role"]] for row in plan)
        )
        for row in plan:
            self.assertEqual(
                hashlib.sha256((public / row["path"]).read_bytes()).hexdigest(), row["sha256"]
            )
        (public / "indirect").symlink_to(artifact)
        with self.assertRaises(ReleaseValidationError):
            repository._publication_plan(public)


class LinuxPackagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-package-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "input"
        self.output = self.root / "output"
        self.write("bin/branespace", b"never execute this fixture", executable=True)
        self.write("bin/branespace-desktop", b"never execute this fixture", executable=True)
        self.write("runtime/data.txt", b"exact payload\n")
        (self.app / "runtime/alias").symlink_to("data.txt")
        host = {
            "operating_system": "linux",
            "operating_system_version": "7.0.14-test",
            "architecture": "aarch64",
            "python_implementation": "CPython",
            "python_version": "3.14.8",
        }
        lock = json.dumps({"qualified_host": host}).encode()
        self.record = {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {"compatibility_lock_sha256": "sha256:" + hashlib.sha256(lock).hexdigest()},
            "envelope": {
                "operating_system": {
                    "name": "linux",
                    "version": "7.0.14-test",
                    "architecture": "aarch64",
                },
                "runtime": {
                    "platform": "linux",
                    "architecture": "aarch64",
                    "implementation": "cpython",
                    "version": "3.14.8",
                },
                "browser": {"name": "firefox", "version": "153.5.0"},
                "support_profile": {
                    "architecture": "arm64",
                    "python": {"implementation": "cpython", "version": "3.14.8"},
                    "operating_system": {
                        "name": "linux",
                        "versions": {"minimum": "7.0.14", "maximum_exclusive": "7.0.15"},
                        "libc": {"family": "glibc", "minimum": "2.41"},
                    },
                    "service": {"manager": "systemd", "scope": "user-login", "minimum": 257},
                    "browser": {
                        "name": "firefox",
                        "versions": {"minimum": "153.5.0", "maximum_exclusive": "153.6"},
                        "required_features": FEATURES,
                    },
                },
            },
        }
        self.write("release/compatibility-lock.json", lock)
        self.write_record()
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def write(self, relative, data, *, executable=False):
        path = self.app / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o700 if executable else 0o600)

    def write_record(self):
        raw = json.dumps(self.record).encode()
        self.write("release/shell-compatibility.json", raw)
        self.write(
            "desktop.json",
            json.dumps(
                {
                    "schema": package.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                }
            ).encode(),
        )

    def prepare(self):
        with patch.object(package.sys, "platform", "linux"):
            return package.prepare(
                app=self.app,
                workspace=self.output,
                expected_sha256=self.digest,
                package_format="deb",
            )

    def fake_build(self, app, workspace, facts, selected):
        from tools.web_shell.package_apt import build as apt_build

        extracted = workspace / "extracted"
        (extracted / "opt").mkdir(parents=True)
        copy_payload(app, extracted / package.TARGET.relative_to("/"), selected)
        for path in (package.COMMAND, package.MENU):
            (extracted / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
        (extracted / package.COMMAND.relative_to("/")).symlink_to(package.TARGET / "bin/branespace")
        (extracted / package.MENU.relative_to("/")).write_text(
            package.entry_contents(package.TARGET)
        )
        hook = workspace / "branespace-rd-apt"
        hook.write_bytes(b"inert hook fixture")
        hook.chmod(0o755)
        for path in (apt_build.HOOK, apt_build.CONFIGURATION):
            (extracted / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
        (extracted / apt_build.HOOK.relative_to("/")).write_bytes(hook.read_bytes())
        (extracted / apt_build.HOOK.relative_to("/")).chmod(0o755)
        (extracted / apt_build.CONFIGURATION.relative_to("/")).write_text(
            apt_build.configuration("branespace-rd")
        )
        artifact = workspace / "test.deb"
        artifact.write_bytes(b"inert archive fixture")
        return artifact, extracted

    def test_exact_capture_preserves_links_bytes_and_executable_meaning(self):
        target = self.root / "captured"
        copy_payload(self.app, target, self.original)
        self.assertEqual(inventory(target), self.original)
        self.assertEqual(inventory(self.app), self.original)
        self.assertEqual((target / "bin/branespace").stat().st_mode & 0o777, 0o755)
        self.assertEqual((target / "runtime/data.txt").stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.app / "runtime/data.txt").stat().st_mode & 0o777, 0o600)

    def test_changed_source_refused_before_any_package_command(self):
        self.write("runtime/data.txt", b"changed")
        with patch.object(package, "_deb") as build, self.assertRaises(ReleaseValidationError):
            self.prepare()
        build.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unsafe_source_modes_and_hardlinks_are_refused(self):
        path = self.app / "runtime/data.txt"
        path.chmod(0o666)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        path.chmod(0o600)
        os.link(path, self.app / "runtime/second")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)

    @unittest.skipUnless(sys.platform == "linux", "native Linux set-ID modes")
    def test_set_id_source_files_are_refused(self):
        path = self.app / "runtime/data.txt"
        for mode in (0o4755, 0o2755):
            path.chmod(mode)
            self.assertEqual(path.stat().st_mode & 0o7777, mode)
            with self.subTest(mode=mode), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_links_cannot_escape_or_use_absolute_targets(self):
        link = self.app / "runtime/alias"
        for value in ("../../outside", str(self.app / "runtime/data.txt")):
            link.unlink()
            (self.root / "outside").write_text("outside")
            link.symlink_to(value)
            with self.subTest(target=value), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_special_files_control_characters_and_indirect_roots_refused(self):
        fifo = self.app / "runtime/fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        fifo.unlink()
        self.write("runtime/line\nbreak", b"bad name")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        (self.app / "runtime/line\nbreak").unlink()
        indirect = self.root / "indirect"
        indirect.symlink_to(self.app)
        with self.assertRaises(ReleaseValidationError):
            inventory(indirect)

    def test_world_writable_source_ancestor_is_refused(self):
        self.root.chmod(0o777)
        try:
            with self.assertRaises(ReleaseValidationError):
                inventory(self.app)
        finally:
            self.root.chmod(0o700)

    def test_inventory_entry_and_byte_limits_are_enforced(self):
        from tools.web_shell.delivery import linux_package_payload

        for setting in ("MAX_ENTRIES", "MAX_BYTES"):
            with (
                self.subTest(setting=setting),
                patch.object(linux_package_payload, setting, 1),
                self.assertRaises(ReleaseValidationError),
            ):
                inventory(self.app)

    def test_dependency_labels_follow_the_selected_profile(self):
        facts = package.coordinates(self.app)
        self.assertIn("glibc >= 2.41, systemd >= 257", package.rpm_spec(facts))
        self.assertIn("libc6 (>= 2.41), systemd (>= 257)", package.deb_control(facts))
        self.record["envelope"]["support_profile"]["operating_system"]["libc"]["family"] = "musl"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_rpm_update_does_not_reinitialize_the_held_consumer_registry(self):
        for argument, status in (("2", 0), ("0", 1), ("3", 1), ("", 1)):
            with self.subTest(argument=argument):
                result = subprocess.run(
                    ["/bin/sh", "-s", "--", argument],
                    input=package.rpm_postinstall(),
                    text=True,
                    capture_output=True,
                    timeout=3,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout + result.stderr, "")

    def test_mismatched_release_and_inconsistent_architecture_refused(self):
        self.write("desktop.json", b"{}")
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)
        self.record["envelope"]["support_profile"]["architecture"] = "x86_64"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_success_retains_digest_and_explicit_unqualified_result(self):
        with patch.object(package, "_deb", side_effect=self.fake_build):
            result = self.prepare()
        self.assertTrue(result["archive_payload_verified"])
        self.assertFalse(result["release_qualified"])
        self.assertFalse(result["publication_eligible"])
        self.assertFalse(result["release_admission_executed"])
        self.assertTrue(result["apt_update_hook"])
        self.assertFalse(result["package_consumer_initialization_only"])
        self.assertEqual(
            result["apt_hook_sha256"], hashlib.sha256(b"inert hook fixture").hexdigest()
        )
        self.assertEqual(result["application_sha256"], self.digest)
        self.assertEqual(json.loads((self.output / "preparation.json").read_text()), result)

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
        and sys.platform == "linux"
        and os.getuid() != 0
        and Path("/usr/bin/dpkg-shlibdeps").is_file(),
        "explicit disposable unprivileged native DEB build only",
    )
    def test_native_deb_includes_exact_hook_and_dependencies(self):
        from tools.web_shell.package_apt import build as apt_build

        retained = Path(tempfile.mkdtemp(prefix="brane-deb-hook-package-", dir="/var/tmp"))
        print(f"Disposable DEB hook preparation: {retained}", flush=True)
        result = package.prepare(
            app=self.app,
            workspace=retained / "package",
            expected_sha256=self.digest,
            package_format="deb",
        )
        arguments = dict(
            app=self.app,
            artifact=Path(result["package"]),
            package_format="deb",
            expected_application_sha256=self.digest,
            expected_package_sha256=result["package_sha256"],
            expected_apt_hook_sha256=result["apt_hook_sha256"],
        )
        inspected = inspection.inspect_package(workspace=retained / "inspection", **arguments)
        self.assertTrue(result["apt_update_hook"])
        self.assertEqual(inspected["apt_hook_sha256"], result["apt_hook_sha256"])
        self.assertTrue(
            any(row.startswith("libapt-pkg") for row in inspected["apt_native_requirements"])
        )
        self.assertTrue(
            any(row.startswith("libarchive") for row in inspected["apt_native_requirements"])
        )
        hook = retained / "package/extracted" / apt_build.HOOK.relative_to("/")
        self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
        arguments["expected_apt_hook_sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseValidationError, "file bytes differ"):
            inspection.inspect_package(workspace=retained / "wrong-hook", **arguments)
        self.assertTrue((retained / "wrong-hook/failure.json").is_file())

    @unittest.skipUnless(
        os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
        and sys.platform == "linux"
        and os.getuid() != 0
        and Path("/usr/bin/rpmbuild").is_file(),
        "explicit disposable unprivileged native RPM build only",
    )
    def test_native_rpm_includes_exact_installed_dnf_hook(self):
        from tools.web_shell.package_linux import dnf_build

        # Retain native preparation/inspection diagnostics independently of the
        # temporary inert input, including on failure. Never install this RPM.
        retained = Path(tempfile.mkdtemp(prefix="brane-rpm-hook-package-", dir="/var/tmp"))
        print(f"Disposable RPM hook preparation: {retained}", flush=True)
        result = package.prepare(
            app=self.app,
            workspace=retained / "package",
            expected_sha256=self.digest,
            package_format="rpm",
        )
        self.assertTrue(result["dnf5_update_hook"])
        self.assertFalse(result["package_consumer_initialization_only"])
        for relative in (dnf_build.PLUGIN, dnf_build.CONFIGURATION):
            path = retained / "package/extracted" / relative.relative_to("/")
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        arguments = dict(
            app=self.app,
            artifact=Path(result["package"]),
            package_format="rpm",
            expected_application_sha256=self.digest,
            expected_package_sha256=result["package_sha256"],
            expected_dnf_plugin_sha256=result["dnf_plugin_sha256"],
        )
        inspected = inspection.inspect_package(workspace=retained / "inspection", **arguments)
        self.assertEqual(inspected["dnf_plugin_sha256"], result["dnf_plugin_sha256"])
        self.assertFalse(inspected["publication_eligible"])
        arguments["expected_dnf_plugin_sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseValidationError, "file bytes differ"):
            inspection.inspect_package(workspace=retained / "wrong-hook", **arguments)
        self.assertTrue((retained / "wrong-hook/failure.json").is_file())

    def test_native_archive_payload_mutation_is_detected_and_retained(self):
        def corrupt(*args):
            artifact, extracted = self.fake_build(*args)
            (extracted / package.TARGET.relative_to("/") / "runtime/data.txt").write_bytes(
                b"stripped"
            )
            return artifact, extracted

        with (
            patch.object(package, "_deb", side_effect=corrupt),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertTrue((self.output / "failure.json").is_file())
        self.assertFalse((self.output / "preparation.json").exists())
        self.assertEqual(inventory(self.app), self.original)

    def test_output_reuse_and_rpm_macro_paths_fail_before_build(self):
        for output in (
            self.app,
            self.root / "bad%path",
            self.root / "bad;path",
            self.app / "output",
        ):
            self.output = output
            with (
                self.subTest(output=output),
                patch.object(package, "_deb") as build,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare()
            build.assert_not_called()

    def test_no_root_package_preparation(self):
        with (
            patch.object(package.os, "getuid", return_value=0),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_timed_out_archive_step_retains_phase_without_retry(self):
        self.output.mkdir(mode=0o700)
        with (
            patch.object(
                package.subprocess, "run", side_effect=subprocess.TimeoutExpired("cpio", 180)
            ) as run,
            self.assertRaises(subprocess.TimeoutExpired),
        ):
            package._archive_command(["/usr/bin/cpio"], workspace=self.output, label="extract")
        run.assert_called_once()
        self.assertEqual(
            json.loads((self.output / "progress.json").read_text()),
            {"phase": "extract", "state": "failed"},
        )


if __name__ == "__main__":
    unittest.main()
