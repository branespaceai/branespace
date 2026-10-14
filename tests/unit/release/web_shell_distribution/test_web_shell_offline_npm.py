from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.web_shell.distribution.web_shell_offline_npm import (
    WebShellOfflineNpmError,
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
