from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.web_shell.distribution.web_shell_offline_npm import (
    WebShellOfflineNpmError,
    _run,
    run_locked_build,
)


class WebShellOfflineBuildTests(unittest.TestCase):
    def test_only_empty_vite_temporary_directory_is_removed(self) -> None:
        for kind in ("absent", "empty", "nonempty", "symlink"):
            with self.subTest(kind=kind), TemporaryDirectory() as raw:
                root = Path(raw).resolve()
                home = root / "home"
                home.mkdir()
                web = root / "web"
                web.mkdir()
                for name in ("package.json", "package-lock.json"):
                    (web / name).write_bytes(b"{}")
                node = root / "node"
                node.write_text("fixture")
                node.chmod(0o700)
                for name in ("typescript/bin/tsc", "vite/bin/vite.js"):
                    script = web / "node_modules" / name
                    script.parent.mkdir(parents=True)
                    script.write_text("fixture")
                temporary = web / "node_modules/.vite-temp"
                outside = root / "outside"
                outside.mkdir()

                def build_output(
                    arguments,
                    *,
                    web=web,
                    kind=kind,
                    temporary=temporary,
                    outside=outside,
                    **_kwargs,
                ):
                    if arguments[-1] != "build":
                        return
                    (web / "dist").mkdir()
                    if kind == "symlink":
                        temporary.symlink_to(outside, target_is_directory=True)
                    elif kind != "absent":
                        temporary.mkdir()
                        if kind == "nonempty":
                            (temporary / "retained.js").write_text("unsettled")

                with patch(
                    "tools.web_shell.distribution.web_shell_offline_npm._run",
                    side_effect=build_output,
                ):
                    arguments = dict(
                        node_executable=node, web_root=web, private_home=home, source_date_epoch=0
                    )
                    if kind in {"absent", "empty"}:
                        self.assertEqual(run_locked_build(**arguments), web / "dist")
                        self.assertFalse(temporary.exists())
                    else:
                        with self.assertRaisesRegex(WebShellOfflineNpmError, "did not settle"):
                            run_locked_build(**arguments)
                        self.assertTrue(temporary.exists())
                        self.assertTrue(outside.is_dir())


@unittest.skipIf(os.name == "nt", "Offline Shell build runs on a POSIX host")
class OfflineBuildLogTests(unittest.TestCase):
    def test_failed_compiler_retains_both_streams_and_private_child_outputs(self):
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            log = root / "typescript.log"
            arguments = (
                sys.executable,
                "-I",
                "-B",
                "-c",
                "from pathlib import Path;import sys;"
                "Path('marker').write_text('child');"
                "print('compiler stdout');print('compiler stderr',file=sys.stderr);"
                "raise SystemExit(7)",
            )
            with self.assertRaises(WebShellOfflineNpmError):
                _run(
                    arguments,
                    cwd=root,
                    environment={},
                    timeout_seconds=10,
                    label="Compiler fixture",
                    log_path=log,
                )
            self.assertIn(b"compiler stdout", log.read_bytes())
            self.assertIn(b"compiler stderr", log.read_bytes())
            self.assertEqual(stat.S_IMODE((root / "marker").stat().st_mode), 0o600)
            prior = log.read_bytes()
            with self.assertRaises(FileExistsError):
                _run(
                    arguments,
                    cwd=root,
                    environment={},
                    timeout_seconds=10,
                    label="Compiler fixture",
                    log_path=log,
                )
            self.assertEqual(log.read_bytes(), prior)
