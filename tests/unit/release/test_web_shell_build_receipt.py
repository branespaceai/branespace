from __future__ import annotations

import base64
import copy
import unittest

from tools.web_shell.artifact.web_shell_build_receipt import (
    COMMANDS,
    QualifiedBuildReceiptError,
    canonical_json_bytes,
    tarball_inventory_sha256,
    validate_qualified_build_receipt_bytes,
)

_DIGEST = "sha256:" + "1" * 64
_INTEGRITY = "sha512-" + base64.b64encode(b"\x01" * 64).decode("ascii")


class QualifiedWebShellBuildReceiptTests(unittest.TestCase):
    def test_closed_canonical_receipt_accepts_the_frozen_profile(self) -> None:
        value = _receipt()
        raw = canonical_json_bytes(value)

        self.assertEqual(validate_qualified_build_receipt_bytes(raw), value)
        self.assertTrue(raw.endswith(b"\n"))

    def test_command_cache_scope_and_canonical_bytes_are_fail_closed(self) -> None:
        cases: tuple[tuple[str, object], ...] = (
            (
                "command",
                lambda value: value["commands"][-1]["argv"].append("--ambient-option"),
            ),
            (
                "scope",
                lambda value: value["offline_cache"]["records"][0].__setitem__("scope", "ambient"),
            ),
            (
                "inventory",
                lambda value: value["offline_cache"].__setitem__("inventory_sha256", _DIGEST),
            ),
            ("unknown", lambda value: value.__setitem__("ambient", True)),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                value = _receipt()
                mutate(value)
                with self.assertRaises(QualifiedBuildReceiptError):
                    validate_qualified_build_receipt_bytes(canonical_json_bytes(value))

        with self.assertRaisesRegex(QualifiedBuildReceiptError, "canonical JSON"):
            validate_qualified_build_receipt_bytes(canonical_json_bytes(_receipt()).rstrip())


def _receipt() -> dict[str, object]:
    records: list[object] = [
        {
            "integrity": _INTEGRITY,
            "lock_path": "node_modules/fixture",
            "name": "fixture",
            "resolved": "https://registry.npmjs.org/fixture/-/fixture-1.0.0.tgz",
            "scope": "production",
            "sha256": _DIGEST,
            "size": 100,
            "version": "1.0.0",
        }
    ]
    return {
        "commands": copy.deepcopy(COMMANDS),
        "offline_cache": {
            "inventory_sha256": tarball_inventory_sha256(records),
            "protocol": "branespace.npm_cache_tarball_inventory.v1",
            "records": records,
            "tarball_count": 1,
            "total_size": 100,
        },
        "output": {
            "files_count": 2,
            "protocol": "branespace.regular_file_tree.v1",
            "root": "dist",
            "total_size": 200,
            "tree_sha256": _DIGEST,
        },
        "profile_id": "branespace.web_shell.offline_locked_build.v1",
        "schema_id": "branespace.web_shell_qualified_build_receipt.v1",
        "schema_version": 1,
        "source": {
            "commit": "a" * 40,
            "package_json": {
                "path": "shell/web/package.json",
                "sha256": _DIGEST,
                "size": 10,
            },
            "package_lock": {
                "path": "shell/web/package-lock.json",
                "sha256": _DIGEST,
                "size": 20,
            },
            "repository_id": "branespace",
            "root": "shell/web",
        },
        "source_date_epoch": 0,
        "toolchain": {
            "architecture": "arm64",
            "installed_lock_closure_protocol": ("branespace.npm_installed_lock_package_trees.v1"),
            "installed_lock_closure_tree_sha256": _DIGEST,
            "node": {
                "distribution_tree_sha256": _DIGEST,
                "executable_sha256": _DIGEST,
                "implementation": "node",
                "version": "24.6.0",
                "version_output_sha256": _DIGEST,
            },
            "npm": {
                "cli_path": "bin/npm-cli.js",
                "cli_sha256": _DIGEST,
                "implementation": "npm",
                "package_tree_sha256": _DIGEST,
                "version": "11.5.1",
                "version_output_sha256": _DIGEST,
            },
            "platform": "darwin",
            "typescript": _package_tool("node_modules/typescript/bin/tsc", "5.9.2"),
            "vite": _package_tool("node_modules/vite/bin/vite.js", "7.1.3"),
            "vite_plugin_solid": {
                "lock_integrity": _INTEGRITY,
                "package_tree_sha256": _DIGEST,
                "version": "2.11.8",
            },
        },
    }


def _package_tool(entrypoint: str, version: str) -> dict[str, str]:
    return {
        "entrypoint_path": entrypoint,
        "entrypoint_sha256": _DIGEST,
        "lock_integrity": _INTEGRITY,
        "package_tree_sha256": _DIGEST,
        "version": version,
    }


if __name__ == "__main__":
    unittest.main()
