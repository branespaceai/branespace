from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class DesktopServiceBoundaryTests(unittest.TestCase):
    def test_shared_application_reads_preserve_private_service_and_replacement_custody(
        self,
    ) -> None:
        desktop = ROOT / "branespace/app/runtime/desktop"
        consumers = set()
        for path in desktop.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.level == 1
                    and (
                        node.module == "inputs"
                        or (
                            node.module is None
                            and any(alias.name == "inputs" for alias in node.names)
                        )
                    )
                ):
                    consumers.add(path.name)
                    if path.name == "replacement.py":
                        self.assertIsNone(node.module)
                        self.assertEqual(
                            [a.asname for a in node.names if a.name == "inputs"], [None]
                        )
        self.assertEqual(
            consumers,
            {
                "application.py",
                "bundles.py",
                "catalog.py",
                "launchd.py",
                "replacement.py",
                "systemd.py",
            },
        )
        # A legacy workspace review may read only the candidate's public signing metadata.
        replacement = ast.parse((desktop / "replacement.py").read_text(encoding="utf-8"))
        references = [
            n for n in ast.walk(replacement) if isinstance(n, ast.Name) and n.id == "inputs"
        ]
        self.assertEqual(len(references), 1)
        verifier = next(
            node
            for node in replacement.body
            if isinstance(node, ast.FunctionDef) and node.name == "_verify_legacy_applications"
        )
        self.assertEqual(
            [
                ast.unparse(node)
                for node in ast.walk(verifier)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.value is references[0]
            ],
            ["inputs.read_bytes(worker / 'Contents/Info.plist')"],
        )
        bundle_tree = ast.parse((desktop / "bundles.py").read_text(encoding="utf-8"))
        # The package participant needs only a root-owned read. Keep shared
        # admission out of personal fingerprint/copy/exchange implementations.
        shared_readers = {
            function.name
            for function in bundle_tree.body
            if isinstance(function, ast.FunctionDef)
            and any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "application_directory"
                for node in ast.walk(function)
            )
        }
        self.assertEqual(shared_readers, {"shared_fingerprint"})

    def test_versioned_runtime_support_preserves_legacy_authority_and_ownership(self) -> None:
        source = (ROOT / "branespace/app/runtime/web_shell/runtime_support.py").read_text(
            encoding="utf-8"
        )
        imports = [
            node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)
        ]
        self.assertFalse(
            any(
                value and (value.startswith("tools") or value.startswith("shell"))
                for value in imports
            )
        )
        shell_source = (ROOT / "shell/runtime/_web_shell_artifact.py").read_text(encoding="utf-8")
        self.assertIn("profile_sha256", shell_source)
        self.assertNotIn("import branespace", shell_source)

    def test_login_startup_has_no_browser_pairing_or_storage_setup_consumer(self) -> None:
        path = ROOT / "branespace/app/runtime/desktop/runner.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertNotIn("webbrowser", imports)
        self.assertNotIn("branespace.app.server.application.storage_setup", imports)
        self.assertIn("trusted_launch_sink=_deny_launch", source)
        self.assertNotIn("setup_launch_sink=", source)
        self.assertIn("selection.require_runtime()", source)

    def test_prepared_tls_defaults_are_explicit_at_every_python_child_boundary(self) -> None:
        for relative in (
            "desktop/tls.py",
            "agent_worker/session.py",
            "computer/process.py",
            "managed/issuer_transport.py",
            "web_shell/processes.py",
        ):
            with self.subTest(relative=relative):
                self.assertIn(
                    "bundled_tls_environment(",
                    (ROOT / "branespace/app/runtime" / relative).read_text(encoding="utf-8"),
                )
        source = (ROOT / "branespace/__main__.py").read_text(encoding="utf-8")
        self.assertLess(source.index("configure_bundled_tls()"), source.index("import main"))
        continuation = (ROOT / "branespace/app/runtime/custody/native_resume.py").read_text(
            encoding="utf-8"
        )
        self.assertLess(
            continuation.index("configure_bundled_tls()"),
            continuation.index("raise SystemExit(main())"),
        )

    def test_local_file_replacement_has_separate_explicit_authority_and_no_storage_owner(
        self,
    ) -> None:
        source = (ROOT / "branespace/app/runtime/desktop/replacement.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("select_core_storage", source)
        self.assertNotIn("launch_web_shell", source)
        self.assertNotIn("write_bytes(paths.selection", source)


if __name__ == "__main__":
    unittest.main()
