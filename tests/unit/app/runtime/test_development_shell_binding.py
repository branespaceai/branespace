import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.app.runtime.web_shell.development_binding import prepare_development_shell_binding
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import ensure_home


class DevelopmentShellBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = ensure_home(Path(temporary.name) / "home")

    def test_repeated_starts_reuse_one_origin_and_installation(self) -> None:
        first = prepare_development_shell_binding(
            app_home=self.home, shell_url="http://127.0.0.1:5173"
        )
        second = prepare_development_shell_binding(
            app_home=self.home, shell_url="http://127.0.0.1:5173/"
        )
        self.assertEqual(first, second)
        self.assertEqual(first, load_installed_runtime_metadata(self.home))
        self.assertFalse(first.initial_pairing_issued)
        self.assertEqual(first.shell_origin, "http://127.0.0.1:5173")

    def test_different_port_cannot_silently_rebind_the_home(self) -> None:
        original = prepare_development_shell_binding(
            app_home=self.home, shell_url="http://127.0.0.1:5173"
        )
        with self.assertRaisesRegex(InstalledRuntimeMetadataError, "saved origin"):
            prepare_development_shell_binding(app_home=self.home, shell_url="http://127.0.0.1:5174")
        self.assertEqual(original, load_installed_runtime_metadata(self.home))

    def test_noncanonical_or_remote_origin_creates_no_identity(self) -> None:
        for url in (
            "https://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1",
            "http://example.com:5173",
            "http://user@127.0.0.1:5173",
            "http://127.0.0.1:05173",
            "http://127.0.0.1:99999",
        ):
            with self.subTest(url=url), self.assertRaises(InstalledRuntimeMetadataError):
                prepare_development_shell_binding(app_home=self.home, shell_url=url)
            self.assertIsNone(load_installed_runtime_metadata(self.home))
