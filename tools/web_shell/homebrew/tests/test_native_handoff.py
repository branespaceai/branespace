"""Exercise the native package guard as an ordinary macOS user."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS account")
class NativeHandoffTests(unittest.TestCase):
    def test_package_guard_requires_private_holder_and_read_only_image(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = directory / "probe.c"
        source.write_text(
            '#include "update_custody.h"\n'
            "int main(void) { return branespace_validate_package_guard_image() ? 0 : 75; }\n"
        )
        native = Path(__file__).resolve().parents[2] / "native"
        holder = directory / "native"
        holder.mkdir(mode=0o700)
        executable = holder / "BranespacePackageGuard"
        subprocess.run(
            [
                "/usr/bin/clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(native),
                str(source),
                str(native / "update_custody.c"),
                "-o",
                str(executable),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        for parent_mode, image_mode, expected in (
            (0o700, 0o500, 0),
            (0o755, 0o500, 75),
            (0o700, 0o700, 75),
        ):
            with self.subTest(holder=oct(parent_mode), image=oct(image_mode)):
                holder.chmod(parent_mode)
                executable.chmod(image_mode)
                result = subprocess.run([executable], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, expected)
