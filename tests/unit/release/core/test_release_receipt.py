from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_support import receipt as receipt_tool
from tools.release_support.bundle import BundleRepository
from tools.release_support.receipt import _read_annotated_tag_message


class ReleaseTagObjectTests(unittest.TestCase):
    def test_verbatim_annotated_tag_preserves_canonical_no_lf_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary) / "repository"
            repository.mkdir()
            self._git(repository, "init", "--quiet")
            self._git(repository, "config", "user.name", "Release Test")
            self._git(repository, "config", "user.email", "release@example.invalid")
            (repository / "tracked.txt").write_text("release\n", encoding="utf-8")
            self._git(repository, "add", "tracked.txt")
            self._git(repository, "commit", "--quiet", "-m", "release")
            commit = self._git(repository, "rev-parse", "HEAD").strip()
            receipt = repository / "receipt.json"
            expected = b'{"a":1}'
            receipt.write_bytes(expected)
            self._git(
                repository,
                "tag",
                "--annotate",
                "--cleanup=verbatim",
                "--file",
                str(receipt),
                "v0.1.0rc1",
            )

            found = _read_annotated_tag_message(
                BundleRepository("closeout", repository, commit),
                tag_name="v0.1.0rc1",
            )

            self.assertEqual(found, expected)
            self.assertFalse(found.endswith(b"\n"))

    def test_duplicate_tag_headers_fail_closed(self) -> None:
        closeout = BundleRepository("closeout", Path("/private/tmp/closeout"), "a" * 40)
        raw = (
            f"object {closeout.commit}\nobject {closeout.commit}\n"
            "type commit\ntag v0.1.0rc1\ntagger Test <test@example.invalid> 0 +0000\n\n{}"
        ).encode()
        with (
            patch.object(receipt_tool, "_git_text", return_value="b" * 40),
            patch.object(receipt_tool, "_git_bytes", return_value=raw),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "repeats a header"),
        ):
            _read_annotated_tag_message(closeout, tag_name="v0.1.0rc1")

    def test_qualified_verifier_rejects_a_concurrently_retargeted_tag(self) -> None:
        closeout = BundleRepository("closeout", Path("/private/tmp/closeout"), "a" * 40)
        first = receipt_tool._TagSnapshot("b" * 40, b"raw-one", b"{}")
        second = receipt_tool._TagSnapshot("c" * 40, b"raw-two", b"{}")
        inputs = (
            Path("/private/tmp/bundle"),
            {},
            b"lock",
            b"audit",
            b"checksums",
        )
        with (
            patch.object(receipt_tool, "_verify_qualified"),
            patch.object(receipt_tool, "_bundle_receipt_inputs", return_value=inputs),
            patch.object(
                receipt_tool,
                "_read_annotated_tag_snapshot",
                side_effect=(first, second),
            ),
            patch.object(receipt_tool, "validate_release_tag_receipt_bytes", return_value={}),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "changed during"),
        ):
            receipt_tool.verify_tag_receipt(
                inputs[0],
                runtime_pin="d" * 40,
                closeout=closeout,
                ollama_provider_repository=Path("/private/tmp/ollama"),
                openai_provider_repository=Path("/private/tmp/openai"),
                public_text_link_filter_repository=Path("/private/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/private/tmp/engine"),
                memory_repository=Path("/private/tmp/memory"),
                macos_computer_repository=Path("/private/tmp/computer"),
                spatial_local_lexical_repository=(Path("/private/tmp/spatial-local-lexical")),
                tag_name="v0.1.0",
            )

    def test_qualified_verifier_rejects_bundle_input_drift_after_final_gate(self) -> None:
        closeout = BundleRepository("closeout", Path("/private/tmp/closeout"), "a" * 40)
        tag = receipt_tool._TagSnapshot("b" * 40, b"raw", b"{}")
        initial = (
            Path("/private/tmp/bundle"),
            {},
            b"lock",
            b"audit",
            b"checksums",
        )
        changed = (*initial[:2], b"changed-lock", *initial[3:])
        with (
            patch.object(receipt_tool, "_verify_qualified"),
            patch.object(
                receipt_tool,
                "_bundle_receipt_inputs",
                side_effect=(initial, changed),
            ),
            patch.object(receipt_tool, "_read_annotated_tag_snapshot", return_value=tag),
            patch.object(receipt_tool, "validate_release_tag_receipt_bytes", return_value={}),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "bundle changed"),
        ):
            receipt_tool.verify_tag_receipt(
                initial[0],
                runtime_pin="d" * 40,
                closeout=closeout,
                ollama_provider_repository=Path("/private/tmp/ollama"),
                openai_provider_repository=Path("/private/tmp/openai"),
                public_text_link_filter_repository=Path("/private/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/private/tmp/engine"),
                memory_repository=Path("/private/tmp/memory"),
                macos_computer_repository=Path("/private/tmp/computer"),
                spatial_local_lexical_repository=(Path("/private/tmp/spatial-local-lexical")),
                tag_name="v0.1.0",
            )

    @staticmethod
    def _git(repository: Path, *arguments: str) -> str:
        completed = subprocess.run(
            ("git", "-C", str(repository), "-c", "maintenance.auto=false", *arguments),
            capture_output=True,
            text=True,
            check=True,
        )
        return completed.stdout


if __name__ == "__main__":
    unittest.main()
