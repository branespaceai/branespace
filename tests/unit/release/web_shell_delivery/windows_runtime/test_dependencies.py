"""Real offline Windows dependency installation into the pinned Python base."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from tools.web_shell.distribution.desktop_dependencies import TLS_PROBE
from tools.web_shell.windows.preparation import commands, dependencies, python_runtime, tree, wheels


@unittest.skipUnless(sys.platform == "win32", "Native Windows tree custody")
class NativeTreeTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_hardlink_and_named_stream_refusals_preserve_the_input(self):
        for case in ("stream", "hardlink"):
            root = self.parent / case
            tree.write_tree(root, {"empty": None, "file": b"original"})
            if case == "stream":
                (root / "file:extra").write_bytes(b"unselected")
            else:
                os.link(root / "file", root / "alias")
            with self.subTest(case=case), self.assertRaises((RuntimeError, OSError)):
                tree.read_tree(root, private_children=False)
            self.assertEqual((root / "file").read_bytes(), b"original")

    def test_installer_children_are_captured_as_data_then_recreated_with_private_custody(self):
        root = self.parent / "pip-output"
        tree.write_tree(root, {})
        (root / "package").mkdir()
        (root / "package" / "empty.py").write_bytes(b"")
        (root / "package" / "code.py").write_bytes(b"VALUE = 42\n")
        captured = tree.read_tree(root, private_children=False)
        output = self.parent / "protected"
        tree.write_tree(output, captured)
        self.assertEqual(tree.read_tree(output), captured)
        with self.assertRaises(RuntimeError):
            tree.write_tree(output, captured)


@unittest.skipUnless(
    sys.platform == "win32" and os.environ.get("BRANESPACE_WINDOWS_DEPENDENCY_INPUTS"),
    "Explicit native R&D wheelhouse and official Python ZIP required",
)
class RealCoreDependenciesTests(unittest.TestCase):
    def test_core_provider_imports_tls_and_cli_work_after_relocation(self):
        inputs = Path(os.environ["BRANESPACE_WINDOWS_DEPENDENCY_INPUTS"])
        captured = wheels.capture_wheels(inputs / "wheels", (inputs / "pylock.toml").read_bytes())
        parent = Path(tempfile.mkdtemp(prefix="brane-windows-core-")).resolve()
        output = parent / ("base with a deliberately longer path " + "x" * 40)
        try:
            runtime = python_runtime.prepare_runtime(
                archive=Path(os.environ["BRANESPACE_WINDOWS_PYTHON_ARCHIVE"]),
                output=output,
            )
            packages = dependencies.install_dependencies(
                runtime,
                workspace=output / "dependencies",
                wheels=captured,
                starter_inventory={"plugins": {}},
            )
            trust = dependencies.prepare_tls(runtime, wheels=captured)
            with tree.private_directory(runtime) as directory:
                tree.write_file(
                    directory.api,
                    directory.handle,
                    "desktop-runtime.json",
                    b'{"release_qualified":false}\n',
                )
            before = python_runtime.runtime_inventory(runtime)
            moved = python_runtime.relocate_runtime(
                runtime, output / "relocated application runtime"
            )
            code = r"""
import importlib, json, sys
from pathlib import Path
from branespace.app.runtime.desktop.selection import runtime_path
root = runtime_path(sys.argv[1])
assert runtime_path(sys.prefix) == root, sys.prefix

def inside_runtime(origin):
    return Path(origin).is_absolute() and runtime_path(origin).is_relative_to(root)

stdlib = root / 'Lib' / 'importlib' / '_bootstrap.py'
sibling = root.with_name(root.name + '-sibling') / 'foreign.py'
for prefix in ('', '\\\\?\\'):
    assert inside_runtime(prefix + str(stdlib))
    assert not inside_runtime(prefix + str(sibling))
for name in ('branespace.app.cli.main','fastapi','uvicorn','pydantic','PIL.Image',
             'cryptography.hazmat.bindings._rust','authlib','httpx2','joserfc','tuf',
             'psycopg','oracledb','pymysql','pyodbc'):
    importlib.import_module(name)
for module in tuple(sys.modules.values()):
    origin=getattr(module,'__file__',None)
    if origin and not origin.startswith('<'):
        assert inside_runtime(origin), origin
print(json.dumps({'real_core_and_providers_imported':True,'isolated':bool(sys.flags.isolated)}))
"""
            imports = json.loads(
                commands.run_step(
                    ["\\\\?\\" + str(moved / "python.exe"), "-I", "-B", "-c", code, str(moved)],
                    workspace=output,
                    label="relocated-imports",
                )
            )
            tls = json.loads(
                commands.run_step(
                    ["\\\\?\\" + str(moved / "python.exe"), "-I", "-B", "-c", TLS_PROBE],
                    workspace=output,
                    label="relocated-tls",
                )
            )
            help_text = commands.run_step(
                ["\\\\?\\" + str(moved / "python.exe"), "-I", "-B", "-m", "branespace", "--help"],
                workspace=output,
                label="relocated-cli",
            )
            self.assertIn(b"usage:", help_text.lower())
            self.assertEqual(before, python_runtime.runtime_inventory(moved))
            self.assertEqual(tls["sha256"], trust["sha256"])
            self.assertTrue(imports["isolated"])
            print(
                json.dumps(
                    {
                        "qualified": False,
                        "packages": len(packages),
                        "tls": tls,
                        "imports": imports,
                        "cli_help": True,
                        "relocation_unchanged": True,
                    }
                )
            )
        except BaseException:
            for path in sorted(output.rglob("stderr.log")):
                print(path.parent.name, path.read_bytes()[-8192:].decode("utf-8", errors="replace"))
            print("Retained Windows dependency diagnostics:", output)
            raise
