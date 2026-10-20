import hashlib
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery import linux_package_inspection as inspection
from tools.web_shell.delivery.linux_package_inspection import inspect_cpio, inspect_tar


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
