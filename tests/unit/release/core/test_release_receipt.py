from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from tools.release_support import receipt as receipt_tool
from tools.release_support.bundle import BundleRepository
from tools.release_support.receipt import _read_annotated_tag_message


class ReleaseTagObjectTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path("/private/tmp")
        self.closeout = BundleRepository("closeout", root / "closeout", "a" * 40)
        self.bundle = root / "requested"
        self.inputs = (root / "bundle", {}, b"lock", b"audit", b"checksums")
        self.repositories = dict(
            ollama_provider_repository=root / "ollama",
            openai_provider_repository=root / "openai",
            public_text_link_filter_repository=root / "public-text-link-filter",
            agentic_engine_repository=root / "engine",
            memory_repository=root / "memory",
            macos_computer_repository=root / "computer",
            spatial_local_lexical_repository=root / "spatial-local-lexical",
        )
        self.coordinates = dict(runtime_pin="d" * 40, closeout=self.closeout, **self.repositories)
        self.requested = call(self.bundle, **self.coordinates)
        self.canonical = call(self.inputs[0], **self.coordinates)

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
        raw = (
            f"object {self.closeout.commit}\nobject {self.closeout.commit}\n"
            "type commit\ntag v0.1.0rc1\ntagger Test <test@example.invalid> 0 +0000\n\n{}"
        ).encode()
        with (
            patch.object(receipt_tool, "_git_text", return_value="b" * 40),
            patch.object(receipt_tool, "_git_bytes", return_value=raw),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "repeats a header"),
        ):
            _read_annotated_tag_message(self.closeout, tag_name="v0.1.0rc1")

    def test_creation_rechecks_all_repositories_after_publication(self) -> None:
        output = Path("/private/tmp/receipt.json")
        with (
            patch.object(receipt_tool, "verify_release_bundle", autospec=True) as verify,
            patch.object(receipt_tool, "_bundle_receipt_inputs", return_value=self.inputs),
            patch.object(
                receipt_tool, "_canonical_absent_receipt_output", return_value=output
            ) as guard,
            patch.object(receipt_tool, "publish_durable_record") as publish,
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "published, but final"),
        ):
            verify.side_effect = (None, None, receipt_tool.ReleaseValidationError("drift"))
            publish.side_effect = lambda *args, **kwargs: self.assertEqual(verify.call_count, 2)
            receipt_tool.create_tag_receipt(
                output, bundle_root=self.bundle, tag_name="v0.1.0", **self.coordinates
            )
        guard.assert_called_once_with(
            output,
            closeout=self.closeout,
            forbidden_roots=(self.inputs[0], *self.repositories.values()),
        )
        publish.assert_called_once()
        self.assertEqual(verify.call_args_list, [self.requested, self.canonical, self.canonical])

    def test_qualified_verifier_rejects_a_concurrently_retargeted_tag(self) -> None:
        first = receipt_tool._TagSnapshot("b" * 40, b"raw-one", b"{}")
        second = receipt_tool._TagSnapshot("c" * 40, b"raw-two", b"{}")
        with (
            patch.object(receipt_tool, "verify_release_bundle", autospec=True) as verify,
            patch.object(receipt_tool, "_bundle_receipt_inputs", return_value=self.inputs),
            patch.object(receipt_tool, "_read_annotated_tag_snapshot", side_effect=(first, second)),
            patch.object(receipt_tool, "validate_release_tag_receipt_bytes", return_value={}),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "tag changed during"),
        ):
            receipt_tool.verify_tag_receipt(self.bundle, tag_name="v0.1.0", **self.coordinates)
        self.assertEqual(verify.call_args_list, [self.requested, self.canonical])

    def test_qualified_verifier_rejects_bundle_input_drift_after_final_gate(self) -> None:
        tag = receipt_tool._TagSnapshot("b" * 40, b"raw", b"{}")
        changed = (*self.inputs[:2], b"changed-lock", *self.inputs[3:])
        with (
            patch.object(receipt_tool, "verify_release_bundle", autospec=True) as verify,
            patch.object(
                receipt_tool, "_bundle_receipt_inputs", side_effect=(self.inputs, changed)
            ),
            patch.object(receipt_tool, "_read_annotated_tag_snapshot", return_value=tag),
            patch.object(receipt_tool, "validate_release_tag_receipt_bytes", return_value={}),
            self.assertRaisesRegex(receipt_tool.ReleaseValidationError, "bundle changed"),
        ):
            receipt_tool.verify_tag_receipt(self.bundle, tag_name="v0.1.0", **self.coordinates)
        self.assertEqual(verify.call_args_list, [self.requested, self.canonical])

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
