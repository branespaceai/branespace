from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
)
from tools.web_shell.accessibility import web_shell_accessibility_probe as probe
from tools.web_shell.accessibility import web_shell_accessibility_probe_cli as probe_cli
from tools.web_shell.accessibility.web_shell_accessibility_probe_sources import (
    ACCESSIBILITY_PROBE_SOURCE_PATHS,
    _source_bundle_sha256,
    accessibility_probe_source_sha256,
)


class AccessibilityProbeSourceBundleTests(unittest.TestCase):
    def test_digest_is_independent_of_input_order(self) -> None:
        sources = tuple(
            (path, f"source:{index}".encode("ascii"))
            for index, path in enumerate(ACCESSIBILITY_PROBE_SOURCE_PATHS)
        )

        self.assertEqual(
            _source_bundle_sha256(sources),
            _source_bundle_sha256(tuple(reversed(sources))),
        )

    def test_digest_rejects_missing_duplicate_extra_and_aliased_paths(self) -> None:
        sources = tuple((path, b"source") for path in ACCESSIBILITY_PROBE_SOURCE_PATHS)
        cases = {
            "missing": sources[:-1],
            "duplicate": (*sources[:-1], sources[0]),
            "extra": (*sources, ("tools/unexpected_probe_source.py", b"source")),
            "alias": (
                *sources[:-1],
                ("tools/./web_shell_accessibility_probe_sources.py", b"source"),
            ),
        }

        for label, candidate in cases.items():
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(CompatibilityLockError, "membership"),
            ):
                _source_bundle_sha256(candidate)

    def test_every_closed_source_changes_the_bundle_digest(self) -> None:
        with tempfile.TemporaryDirectory(prefix="accessibility-probe-sources-") as raw_root:
            root = Path(raw_root).resolve()
            for index, relative_path in enumerate(ACCESSIBILITY_PROBE_SOURCE_PATHS):
                source = root.joinpath(*relative_path.split("/"))
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(f"source:{index}".encode("ascii"))
            baseline = accessibility_probe_source_sha256(root)

            for relative_path in ACCESSIBILITY_PROBE_SOURCE_PATHS:
                source = root.joinpath(*relative_path.split("/"))
                original = source.read_bytes()
                source.write_bytes(original + b":changed")
                try:
                    self.assertNotEqual(accessibility_probe_source_sha256(root), baseline)
                finally:
                    source.write_bytes(original)

    def test_repository_bundle_is_complete_and_canonical(self) -> None:
        digest = accessibility_probe_source_sha256()

        self.assertRegex(digest, r"\Asha256:[0-9a-f]{64}\Z")
        self.assertEqual(
            ACCESSIBILITY_PROBE_SOURCE_PATHS,
            (
                "tools/web_shell_acceptance_phases/spatial_semantics_inventory.py",
                "tools/web_shell_acceptance_phases/spatial_semantics_observer.py",
                "tools/web_shell/accessibility/web_shell_accessibility_probe.py",
                "tools/web_shell/accessibility/web_shell_accessibility_probe_cli.py",
                "tools/web_shell/accessibility/web_shell_accessibility_probe_sources.py",
            ),
        )


class AccessibilityProbeCliSplitTests(unittest.TestCase):
    def test_probe_module_preserves_public_api_and_main_delegation(self) -> None:
        self.assertIs(probe.publish_probe_evidence, probe_cli.publish_probe_evidence)

        with patch.object(probe, "run_probe_cli", return_value=7) as run_cli:
            result = probe.main(("--example",))

        self.assertEqual(result, 7)
        run_cli.assert_called_once_with(
            ("--example",),
            probe_runner=probe.run_probe_from_trusted_url,
            motion_modes=probe.MOTION_MODES,
            maximum_trusted_url_bytes=probe.MAX_TRUSTED_URL_BYTES,
        )

    def test_cli_preserves_canonical_coordinate_and_one_line_url_handoff(self) -> None:
        with tempfile.TemporaryDirectory(prefix="accessibility-probe-cli-") as raw_root:
            root = Path(raw_root).resolve()
            coordinates = root / "coordinates.json"
            output = root / "evidence.json"
            coordinates.write_bytes(canonical_json_bytes({"coordinate": "value"}))
            runner = Mock(return_value=b"probe evidence")
            stdin = SimpleNamespace(
                buffer=io.BytesIO(b"http://127.0.0.1:54321/?session=session#one-use\n")
            )
            stdout = io.StringIO()
            with (
                patch.object(probe_cli.sys, "stdin", stdin),
                patch.object(probe_cli, "publish_probe_evidence") as publish,
                redirect_stdout(stdout),
            ):
                result = probe_cli.run_probe_cli(
                    (
                        "--motion-mode",
                        "ordinary_motion",
                        "--coordinates",
                        str(coordinates),
                        "--output",
                        str(output),
                    ),
                    probe_runner=runner,
                    motion_modes=probe.MOTION_MODES,
                    maximum_trusted_url_bytes=probe.MAX_TRUSTED_URL_BYTES,
                )

        self.assertEqual(result, 0)
        runner.assert_called_once_with(
            trusted_url="http://127.0.0.1:54321/?session=session#one-use",
            coordinates={"coordinate": "value"},
            motion_mode="ordinary_motion",
        )
        publish.assert_called_once_with(output, b"probe evidence")
        self.assertEqual(stdout.getvalue(), "Web Shell accessibility probe evidence written.\n")

    def test_cli_fails_closed_before_probe_for_noncanonical_coordinates(self) -> None:
        with tempfile.TemporaryDirectory(prefix="accessibility-probe-cli-") as raw_root:
            root = Path(raw_root).resolve()
            coordinates = root / "coordinates.json"
            coordinates.write_bytes(b'{"coordinate": "value"}\n')
            runner = Mock()
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                result = probe_cli.run_probe_cli(
                    (
                        "--motion-mode",
                        "ordinary_motion",
                        "--coordinates",
                        str(coordinates),
                        "--output",
                        str(root / "evidence.json"),
                    ),
                    probe_runner=runner,
                    motion_modes=probe.MOTION_MODES,
                    maximum_trusted_url_bytes=probe.MAX_TRUSTED_URL_BYTES,
                )

        self.assertEqual(result, 2)
        runner.assert_not_called()
        self.assertEqual(stderr.getvalue(), "Web Shell accessibility probe failed closed.\n")


if __name__ == "__main__":
    unittest.main()
