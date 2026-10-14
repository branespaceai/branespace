"""Native license provenance must remain bound to two exact npm packages."""

from __future__ import annotations

import copy
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.legal.test_web_shell_legal import (
    _MIT,
    _add_package,
    _finish_fixture,
    _fixture_directories,
    _json,
    _write_source,
)
from tools.web_shell.legal import web_shell_legal_canvas as canvas
from tools.web_shell.legal.web_shell_legal import (
    LegalInputError,
    build_legal_bundle,
    validate_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_cache import capture_authenticated_tarball
from tools.web_shell.legal.web_shell_legal_scope import portable_build_target
from tools.web_shell.legal.web_shell_legal_support import digest

_NATIVE = "@napi-rs/canvas-darwin-arm64"
_REPOSITORY = {"type": "git", "url": "git+https://github.com/Brooooooklyn/canvas.git"}


@contextmanager
def _canvas_fixture(
    root: Path,
    *,
    parent_metadata=None,
    native_metadata=None,
    license_bytes=_MIT,
    native_version="1.0.8",
):
    source, cache, modules, dist = _fixture_directories(root)
    parent = _add_package(
        cache,
        modules,
        name="@napi-rs/canvas",
        version="1.0.8",
        license_id="MIT",
        files={"LICENSE": license_bytes},
        optional_dependencies={_NATIVE: native_version},
        package_metadata={"repository": _REPOSITORY, **(parent_metadata or {})},
    )
    native = _add_package(
        cache,
        modules,
        name=_NATIVE,
        version=native_version,
        license_id="MIT",
        optional=True,
        files={"skia.darwin-arm64.node": b"inert native test fixture"},
        package_metadata={"repository": _REPOSITORY, **(native_metadata or {})},
    )
    entries = {canvas.PARENT_PATH: parent["entry"], "node_modules/" + _NATIVE: native["entry"]}
    package, lock = _write_source(
        source, entries, dependencies={"@napi-rs/canvas": "1.0.8"}, dev_dependencies={}
    )
    fixture = _finish_fixture(
        root,
        source,
        cache,
        modules,
        dist,
        package,
        lock,
        {"parent": parent["cache_path"], "native": native["cache_path"]},
    )
    # Only fixture anchors change; normal tarball authentication and exact replay run.
    with (
        patch.object(canvas, "PARENT_INTEGRITY", parent["entry"]["integrity"]),
        patch.object(canvas, "NATIVE_INTEGRITIES", {_NATIVE: native["entry"]["integrity"]}),
        patch.object(canvas, "LICENSE_SHA256", digest(_MIT)),
    ):
        yield fixture, entries


class CanvasLicenseProvenanceTests(unittest.TestCase):
    def _build(self, fixture):
        return build_legal_bundle(
            replace(
                fixture.spec(),
                build_target=portable_build_target(
                    platform="darwin", architecture="arm64", libc=None
                ),
            ),
            _project_legal_policy=fixture.project_policy,
        )

    def test_exact_parent_license_and_provenance_survive_full_bundle_replay(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve()) as (fixture, _),
        ):
            identity = self._build(fixture)
            self.assertEqual(
                validate_legal_bundle(identity.path, **fixture.exact_validation()), identity
            )
            records = _json(identity.path / "manifest.json")["lock_inventory"]["packages"]
            parent, native = records
            self.assertEqual(native["license_texts"], parent["license_texts"])
            self.assertEqual((identity.path / native["license_texts"][0]).read_bytes(), _MIT)
            notice = (identity.path / native["attribution_texts"][0]).read_text()
            self.assertIn(parent["tarball_sha256"], notice)
            self.assertIn(native["tarball_sha256"], notice)
            self.assertIn(canvas.UPSTREAM_LICENSE, notice)
            self.assertFalse((fixture.node_modules / _NATIVE / "LICENSE").exists())

    def test_changed_native_identity_is_not_covered_by_parent_license(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve()) as (fixture, _),
            patch.object(canvas, "NATIVE_INTEGRITIES", {_NATIVE: canvas.PARENT_INTEGRITY}),
            self.assertRaisesRegex(LegalInputError, "exact package"),
        ):
            self._build(fixture)

    def test_parent_must_be_installed_and_match_exact_coordinates(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve()) as (fixture, entries),
        ):
            native = capture_authenticated_tarball(
                fixture.npm_cache,
                integrity=canvas.NATIVE_INTEGRITIES[_NATIVE],
                role="native fixture",
                retain=lambda path: path == "package.json",
            )
            for missing, altered in ((True, False), (False, True)):
                changed = copy.deepcopy(entries)
                if altered:
                    changed[canvas.PARENT_PATH]["version"] = "1.0.9"
                with (
                    self.subTest(missing=missing, altered=altered),
                    self.assertRaisesRegex(LegalInputError, "exact authenticated installed"),
                ):
                    canvas.canvas_license_supplement(
                        _NATIVE,
                        "1.0.8",
                        native,
                        npm_cache=fixture.npm_cache,
                        entries=changed,
                        authenticated_paths=set() if missing else set(entries),
                    )

    def test_source_relationship_and_license_text_cannot_be_substituted(self) -> None:
        for options in (
            {"parent_metadata": {"repository": {"type": "git", "url": "https://invalid.example"}}},
            {"native_metadata": {"repository": {"type": "git", "url": "https://invalid.example"}}},
            {"parent_metadata": {"optionalDependencies": {_NATIVE: "1.0.9"}}},
            {"license_bytes": _MIT + b"\nUnreviewed extra text\n"},
        ):
            with (
                self.subTest(options=options),
                tempfile.TemporaryDirectory() as temporary,
                _canvas_fixture(Path(temporary).resolve(), **options) as (fixture, _),
            ):
                with self.assertRaises(LegalInputError):
                    self._build(fixture)
                self.assertFalse(fixture.output.exists())

    def test_new_version_still_requires_its_own_license_or_reviewed_provenance(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve(), native_version="1.0.9") as (fixture, _),
            self.assertRaisesRegex(LegalInputError, "license text is missing"),
        ):
            self._build(fixture)

    def test_parent_cache_corruption_is_rejected_before_license_inheritance(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve()) as (fixture, _),
        ):
            fixture.cache_files["parent"].write_bytes(b"not the authenticated parent package")
            with self.assertRaises(LegalInputError):
                self._build(fixture)

    def test_serialized_provenance_binds_both_packages_and_original_text(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _canvas_fixture(Path(temporary).resolve()) as (fixture, _),
        ):
            identity = self._build(fixture)
            records = _json(identity.path / "manifest.json")["lock_inventory"]["packages"]
            for slot, field, replacement in (
                (0, "license_texts", []),
                (0, "concluded_license", "MIT AND BSD-3-Clause"),
                (1, "attribution_texts", []),
                (0, "tarball_sha256", "sha256:" + "a" * 64),
                (1, "integrity", canvas.PARENT_INTEGRITY),
            ):
                changed = copy.deepcopy(records)
                changed[slot][field] = replacement
                with self.subTest(field=field), self.assertRaises(LegalInputError):
                    canvas.validate_canvas_provenance(changed)
