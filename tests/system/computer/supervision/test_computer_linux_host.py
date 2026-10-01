from __future__ import annotations

import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.computer import host, linux_host
from branespace.app.runtime.computer.host import (
    COMPUTER_HOST_FACTS_UNAVAILABLE_REASON,
    ComputerHostFactsUnavailable,
)


class LinuxComputerHostFactsTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.status_path = Path(temporary.name) / "status"
        self.fields = {
            "Uid": "1000 1000 1000 1000",
            "Gid": "1000 1000 1000 1000",
            "Groups": "1000 27",
            "CapInh": "0000000000000000",
            "CapPrm": "0000000000000000",
            "CapEff": "0000000000000000",
            "CapBnd": "000001ffffffffff",
            "CapAmb": "0000000000000000",
            "NoNewPrivs": "0",
        }
        self._write_status()
        self.os = SimpleNamespace(
            uname=Mock(
                return_value=SimpleNamespace(
                    sysname="Linux", release="6.12", version="#1 Linux", machine="x86_64"
                )
            ),
            stat=Mock(return_value=SimpleNamespace(st_dev=4, st_ino=4026531837)),
            getresuid=Mock(return_value=(1000, 1000, 1000)),
            getresgid=Mock(return_value=(1000, 1000, 1000)),
            getuid=Mock(return_value=1000),
            geteuid=Mock(return_value=1000),
            getgid=Mock(return_value=1000),
            getegid=Mock(return_value=1000),
            getgroups=Mock(return_value=[27, 1000]),
        )
        for owner, attribute, value in (
            (linux_host, "_STATUS_PATH", self.status_path),
            (linux_host, "os", self.os),
            (linux_host, "sys", SimpleNamespace(platform="linux")),
            (host, "sys", SimpleNamespace(platform="linux")),
        ):
            self.enterContext(patch.object(owner, attribute, value))

    def _write_status(self, *, extra: bytes = b"") -> None:
        self.status_path.write_bytes(
            b"Name:\tprivate-\xff-process\n"
            + "".join(f"{key}:\t{value}\n" for key, value in self.fields.items()).encode("ascii")
            + extra
        )

    def _assert_unavailable(self) -> None:
        with self.assertRaises(ComputerHostFactsUnavailable) as caught:
            host.resolve_local_computer_host_facts()
        self.assertEqual(str(caught.exception), COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)

    def test_dispatch_resolves_linux_kernel_platform_and_stable_principal(self) -> None:
        first = host.resolve_local_computer_host_facts()
        self.fields["Groups"] = "27 1000"
        self._write_status()
        second = host.resolve_local_computer_host_facts()
        self.assertEqual(first.platform_family, "linux")
        self.assertEqual(first.platform_release, "6.12")
        self.assertEqual(first.platform_build, "#1 Linux")
        self.assertEqual(first.architecture, "x86_64")
        self.assertEqual(first.host_principal_revision, second.host_principal_revision)
        self.assertRegex(first.host_principal_revision, r"^sha256:[a-f0-9]{64}$")
        self.assertEqual(repr(first), "<trusted computer host facts>")
        self.assertEqual(self.os.stat.call_args.args, ("/proc/thread-self/ns/user",))

    def test_platform_mismatch_and_unbounded_kernel_fields_fail_closed(self) -> None:
        for field, value in (
            ("sysname", "Darwin"),
            ("release", ""),
            ("version", "x" * 129),
            ("machine", "aarch64\x00"),
            ("version", "\udcff"),
        ):
            original = getattr(self.os.uname.return_value, field)
            with self.subTest(field=field):
                setattr(self.os.uname.return_value, field, value)
                self._assert_unavailable()
            setattr(self.os.uname.return_value, field, original)

    def test_missing_duplicate_malformed_and_oversized_status_fail_closed(self) -> None:
        valid = self.status_path.read_bytes()
        cases = (
            b"",
            b"Uid:\t1000 1000 1000 1000\n",
            b"x" * 65_537,
            valid + b"Uid:\t1000 1000 1000 1000\n",
            valid + b"\x00",
        )
        for content in cases:
            with self.subTest(length=len(content)):
                self.status_path.write_bytes(content)
                self._assert_unavailable()
        self.status_path.unlink()
        self._assert_unavailable()

    def test_privileged_saved_filesystem_ids_and_capabilities_fail_closed(self) -> None:
        for key, value in (
            ("Uid", "0 0 0 0"),
            ("Uid", "1000 1000 0 1000"),
            ("Uid", "1000 1000 1000 0"),
            ("Gid", "1000 1000 0 1000"),
            ("Gid", "1000 1000 1000 0"),
            *((field, "0000000000000001") for field in ("CapInh", "CapPrm", "CapEff", "CapAmb")),
        ):
            original = self.fields[key]
            with self.subTest(key=key, value=value):
                self.fields[key] = value
                self._write_status()
                self._assert_unavailable()
            self.fields[key] = original

    def test_malformed_authority_fields_fail_closed(self) -> None:
        for key, value in (
            ("Uid", "1000 1000 1000"),
            ("Uid", "-1 -1 -1 -1"),
            ("Gid", "4294967296 4294967296 4294967296 4294967296"),
            ("Groups", " ".join(str(i) for i in range(257))),
            ("CapBnd", "0x01"),
            ("CapPrm", "g" * 16),
            ("NoNewPrivs", "2"),
        ):
            original = self.fields[key]
            with self.subTest(key=key):
                self.fields[key] = value
                self._write_status()
                self._assert_unavailable()
            self.fields[key] = original

    def test_current_thread_syscalls_must_match_proc_status(self) -> None:
        for name, value in (
            ("getresuid", (1000, 1000, 0)),
            ("getresgid", (1000, 1000, 0)),
            ("getuid", 1001),
            ("geteuid", True),
            ("getgid", 1001),
            ("getegid", 0),
            ("getgroups", [1000]),
            ("getgroups", [27.0, 1000]),
        ):
            method = getattr(self.os, name)
            original = method.return_value
            with self.subTest(name=name, value=value):
                method.return_value = value
                self._assert_unavailable()
            method.return_value = original

    def test_namespace_and_capability_bounding_drift_are_rejected(self) -> None:
        with self.subTest(drift="namespace"):
            self.os.stat.side_effect = (
                SimpleNamespace(st_dev=4, st_ino=10),
                SimpleNamespace(st_dev=4, st_ino=11),
            )
            self._assert_unavailable()
        self.os.stat.side_effect = None
        for field, value in (("CapBnd", "0000000000000000"), ("NoNewPrivs", "1")):
            original = self.fields[field]
            with self.subTest(drift=field):

                def change(field=field, value=value):
                    self.fields[field] = value
                    self._write_status()
                    return self.os.uname.return_value

                self.os.uname.side_effect = change
                self._assert_unavailable()
            self.fields[field] = original
            self._write_status()
        self.os.uname.side_effect = None

    def test_namespace_bounding_set_and_no_new_privileges_are_bound(self) -> None:
        before = host.resolve_local_computer_host_facts().host_principal_revision
        self.fields["CapBnd"] = "0000000000000000"
        self._write_status()
        bounding = host.resolve_local_computer_host_facts().host_principal_revision
        self.fields["NoNewPrivs"] = "1"
        self._write_status()
        nnp = host.resolve_local_computer_host_facts().host_principal_revision
        self.os.stat.return_value = SimpleNamespace(st_dev=4, st_ino=4026531900)
        namespace = host.resolve_local_computer_host_facts().host_principal_revision
        self.assertEqual(len({before, bounding, nnp, namespace}), 4)

    def test_unknown_and_windows_platform_have_no_native_fallback(self) -> None:
        for platform in ("win32", "unknown"):
            with self.subTest(platform=platform), patch.object(host.sys, "platform", platform):
                self._assert_unavailable()
        self.os.uname.assert_not_called()


@unittest.skipUnless(sys.platform == "linux", "requires a native ordinary-user Linux process")
class NativeLinuxComputerHostFactsTests(unittest.TestCase):
    def test_native_kernel_probe_is_consistent_in_a_worker_thread(self) -> None:
        facts = host.resolve_local_computer_host_facts()
        kernel = os.uname()
        self.assertEqual(facts.platform_family, "linux")
        self.assertEqual(
            (facts.platform_release, facts.platform_build, facts.architecture),
            (kernel.release, kernel.version, kernel.machine),
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            worker = executor.submit(host.resolve_local_computer_host_facts).result(timeout=5)
        self.assertEqual(facts.host_principal_revision, worker.host_principal_revision)


if __name__ == "__main__":
    unittest.main()
