from __future__ import annotations

import copy
import pickle
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.computer import host as computer_host
from branespace.app.runtime.computer.host import (
    COMPUTER_HOST_FACTS_UNAVAILABLE_REASON,
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
    resolve_local_macos_computer_host_facts,
)


class _ForbiddenEnvironment:
    def __getitem__(self, key: object) -> object:
        del key
        raise AssertionError("host-facts resolution must not read the environment")

    def __iter__(self):
        raise AssertionError("host-facts resolution must not iterate the environment")

    def __len__(self) -> int:
        raise AssertionError("host-facts resolution must not inspect the environment")

    def get(self, key: object, default: object = None) -> object:
        del key, default
        raise AssertionError("host-facts resolution must not read the environment")


class ComputerHostFactsTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.system_version_path = Path(temporary_directory.name) / "SystemVersion.plist"
        self._write_plist(
            {
                "ProductBuildVersion": "23G93",
                "ProductName": "macOS",
                "ProductVersion": "14.6.1",
            }
        )

    def _write_plist(self, value: object) -> None:
        self.system_version_path.write_bytes(plistlib.dumps(value))

    def _resolve(
        self,
        *,
        platform: str = "darwin",
        sysname: str = "Darwin",
        architecture: str = "arm64",
        real_uids: tuple[int, int] = (501, 501),
        effective_uids: tuple[int, int] = (501, 501),
        real_gids: tuple[int, int] = (20, 20),
        effective_gids: tuple[int, int] = (20, 20),
        supplementary_groups: tuple[tuple[int, ...], tuple[int, ...]] = (
            (12, 20),
            (12, 20),
        ),
    ) -> ComputerHostFacts:
        with (
            patch.object(
                computer_host,
                "_MACOS_SYSTEM_VERSION_PATH",
                self.system_version_path,
            ),
            patch.object(computer_host.sys, "platform", platform),
            patch.object(
                computer_host.os,
                "uname",
                return_value=SimpleNamespace(sysname=sysname, machine=architecture),
            ),
            patch.object(computer_host.os, "getuid", side_effect=real_uids),
            patch.object(computer_host.os, "geteuid", side_effect=effective_uids),
            patch.object(computer_host.os, "getgid", side_effect=real_gids),
            patch.object(computer_host.os, "getegid", side_effect=effective_gids),
            patch.object(
                computer_host.os,
                "getgroups",
                side_effect=[
                    list(supplementary_groups[0]),
                    list(supplementary_groups[1]),
                ],
            ),
        ):
            return resolve_local_macos_computer_host_facts()

    def _assert_unavailable(self, callback) -> None:
        with self.assertRaises(ComputerHostFactsUnavailable) as caught:
            callback()
        self.assertEqual(str(caught.exception), COMPUTER_HOST_FACTS_UNAVAILABLE_REASON)

    def test_valid_macos_probe_is_deterministic_and_normalizes_group_order(self) -> None:
        facts = self._resolve(
            supplementary_groups=((20, 12), (12, 20)),
        )

        self.assertEqual(facts.platform_family, "macos")
        self.assertEqual(facts.platform_release, "14.6.1")
        self.assertEqual(facts.platform_build, "23G93")
        self.assertEqual(facts.architecture, "arm64")
        self.assertEqual(
            facts.host_principal_revision,
            "sha256:110c7a4d712bd146b3a6da4c58db36eedfbb591ed8178e4bf4ec80d7ceeda8cb",
        )

    def test_unsupported_platform_or_non_darwin_uname_fails_closed(self) -> None:
        with (
            patch.object(computer_host.sys, "platform", "linux"),
            patch.object(computer_host.os, "uname") as uname,
        ):
            self._assert_unavailable(resolve_local_macos_computer_host_facts)
        uname.assert_not_called()

        self._assert_unavailable(lambda: self._resolve(sysname="Linux"))

    def test_missing_malformed_and_oversized_system_plist_fail_closed(self) -> None:
        invalid_contents = (
            b"",
            b"not a property list",
            plistlib.dumps(["not", "a", "mapping"]),
            plistlib.dumps({"ProductBuildVersion": "23G93"}),
            plistlib.dumps({"ProductVersion": "14.6.1"}),
            plistlib.dumps(
                {
                    "ProductBuildVersion": "23G93",
                    "ProductVersion": 14,
                }
            ),
            b"x" * (computer_host._MACOS_SYSTEM_VERSION_MAX_BYTES + 1),
        )
        for content in invalid_contents:
            with self.subTest(content_length=len(content)):
                self.system_version_path.write_bytes(content)
                self._assert_unavailable(self._resolve)

        self.system_version_path.unlink()
        self._assert_unavailable(self._resolve)

    def test_root_and_real_effective_identity_mismatches_fail_closed(self) -> None:
        cases = (
            {
                "real_uids": (0, 0),
                "effective_uids": (0, 0),
            },
            {
                "real_uids": (501, 501),
                "effective_uids": (502, 502),
            },
            {
                "real_gids": (20, 20),
                "effective_gids": (21, 21),
            },
        )
        for identity in cases:
            with self.subTest(identity=identity):
                self._assert_unavailable(lambda identity=identity: self._resolve(**identity))

    def test_supplementary_group_drift_and_principal_races_fail_closed(self) -> None:
        self._assert_unavailable(lambda: self._resolve(supplementary_groups=((12, 20), (12, 21))))
        self._assert_unavailable(
            lambda: self._resolve(
                real_uids=(501, 502),
                effective_uids=(501, 502),
            )
        )

    def test_malformed_supplementary_group_authority_fails_closed(self) -> None:
        invalid_groups = (
            ((-1,), (-1,)),
            ((True,), (True,)),
            (tuple(range(257)), tuple(range(257))),
        )
        for supplementary_groups in invalid_groups:
            with self.subTest(supplementary_groups=supplementary_groups[:1]):
                self._assert_unavailable(
                    lambda supplementary_groups=supplementary_groups: self._resolve(
                        supplementary_groups=supplementary_groups,
                    )
                )

    def test_facts_are_immutable_repr_redacted_and_process_local(self) -> None:
        raw_principal = "raw-principal:uid=501:gid=20"
        facts = ComputerHostFacts(
            platform_family="macos",
            platform_release="14.6.1",
            platform_build="23G93",
            architecture="arm64",
            host_principal_revision=raw_principal,
        )

        self.assertEqual(repr(facts), "<trusted computer host facts>")
        self.assertNotIn(raw_principal, repr(facts))
        self.assertFalse(hasattr(facts, "__dict__"))
        with self.assertRaises(AttributeError):
            facts._architecture = "x86_64"  # type: ignore[misc]
        for operation in (
            lambda: copy.copy(facts),
            lambda: copy.deepcopy(facts),
            lambda: pickle.dumps(facts),
        ):
            with self.subTest(operation=operation), self.assertRaises(TypeError):
                operation()

    def test_resolution_has_no_environment_or_subprocess_authority(self) -> None:
        forbidden_environment = _ForbiddenEnvironment()
        with (
            patch.object(computer_host.os, "environ", forbidden_environment),
            patch.object(
                computer_host.os,
                "getenv",
                side_effect=AssertionError("environment access is forbidden"),
            ),
            patch.object(
                computer_host.os,
                "getlogin",
                side_effect=AssertionError("login-name authority is forbidden"),
            ),
            patch.dict(sys.modules, {"subprocess": None}),
        ):
            facts = self._resolve()

        self.assertEqual(facts.platform_family, "macos")
        self.assertNotIn("subprocess", vars(computer_host))


if __name__ == "__main__":
    unittest.main()
