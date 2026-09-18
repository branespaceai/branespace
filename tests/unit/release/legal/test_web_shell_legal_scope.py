from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.unit.release.legal.test_web_shell_legal import (
    _APACHE,
    _ES_NOTICE,
    _KHROMA_MIT,
    _PROJECT_COPYRIGHT,
    _PROJECT_LICENSE,
    _PROJECT_LICENSING,
    _PROJECT_NOTICE,
    _V8_BSD3_HEADER,
    _VITE_LITERAL,
    _add_package,
    _base_fixture,
    _bundle_bytes,
    _finish_fixture,
    _fixture_directories,
    _json,
    _missing_text_fixture,
    _scope_fixture,
    _special_digest_policy,
    _special_fixture,
    _stackback_digest_policy,
    _write_source,
)
from tools.web_shell.legal import web_shell_legal_manifest as legal_manifest
from tools.web_shell.legal.web_shell_legal import (
    LegalInputError,
    build_legal_bundle,
    validate_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_inventory import (
    OFL_LICENSE_PATH,
    OFL_LICENSE_SHA256,
    _is_notice_filename,
    text_path,
)
from tools.web_shell.legal.web_shell_legal_support import canonical_json_bytes, digest


class WebShellLegalScopeTests(unittest.TestCase):
    def test_builds_deterministic_full_lock_sbom_notices_and_exact_identity(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            fixture_one = _base_fixture(Path(first).resolve())
            fixture_two = _base_fixture(Path(second).resolve())
            identity_one = build_legal_bundle(
                fixture_one.spec(), _project_legal_policy=fixture_one.project_policy
            )
            identity_two = build_legal_bundle(
                fixture_two.spec(), _project_legal_policy=fixture_two.project_policy
            )

            self.assertEqual(_bundle_bytes(identity_one.path), _bundle_bytes(identity_two.path))
            self.assertEqual(identity_one.source_commit, fixture_one.source_commit)
            self.assertEqual(identity_one.package_json_sha256, digest(fixture_one.package_json))
            self.assertEqual(identity_one.package_lock_sha256, digest(fixture_one.package_lock))
            self.assertEqual(identity_one.project_license_sha256, digest(_PROJECT_LICENSE))
            self.assertEqual(identity_one.project_copyright_sha256, digest(_PROJECT_COPYRIGHT))
            self.assertEqual(identity_one.project_licensing_sha256, digest(_PROJECT_LICENSING))
            self.assertEqual(identity_one.project_notice_sha256, digest(_PROJECT_NOTICE))
            self.assertEqual(identity_one.production_package_count, 2)
            self.assertEqual(identity_one.build_only_package_count, 1)
            self.assertEqual(identity_one.production_and_build_package_count, 1)
            self.assertEqual(identity_one.full_lock_package_count, 3)
            self.assertTrue(identity_one.authenticated_cache)
            self.assertTrue(identity_one.source_inputs_validated)
            self.assertEqual(
                validate_legal_bundle(identity_one.path, **fixture_one.exact_validation()),
                identity_one,
            )

            manifest = _json(identity_one.path / "manifest.json")
            self.assertEqual(manifest["source"]["package_json"]["path"], "shell/web/package.json")
            self.assertEqual(
                manifest["source"]["package_lock"]["path"], "shell/web/package-lock.json"
            )
            self.assertEqual(
                manifest["inputs"]["node_modules"]["schema_id"],
                "branespace.npm_installed_lock_package_trees.v1",
            )
            cache_records = manifest["inputs"]["npm_cache"]["tarballs"]
            expected_cache_keys = {
                "integrity",
                "lock_path",
                "name",
                "resolved",
                "scope",
                "sha256",
                "size",
                "version",
            }
            self.assertEqual(len(cache_records), 3)
            self.assertTrue(all(set(record) == expected_cache_keys for record in cache_records))
            self.assertFalse(any("cache_path" in record for record in cache_records))
            lock_packages = manifest["lock_inventory"]["packages"]
            self.assertEqual(
                [(package["name"], package["scope"]) for package in lock_packages],
                [
                    ("alpha", "production"),
                    ("builder", "build_only"),
                    ("shared", "production_and_build"),
                ],
            )

            sbom = _json(identity_one.path / "sbom.spdx.json")
            self.assertEqual(sbom["spdxVersion"], "SPDX-2.3")
            self.assertEqual(len(sbom["packages"]), 4)
            self.assertEqual(sbom["packages"][0]["licenseDeclared"], "AGPL-3.0-only")
            self.assertEqual(sbom["packages"][0]["licenseConcluded"], "AGPL-3.0-only")
            for package in sbom["packages"][1:]:
                self.assertNotIn("packageFileName", package)
                checksum = package["checksums"][0]["checksumValue"]
                self.assertRegex(checksum, r"\A[0-9a-f]{128}\Z")
                self.assertIn("Authenticated npm tarball sha256:", package["sourceInfo"])
            relationship_types = {
                relationship["relationshipType"] for relationship in sbom["relationships"]
            }
            self.assertIn("BUILD_DEPENDENCY_OF", relationship_types)
            self.assertIn("RUNTIME_DEPENDENCY_OF", relationship_types)
            notice = (identity_one.path / "THIRD_PARTY_NOTICES.txt").read_text()
            self.assertIn("builder 3.0.0", notice)
            self.assertIn("Branespace Core/Python dependencies", notice)
            self.assertEqual(
                (identity_one.path / "project/LICENSE.txt").read_bytes(), _PROJECT_LICENSE
            )
            self.assertEqual(
                (identity_one.path / "project/COPYRIGHT.txt").read_bytes(), _PROJECT_COPYRIGHT
            )
            self.assertEqual(
                (identity_one.path / "project/LICENSING.md").read_bytes(), _PROJECT_LICENSING
            )
            self.assertEqual(
                (identity_one.path / "project/NOTICE.txt").read_bytes(), _PROJECT_NOTICE
            )
            basic = validate_legal_bundle(
                identity_one.path, _project_legal_policy=fixture_one.project_policy
            )
            self.assertFalse(basic.authenticated_cache)
            self.assertFalse(basic.source_inputs_validated)

    def test_scope_aware_lock_materialization_is_closed_and_target_bound(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _scope_fixture(Path(temporary).resolve())
            identity = build_legal_bundle(
                fixture.spec(), _project_legal_policy=fixture.project_policy
            )
            self.assertEqual(identity.full_lock_package_count, 4)
            self.assertEqual(identity.authenticated_installed_package_count, 2)
            self.assertEqual(identity.lock_only_excluded_optional_package_count, 2)
            self.assertEqual(identity.node_version, "24.16.0")
            self.assertEqual(identity.npm_version, "11.13.0")
            self.assertEqual((identity.platform, identity.architecture), ("darwin", "arm64"))
            self.assertEqual(
                validate_legal_bundle(identity.path, **fixture.exact_validation()), identity
            )

            manifest = _json(identity.path / "manifest.json")
            coordinates = manifest["lock_inventory"]["coordinates"]
            self.assertEqual(len(coordinates), 4)
            classifications = {
                coordinate["name"]: coordinate["classification"] for coordinate in coordinates
            }
            self.assertEqual(
                classifications,
                {
                    "alpha": "authenticated_installed",
                    "builder": "authenticated_installed",
                    "platform-binary": "lock_only_excluded_optional",
                    "wasm-helper": "lock_only_excluded_optional",
                },
            )
            helper = next(item for item in coordinates if item["name"] == "wasm-helper")
            self.assertTrue(helper["target_compatible"])
            self.assertEqual(helper["exclusion_roots"], ["node_modules/platform-binary"])
            self.assertEqual(len(manifest["inputs"]["npm_cache"]["tarballs"]), 2)
            self.assertEqual(len(manifest["inputs"]["node_modules"]["packages"]), 2)
            sbom = _json(identity.path / "sbom.spdx.json")
            self.assertEqual(
                [item["name"] for item in sbom["packages"]],
                ["@branespace/shell-web", "alpha", "builder"],
            )
            notices = (identity.path / "THIRD_PARTY_NOTICES.txt").read_text()
            self.assertIn("Canonical lock coordinates: 4", notices)
            self.assertIn("Lock-only excluded optional coordinates: 2", notices)

            manifest["inputs"]["build_target"]["node_version"] = "24.16.1"
            (identity.path / "manifest.json").write_bytes(canonical_json_bytes(manifest))
            with self.assertRaisesRegex(LegalInputError, "build target"):
                validate_legal_bundle(identity.path, _project_legal_policy=fixture.project_policy)

    def test_scope_aware_materialization_rejects_unsafe_optional_drift(self) -> None:
        cases = (
            ("host-applicable", {"compatible_direct": True}),
            ("host-applicable", {"shared_active": True}),
            ("incompatible", {"install_incompatible": True}),
            ("not optional build-only", {"optional_direct": False}),
        )
        for message, options in cases:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as temporary:
                fixture = _scope_fixture(Path(temporary).resolve(), **options)
                with self.assertRaisesRegex(LegalInputError, message):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
                self.assertFalse(fixture.output.exists())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _scope_fixture(Path(temporary).resolve())
            fixture.cache_files["builder"].unlink()
            with self.assertRaisesRegex(LegalInputError, "absent or unsafe"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _scope_fixture(Path(temporary).resolve())
            extra = fixture.node_modules / "unlocked"
            extra.mkdir()
            (extra / "package.json").write_bytes(b"{}")
            with self.assertRaisesRegex(LegalInputError, "outside the exact lock"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)

    def test_build_only_missing_text_requires_no_bounded_dist_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _missing_text_fixture(Path(temporary).resolve())
            with _stackback_digest_policy():
                identity = build_legal_bundle(
                    fixture.spec(), _project_legal_policy=fixture.project_policy
                )
            manifest = _json(identity.path / "manifest.json")
            packages = {
                package["name"]: package for package in manifest["lock_inventory"]["packages"]
            }
            for name in ("stackback", "vite-plugin-solid"):
                self.assertEqual(packages[name]["scope"], "build_only")
                self.assertFalse(packages[name]["redistributed"])
                self.assertEqual(packages[name]["redistribution_evidence"], [])
                self.assertEqual(packages[name]["license_texts"], [])
                self.assertEqual(packages[name]["declared_license"], "MIT")
                self.assertEqual(packages[name]["concluded_license"], "MIT")
            self.assertIn(
                "not semantic or cryptographic proof",
                manifest["inputs"]["redistribution_scan"]["limitation"],
            )
            sbom = _json(identity.path / "sbom.spdx.json")
            spdx = {package["name"]: package for package in sbom["packages"]}
            self.assertEqual(spdx["stackback"]["licenseDeclared"], "MIT")
            self.assertIn("Authenticated npm tarball", spdx["vite-plugin-solid"]["sourceInfo"])
            self.assertIn("No full text retained", spdx["stackback"]["licenseComments"])

        leak_cases = (
            b"window.fixture = 'vite-plugin-solid';\n",
            b"window.fixture = '" + _VITE_LITERAL + b"';\n",
        )
        for leaked in leak_cases:
            with self.subTest(leaked=leaked[:32]), tempfile.TemporaryDirectory() as temporary:
                fixture = _missing_text_fixture(Path(temporary).resolve())
                (fixture.dist / "assets/leaked.js").write_bytes(leaked)
                with (
                    _stackback_digest_policy(),
                    self.assertRaisesRegex(LegalInputError, "missing or ambiguous"),
                ):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _missing_text_fixture(
                Path(temporary).resolve(), include_stackback_license=True
            )
            (fixture.dist / "assets/v8-license.js").write_bytes(_V8_BSD3_HEADER)
            with _stackback_digest_policy():
                identity = build_legal_bundle(
                    fixture.spec(), _project_legal_policy=fixture.project_policy
                )
            stackback = next(
                package
                for package in _json(identity.path / "manifest.json")["lock_inventory"]["packages"]
                if package["name"] == "stackback"
            )
            self.assertTrue(stackback["redistributed"])
            self.assertEqual(stackback["concluded_license"], "MIT AND BSD-3-Clause")
            self.assertIn(text_path(_V8_BSD3_HEADER), stackback["attribution_texts"])
            self.assertEqual(
                (identity.path / text_path(_V8_BSD3_HEADER)).read_bytes(), _V8_BSD3_HEADER
            )

    def test_special_policy_keeps_exact_katex_ofl_and_notice_attribution_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, katex_attributions = _special_fixture(Path(temporary).resolve())
            with _special_digest_policy():
                identity = build_legal_bundle(
                    fixture.spec(), _project_legal_policy=fixture.project_policy
                )

            manifest = _json(identity.path / "manifest.json")
            packages = {
                package["name"]: package for package in manifest["lock_inventory"]["packages"]
            }
            self.assertEqual(packages["dompurify"]["concluded_license"], "Apache-2.0")
            self.assertEqual(packages["khroma"]["declared_license"], "NOASSERTION")
            self.assertEqual(packages["khroma"]["concluded_license"], "MIT")
            self.assertEqual(packages["katex"]["concluded_license"], "MIT AND OFL-1.1")
            self.assertIn(
                text_path(OFL_LICENSE_PATH.read_bytes()), packages["katex"]["license_texts"]
            )
            self.assertEqual(packages["es-toolkit"]["notice_texts"], [text_path(_ES_NOTICE)])
            self.assertEqual(digest(OFL_LICENSE_PATH.read_bytes()), OFL_LICENSE_SHA256)
            for contents in katex_attributions:
                reference = text_path(contents)
                self.assertIn(reference, packages["katex"]["attribution_texts"])
                self.assertEqual((identity.path / reference).read_bytes(), contents)
            notice = (identity.path / "THIRD_PARTY_NOTICES.txt").read_text()
            self.assertIn("Copyright/font attribution evidence", notice)
            for reference in packages["katex"]["attribution_texts"]:
                self.assertIn(reference, notice)
            payloads = set(_bundle_bytes(identity.path).values())
            self.assertIn(_APACHE, payloads)
            self.assertIn(_KHROMA_MIT, payloads)
            self.assertIn(_ES_NOTICE, payloads)
            self.assertIn(OFL_LICENSE_PATH.read_bytes(), payloads)

    def test_special_policy_rejects_incomplete_katex_and_es_toolkit_coverage(self) -> None:
        cases = (
            ("KaTeX OFL attribution evidence", {"omit_katex": "src/fonts/xbbold.mf"}),
            ("es-toolkit NOTICE coverage", {"omit_es_notice": True}),
        )
        for message, options in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                fixture, _ = _special_fixture(Path(temporary).resolve(), **options)
                with _special_digest_policy(), self.assertRaisesRegex(LegalInputError, message):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
                self.assertFalse(fixture.output.exists())

    def test_typescript_third_party_notice_is_retained_without_near_name_or_path_drift(
        self,
    ) -> None:
        accepted = (
            "ThirdPartyNoticeText.txt",
            "THIRD_PARTY_NOTICES.md",
            "third-party-notice.txt",
        )
        rejected = (
            "ThirdPartyNoticeText.txt.bak",
            "my-third-party-notices.txt",
            "ThirdPartyLicenseText.txt",
        )
        self.assertTrue(all(_is_notice_filename(name) for name in accepted))
        self.assertFalse(any(_is_notice_filename(name) for name in rejected))

        third_party_notice = b"TypeScript authenticated third-party attribution notice\n"
        near_name = b"must not be classified from a backup-like suffix\n"
        nested_notice = b"must not escape the root legal-file policy\n"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source, npm_cache, node_modules, dist = _fixture_directories(root)
            typescript = _add_package(
                npm_cache,
                node_modules,
                name="typescript",
                version="6.0.3",
                license_id="Apache-2.0",
                files={
                    "LICENSE.txt": _APACHE,
                    "ThirdPartyNoticeText.txt": third_party_notice,
                    "ThirdPartyNoticeText.txt.bak": near_name,
                    "nested/ThirdPartyNoticeText.txt": nested_notice,
                },
                dev=True,
            )
            package_json, package_lock = _write_source(
                source,
                {"node_modules/typescript": typescript["entry"]},
                dependencies={},
                dev_dependencies={"typescript": "6.0.3"},
            )
            (dist / "assets/app.js").write_bytes(b"window.compiler = 'typescript';\n")
            fixture = _finish_fixture(
                root,
                source,
                npm_cache,
                node_modules,
                dist,
                package_json,
                package_lock,
                {"typescript": typescript["cache_path"]},
            )

            identity = build_legal_bundle(
                fixture.spec(), _project_legal_policy=fixture.project_policy
            )
            package = _json(identity.path / "manifest.json")["lock_inventory"]["packages"][0]
            reference = text_path(third_party_notice)
            self.assertTrue(package["redistributed"])
            self.assertEqual(package["notice_texts"], [reference])
            self.assertEqual((identity.path / reference).read_bytes(), third_party_notice)
            notices = (identity.path / "THIRD_PARTY_NOTICES.txt").read_text()
            self.assertIn(reference, notices)
            self.assertNotIn(near_name, _bundle_bytes(identity.path).values())
            self.assertNotIn(nested_notice, _bundle_bytes(identity.path).values())

    def test_validator_requires_full_exact_inputs_and_rejects_self_consistent_tampering(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve())
            identity = build_legal_bundle(
                fixture.spec(), _project_legal_policy=fixture.project_policy
            )
            wrong = "sha256:" + "0" * 64
            with self.assertRaisesRegex(LegalInputError, "package-lock correlation"):
                validate_legal_bundle(
                    identity.path,
                    expected_package_lock_sha256=wrong,
                    _project_legal_policy=fixture.project_policy,
                )
            with self.assertRaisesRegex(LegalInputError, "full legal correlation"):
                validate_legal_bundle(
                    identity.path,
                    expected_package_json=fixture.package_json,
                    _project_legal_policy=fixture.project_policy,
                )

            manifest_path = identity.path / "manifest.json"
            manifest = _json(manifest_path)
            cache = manifest["inputs"]["npm_cache"]
            cache["tarballs"][0]["size"] += 1
            cache["tree_sha256"] = legal_manifest.record_set_digest(
                legal_manifest.CACHE_INVENTORY_SCHEMA_ID, cache["tarballs"]
            )
            manifest_path.write_bytes(canonical_json_bytes(manifest))
            structural = validate_legal_bundle(
                identity.path, _project_legal_policy=fixture.project_policy
            )
            self.assertFalse(structural.source_inputs_validated)
            with self.assertRaisesRegex(LegalInputError, "does not bind its exact source inputs"):
                validate_legal_bundle(identity.path, **fixture.exact_validation())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve())
            identity = build_legal_bundle(
                fixture.spec(), _project_legal_policy=fixture.project_policy
            )
            (identity.path / "unknown.txt").write_bytes(b"unexpected")
            with self.assertRaisesRegex(LegalInputError, "inventory is not closed"):
                validate_legal_bundle(identity.path, _project_legal_policy=fixture.project_policy)
