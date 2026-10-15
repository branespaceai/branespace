"""Exercise source-bound Cargo text retention through the release command."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tests.unit.release.legal.test_release_legal_generator import _Fixture
from tools.release_legal import ReleaseLegalError, generate_compliance, verify_compliance
from tools.release_legal import generator as module
from tools.release_legal.__main__ import main


class CargoCorpusGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.fixture = _Fixture(self.root)
        self.fixture.build()
        self.corpus = self.fixture.cargo_corpus()
        self.spec = replace(
            self.fixture.spec(self.root / "evidence"),
            strict_public=False,
            core_source_license=None,
            core_source_notice=None,
            core_source_copyright=None,
            core_source_licensing=None,
            cargo_legal_corpus=self.corpus,
        )
        self.enterContext(
            mock.patch("tools.release_legal.locks.QUALIFIED_PIP", self.fixture.coordinates["pip"])
        )
        self.enterContext(
            mock.patch(
                "tools.release_legal.qualification.validate_compatibility_lock_bytes",
                side_effect=json.loads,
            )
        )

    def test_generate_and_verify_retain_the_complete_corpus(self) -> None:
        generated = generate_compliance(self.spec)
        self.assertEqual(verify_compliance(self.spec), generated)
        manifest = json.loads((generated.output / "manifest.json").read_bytes())
        self.assertTrue(manifest["cargo"]["legal_corpus"]["complete"])
        self.assertEqual(manifest["cargo"]["legal_corpus"]["component_count"], 2)
        output_bytes = {path.read_bytes() for path in generated.output.rglob("*") if path.is_file()}
        for path in (self.corpus / "texts").iterdir():
            self.assertIn(path.read_bytes(), output_bytes)
        notice = (generated.output / "THIRD_PARTY_NOTICES").read_text()
        self.assertIn("complete", notice)

    def test_missing_component_refuses_publication(self) -> None:
        path = self.corpus / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["components"].pop()
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ReleaseLegalError, "cover every static component"):
            generate_compliance(self.spec)
        self.assertFalse(self.spec.output.exists())

    def test_verification_refuses_substituted_corpus_bytes(self) -> None:
        generate_compliance(self.spec)
        path = next((self.corpus / "texts").iterdir())
        path.write_bytes(b"Substituted legal terms\n")
        with self.assertRaises(ReleaseLegalError):
            verify_compliance(self.spec)

    def test_added_file_during_render_refuses_publication(self) -> None:
        original = module.render_evidence

        def change(*args, **kwargs):
            rendered = original(*args, **kwargs)
            (self.corpus / "extra.txt").write_bytes(b"unexpected input\n")
            return rendered

        with (
            mock.patch.object(module, "render_evidence", side_effect=change),
            self.assertRaisesRegex(ReleaseLegalError, "corpus changed during generation"),
        ):
            generate_compliance(self.spec)
        self.assertFalse(self.spec.output.exists())

    def test_changed_text_after_staging_discards_unpublished_output(self) -> None:
        original = module.stage_output

        def change(*args, **kwargs):
            staged = original(*args, **kwargs)
            next((self.corpus / "texts").iterdir()).write_bytes(b"changed after staging\n")
            return staged

        with (
            mock.patch.object(module, "stage_output", side_effect=change),
            self.assertRaisesRegex(ReleaseLegalError, "corpus changed during generation"),
        ):
            generate_compliance(self.spec)
        self.assertFalse(self.spec.output.exists())
        self.assertFalse(
            any(path.name.startswith(".release-legal-stage-") for path in self.root.iterdir())
        )

    def test_output_must_not_overlap_corpus(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "outside every frozen input"):
            generate_compliance(replace(self.spec, output=self.corpus / "generated"))
        self.assertFalse((self.corpus / "generated").exists())

    def test_corpus_cannot_alias_another_explicit_input(self) -> None:
        target = next((self.corpus / "texts").iterdir())
        target.unlink()
        os.link(self.fixture.source_notice, target)
        with self.assertRaises(ReleaseLegalError):
            generate_compliance(self.spec)
        self.assertFalse(self.spec.output.exists())

    def test_invalid_corpus_path_type_is_rejected(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "corpus path is invalid"):
            generate_compliance(replace(self.spec, cargo_legal_corpus=str(self.corpus)))

    def test_cli_accepts_and_uses_explicit_corpus(self) -> None:
        args = ["release-legal"]
        for name in (
            "output",
            "core_wheel",
            "core_sdist",
            "compatibility_lock",
            "server_lock",
            "dev_lock",
            "wheelhouse",
            "source_date_epoch",
            "document_namespace",
            "cargo_legal_corpus",
        ):
            args.extend(("--" + name.replace("_", "-"), str(getattr(self.spec, name))))
        stdout = io.StringIO()
        with mock.patch("sys.argv", args), contextlib.redirect_stdout(stdout):
            self.assertEqual(main(), 0)
        self.assertEqual(json.loads(stdout.getvalue())["output"], str(self.spec.output))
        manifest = json.loads((self.spec.output / "manifest.json").read_bytes())
        self.assertEqual(manifest["cargo"]["legal_corpus"]["component_count"], 2)
