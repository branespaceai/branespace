from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tools.core_release import release
from tools.release_legal import (
    ComplianceSpec,
    ReleaseLegalError,
    generate_compliance,
    verify_compliance,
)
from tools.release_legal.cargo import inspect_cargo_legal_corpus, inspect_pydantic_core_sbom
from tools.release_legal.custody import capture_tree
from tools.release_legal.legal_policy import (
    CoreLegalAnchor,
)
from tools.release_legal.licenses import select_license
from tools.release_legal.model import LockCoordinate
from tools.release_legal.render import _legal_tree
from tools.release_support.identity import CORE_VERSION

RUNTIME_NAMES = (
    "annotated-doc",
    "annotated-types",
    "anyio",
    "click",
    "fastapi",
    "h11",
    "idna",
    "pydantic",
    "pydantic-core",
    "starlette",
    "typing-extensions",
    "typing-inspection",
    "uvicorn",
)
BUILD_NAMES = (
    "build",
    "certifi",
    "httpcore",
    "httpcore2",
    "httpx",
    "httpx2",
    "packaging",
    "pyproject-hooks",
    "ruff",
    "setuptools",
    "truststore",
)
CORE_SOURCE_COMMIT = "a" * 40
CORE_PROJECT_LICENSE = "AGPL-3.0-only"
CORE_LICENSE = b"Fixture owner-approved AGPL-3.0-only license text\nCopyright Fixture Authors\n"
CORE_NOTICE = b"Branespace fixture owner-approved notice\nCopyright Fixture Authors\n"
CORE_COPYRIGHT = b"Copyright (C) Fixture Authors\n"
CORE_LICENSING = b"Fixture project licensing and commercial-license information.\n"
CORE_REQUIREMENTS = (
    'build<1.6.0,>=1.5.0; extra == "dev"',
    'fastapi<0.137.0,>=0.136.3; extra == "dev"',
    'httpx<0.29.0,>=0.28.1; extra == "dev"',
    'httpx2<2.4.0,>=2.3.0; extra == "dev"',
    'pydantic<2.14.0,>=2.13.4; extra == "dev"',
    'ruff<0.16.0,>=0.15.16; extra == "dev"',
    'setuptools<84.0.0,>=83.0.0; extra == "dev"',
    'starlette<1.3.0,>=1.2.1; extra == "dev"',
    'uvicorn<0.50.0,>=0.49.0; extra == "dev"',
    'fastapi<0.137.0,>=0.136.3; extra == "server"',
    'pydantic<2.14.0,>=2.13.4; extra == "server"',
    'starlette<1.3.0,>=1.2.1; extra == "server"',
    'uvicorn<0.50.0,>=0.49.0; extra == "server"',
)


class ReleaseLegalGeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.fixture = _Fixture(self.root)
        self.fixture.build()
        self.pip_patch = mock.patch(
            "tools.release_legal.locks.QUALIFIED_PIP",
            self.fixture.coordinates["pip"],
        )
        self.compatibility_patch = mock.patch(
            "tools.release_legal.qualification.validate_compatibility_lock_bytes",
            side_effect=lambda contents: json.loads(contents),
        )
        self.legal_anchor_patch = mock.patch(
            "tools.release_legal.legal_policy.APPROVED_CORE_LEGAL_ANCHOR",
            CoreLegalAnchor(
                license_sha256=hashlib.sha256(CORE_LICENSE).hexdigest(),
                notice_sha256=hashlib.sha256(CORE_NOTICE).hexdigest(),
                copyright_sha256=hashlib.sha256(CORE_COPYRIGHT).hexdigest(),
                licensing_sha256=hashlib.sha256(CORE_LICENSING).hexdigest(),
                declared_license=CORE_PROJECT_LICENSE,
                selected_license=CORE_PROJECT_LICENSE,
            ),
        )
        self.pip_patch.start()
        self.compatibility_patch.start()
        self.legal_anchor_patch.start()

    def tearDown(self) -> None:
        self.legal_anchor_patch.stop()
        self.compatibility_patch.stop()
        self.pip_patch.stop()
        self.temporary.cleanup()

    def test_strict_public_fails_without_owner_approved_core_license(self) -> None:
        with (
            mock.patch(
                "tools.release_legal.legal_policy.APPROVED_CORE_LEGAL_ANCHOR",
                CoreLegalAnchor(
                    license_sha256=None,
                    notice_sha256=hashlib.sha256(CORE_NOTICE).hexdigest(),
                ),
            ),
            self.assertRaisesRegex(ReleaseLegalError, "LICENSE exact bytes are unavailable"),
        ):
            generate_compliance(self.fixture.spec(self.root / "out"))
        self.assertFalse((self.root / "out").exists())

    def test_generates_deterministic_strict_public_external_dependency_evidence(self) -> None:
        first = generate_compliance(self.fixture.spec(self.root / "first"))
        second = generate_compliance(self.fixture.spec(self.root / "second"))

        self.assertEqual(_tree(first.output), _tree(second.output))
        self.assertEqual(first.manifest_sha256, second.manifest_sha256)
        manifest = json.loads((first.output / "manifest.json").read_bytes())
        spdx = json.loads((first.output / "core.spdx.json").read_bytes())
        notices = (first.output / "THIRD_PARTY_NOTICES").read_text()
        self.assertEqual(len(manifest["scopes"]["runtime"]), 13)

        self.assertEqual(len(manifest["scopes"]["build_only"]), 12)
        self.assertFalse(manifest["distribution"]["wheelhouse_redistributed"])
        self.assertIsNone(manifest["cargo"]["legal_corpus"])
        self.assertEqual(manifest["cargo"]["static_component_count"], 2)
        self.assertEqual(
            manifest["qualification"]["compatibility_lock_sha256"],
            hashlib.sha256(self.fixture.compatibility_lock.read_bytes()).hexdigest(),
        )
        self.assertEqual(
            manifest["qualification"]["public_core_legal"],
            {
                "copyright_sha256": hashlib.sha256(CORE_COPYRIGHT).hexdigest(),
                "license_sha256": hashlib.sha256(CORE_LICENSE).hexdigest(),
                "licensing_sha256": hashlib.sha256(CORE_LICENSING).hexdigest(),
                "notice_sha256": hashlib.sha256(CORE_NOTICE).hexdigest(),
                "source_commit": CORE_SOURCE_COMMIT,
            },
        )
        project_legal_records = {
            record["sha256"]: record["kinds"]
            for record in manifest["legal_texts"]["files"]
            if any(origin["scope"] == "core" for origin in record["origins"])
        }
        self.assertEqual(
            project_legal_records,
            {
                hashlib.sha256(CORE_LICENSE).hexdigest(): ["license"],
                hashlib.sha256(CORE_NOTICE).hexdigest(): ["notice"],
                hashlib.sha256(CORE_COPYRIGHT).hexdigest(): ["copyright"],
                hashlib.sha256(CORE_LICENSING).hexdigest(): ["license"],
            },
        )
        core_packages = [item for item in spdx["packages"] if item["name"] == "branespace"]
        self.assertEqual(len(core_packages), 2)
        self.assertTrue(
            all(item["licenseConcluded"] == CORE_PROJECT_LICENSE for item in core_packages)
        )
        self.assertEqual(spdx["spdxVersion"], "SPDX-2.3")
        self.assertEqual(len(spdx["packages"]), 29)
        cargo = {
            item["name"]: item for item in spdx["packages"] if item["name"].startswith("crate-")
        }
        self.assertEqual(cargo["crate-alpha"]["licenseConcluded"], "MIT")
        self.assertEqual(cargo["crate-unicode"]["licenseConcluded"], "MIT AND Unicode-DFS-2016")
        self.assertIn("recorded as external provenance, not redistributed", notices)
        self.assertIn("does not cover CPython, Node, browsers", notices)
        self.assertNotIn(str(self.root), (first.output / "manifest.json").read_text())

    def test_independent_verifier_recomputes_the_exact_public_evidence_identity(self) -> None:
        generated = generate_compliance(self.fixture.spec(self.root / "out"))

        verified = verify_compliance(self.fixture.spec(generated.output))

        self.assertEqual(verified, generated)

    def test_independent_verifier_rejects_changed_or_extra_output_bytes(self) -> None:
        output = generate_compliance(self.fixture.spec(self.root / "out")).output
        notices = output / "THIRD_PARTY_NOTICES"
        original_notices = notices.read_bytes()
        notices.write_bytes(original_notices + b"changed\n")
        os.chmod(notices, 0o600)
        with self.assertRaisesRegex(ReleaseLegalError, "differs from the exact release inputs"):
            verify_compliance(self.fixture.spec(output))

        notices.write_bytes(original_notices)
        os.chmod(notices, 0o600)
        extra = output / "unbound.txt"
        extra.write_bytes(b"unbound\n")
        os.chmod(extra, 0o600)
        with self.assertRaisesRegex(ReleaseLegalError, "differs from the exact release inputs"):
            verify_compliance(self.fixture.spec(output))

    def test_authoritative_cli_generates_then_independently_verifies_exact_identity(self) -> None:
        output = self.root / "cli-legal"
        common = (
            "--compatibility-lock",
            str(self.fixture.compatibility_lock),
            "--artifact-dir",
            str(self.root),
            "--dependency-wheelhouse",
            str(self.fixture.wheelhouse),
            "--document-namespace",
            "https://example.invalid/spdx/branespace/fixture",
        )
        with (
            mock.patch.object(release, "SERVER_LOCK", self.fixture.server_lock),
            mock.patch.object(release, "DEV_LOCK", self.fixture.dev_lock),
            mock.patch.object(release, "SOURCE_DATE_EPOCH", 1_800_000_000),
            mock.patch.object(release, "_REPOSITORY_ROOT", self.root),
            mock.patch("sys.stdout", new_callable=io.StringIO) as created_stdout,
        ):
            self.assertEqual(
                release.main(("create-core-legal", *common, "--output-dir", str(output))),
                0,
            )
        created_identity = json.loads(created_stdout.getvalue())
        manifest = json.loads((output / "manifest.json").read_bytes())
        self.assertEqual(manifest["profile"], "strict_public")
        self.assertFalse(manifest["distribution"]["wheelhouse_redistributed"])
        self.assertEqual(created_identity["output"], str(output))
        for field, filename in (
            ("manifest_sha256", "manifest.json"),
            ("spdx_sha256", "core.spdx.json"),
            ("notices_sha256", "THIRD_PARTY_NOTICES"),
        ):
            self.assertEqual(
                created_identity[field],
                hashlib.sha256((output / filename).read_bytes()).hexdigest(),
            )
        self.assertEqual(
            created_identity["legal_tree_sha256"], manifest["legal_texts"]["tree_sha256"]
        )
        with (
            mock.patch.object(release, "SERVER_LOCK", self.fixture.server_lock),
            mock.patch.object(release, "DEV_LOCK", self.fixture.dev_lock),
            mock.patch.object(release, "SOURCE_DATE_EPOCH", 1_800_000_000),
            mock.patch.object(release, "_REPOSITORY_ROOT", self.root),
            mock.patch("sys.stdout", new_callable=io.StringIO) as verified_stdout,
        ):
            self.assertEqual(release.main(("verify-core-legal", *common, str(output))), 0)
        self.assertEqual(json.loads(verified_stdout.getvalue()), created_identity)

    def test_authoritative_cli_maps_fail_closed_policy_errors_to_release_errors(self) -> None:
        with (
            mock.patch.object(
                release,
                "generate_compliance",
                side_effect=ReleaseLegalError("owner-approved Core NOTICE is unavailable"),
            ),
            mock.patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            result = release.main(
                (
                    "create-core-legal",
                    "--compatibility-lock",
                    str(self.fixture.compatibility_lock),
                    "--artifact-dir",
                    str(self.root),
                    "--dependency-wheelhouse",
                    str(self.fixture.wheelhouse),
                    "--document-namespace",
                    "https://example.invalid/spdx/branespace/fixture",
                    "--output-dir",
                    str(self.root / "cli-legal"),
                )
            )

        self.assertEqual(result, 2)
        self.assertIn("owner-approved Core NOTICE is unavailable", stderr.getvalue())

    def test_wheelhouse_redistribution_is_explicitly_unsupported(self) -> None:
        spec = replace(
            self.fixture.spec(self.root / "out"),
            redistribute_wheelhouse=True,
        )
        with self.assertRaisesRegex(ReleaseLegalError, "redistribution is unsupported"):
            generate_compliance(spec)
        self.assertFalse(spec.output.exists())

    def test_build_only_embedded_sbom_is_hash_bound_without_static_expansion(self) -> None:
        identity = generate_compliance(self.fixture.spec(self.root / "out"))

        provenance = sorted(path.name for path in (identity.output / "provenance").iterdir())
        self.assertEqual(provenance, ["pydantic-core.cyclonedx.json"])

    def test_strict_public_fails_without_owner_approved_core_notice(self) -> None:
        with (
            mock.patch(
                "tools.release_legal.legal_policy.APPROVED_CORE_LEGAL_ANCHOR",
                CoreLegalAnchor(
                    license_sha256=hashlib.sha256(CORE_LICENSE).hexdigest(),
                    notice_sha256=None,
                ),
            ),
            self.assertRaisesRegex(ReleaseLegalError, "NOTICE exact bytes are unavailable"),
        ):
            generate_compliance(self.fixture.spec(self.root / "out"))
        self.assertFalse((self.root / "out").exists())

    def test_rejects_core_source_legal_bytes_that_differ_from_owner_anchor(self) -> None:
        self.fixture.source_license.write_bytes(b"fabricated Apache label\n")
        os.chmod(self.fixture.source_license, 0o600)
        with self.assertRaisesRegex(ReleaseLegalError, "owner-approved exact bytes"):
            generate_compliance(self.fixture.spec(self.root / "out"))

    def test_rejects_changed_source_licensing_document(self) -> None:
        self.fixture.source_licensing.write_bytes(CORE_LICENSING + b"changed\n")
        os.chmod(self.fixture.source_licensing, 0o600)
        with self.assertRaisesRegex(ReleaseLegalError, "owner-approved exact bytes"):
            generate_compliance(self.fixture.spec(self.root / "out"))

    def test_rejects_unrelated_replacement_hidden_behind_valid_lock_shape(self) -> None:
        self.fixture.replace_qualified_coordinate_with_unrelated()
        with self.assertRaisesRegex(ReleaseLegalError, "qualified compatibility lock"):
            generate_compliance(self.fixture.spec(self.root / "out"))

    def test_rejects_unowned_core_sbom(self) -> None:
        self.fixture._write_core_wheel(sbom=self.fixture._cargo_sbom())
        self.fixture._write_compatibility_lock()
        with self.assertRaisesRegex(ReleaseLegalError, "unowned embedded dependency SBOM"):
            generate_compliance(self.fixture.spec(self.root / "out"))
        self.assertFalse((self.root / "out").exists())

    def test_rejects_incomplete_core_direct_requirement_contract(self) -> None:
        self.fixture._write_core_wheel(requirements=CORE_REQUIREMENTS[:-1])
        self.fixture._write_compatibility_lock()
        with self.assertRaisesRegex(ReleaseLegalError, "optional/direct dependency metadata"):
            generate_compliance(self.fixture.spec(self.root / "out"))

    def test_private_stage_is_removed_when_final_revalidation_fails(self) -> None:
        from tools.release_legal import generator

        original = generator._revalidate_inputs

        for name, failure in (
            ("ordinary", ReleaseLegalError("injected final revalidation failure")),
            ("interrupt", KeyboardInterrupt()),
        ):
            with self.subTest(name=name):
                calls = 0

                def fail_second(_failure=failure, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        raise _failure
                    return original(**kwargs)

                output = self.root / f"{name}-out"
                with (
                    mock.patch(
                        "tools.release_legal.generator._revalidate_inputs",
                        side_effect=fail_second,
                    ),
                    self.assertRaises(type(failure)),
                ):
                    generate_compliance(self.fixture.spec(output))
                self.assertFalse(output.exists())
                self.assertFalse(
                    any(
                        path.name.startswith(".release-legal-stage-")
                        for path in self.root.iterdir()
                    )
                )

    def test_failed_read_only_final_verification_withdraws_published_name(self) -> None:
        from tools.release_legal import custody

        original = custody.capture_tree
        calls = 0

        def fail_third(path: Path, *, label: str):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise ReleaseLegalError("injected final verification failure")
            return original(path, label=label)

        output = self.root / "out"
        with (
            mock.patch("tools.release_legal.custody.capture_tree", side_effect=fail_third),
            self.assertRaisesRegex(ReleaseLegalError, "injected final verification failure"),
        ):
            generate_compliance(self.fixture.spec(output))
        self.assertFalse(output.exists())
        self.assertFalse(
            any(path.name.startswith(".release-legal-stage-") for path in self.root.iterdir())
        )

    def test_cargo_multi_kind_evidence_is_preserved_losslessly(self) -> None:
        root = self.fixture.cargo_corpus()
        inventory = inspect_pydantic_core_sbom(
            self.fixture._cargo_sbom(),
            expected_version="2.46.4",
        )
        corpus = inspect_cargo_legal_corpus(
            capture_tree(root, label="Cargo legal corpus fixture"),
            inventory=inventory,
            root=root,
        )
        self.assertTrue(all(text.kinds == ("copyright", "license") for text in corpus.texts))
        _, records, _ = _legal_tree(core=(), dependencies=(), cargo_legal=corpus)
        self.assertTrue(all(record["kinds"] == ["copyright", "license"] for record in records))

    def test_rejects_locked_wheel_hash_mismatch(self) -> None:
        path = self.fixture.wheelhouse / self.fixture.coordinates["anyio"].filename
        path.write_bytes(path.read_bytes() + b"changed")
        os.chmod(path, 0o600)
        with self.assertRaisesRegex(ReleaseLegalError, "locked SHA-256"):
            generate_compliance(self.fixture.spec(self.root / "out"))

    def test_rejects_missing_wheel_legal_text_or_mandatory_gpl(self) -> None:
        self.fixture.replace_dependency_wheel("anyio", include_license=False)
        with self.assertRaisesRegex(ReleaseLegalError, "declared legal file is missing"):
            generate_compliance(self.fixture.spec(self.root / "missing-license"))

        self.fixture.replace_dependency_wheel(
            "anyio",
            license_expression="GPL-3.0-only",
        )
        with self.assertRaisesRegex(ReleaseLegalError, "mandatory GPL-family"):
            generate_compliance(self.fixture.spec(self.root / "gpl"))

    def test_rejects_symlink_or_hardlink_alias_inputs(self) -> None:
        path = self.fixture.wheelhouse / self.fixture.coordinates["anyio"].filename
        target = self.root / "wheel-copy"
        target.write_bytes(path.read_bytes())
        os.chmod(target, 0o600)
        path.unlink()
        path.symlink_to(target)
        with self.assertRaisesRegex(ReleaseLegalError, "safe regular file"):
            generate_compliance(self.fixture.spec(self.root / "symlink-out"))

        self.fixture.rebuild_wheel("anyio")
        alias = self.root / "core-wheel-alias"
        os.link(self.fixture.core_wheel, alias)
        with self.assertRaisesRegex(ReleaseLegalError, "safe regular file"):
            generate_compliance(self.fixture.spec(self.root / "hardlink-out"))

    def test_revalidates_inputs_before_publication(self) -> None:
        from tools.release_legal import generator

        original = generator.capture_file
        calls = 0

        def mutate(path: Path, *, label: str, maximum: int = 256 * 1024 * 1024):
            nonlocal calls
            calls += 1
            if calls == 5:
                self.fixture.core_wheel.write_bytes(self.fixture.core_wheel.read_bytes() + b"race")
                os.chmod(self.fixture.core_wheel, 0o600)
            return original(path, label=label, maximum=maximum)

        with (
            mock.patch("tools.release_legal.generator.capture_file", side_effect=mutate),
            self.assertRaisesRegex(ReleaseLegalError, "changed during generation"),
        ):
            generate_compliance(self.fixture.spec(self.root / "out"))
        self.assertFalse((self.root / "out").exists())

    def test_requires_absent_output_directory(self) -> None:
        output = self.root / "out"
        output.mkdir(mode=0o700)
        with self.assertRaisesRegex(ReleaseLegalError, "already exists"):
            generate_compliance(self.fixture.spec(output))

    def test_verifier_rejects_an_output_ancestor_of_frozen_inputs_before_capture(self) -> None:
        with self.assertRaisesRegex(ReleaseLegalError, "outside every frozen input path"):
            verify_compliance(self.fixture.spec(self.root))

    def test_license_policy_selects_permissive_branch_and_rejects_mandatory_gpl_or_custom(
        self,
    ) -> None:
        self.assertEqual(select_license("MIT OR GPL-3.0-only"), "MIT")
        self.assertEqual(
            select_license("(MIT OR Apache-2.0) AND Unicode-DFS-2016"),
            "MIT AND Unicode-DFS-2016",
        )
        for expression in ("GPL-3.0-only", "LicenseRef-Proprietary", "Custom"):
            with self.subTest(expression=expression), self.assertRaises(ReleaseLegalError):
                select_license(expression)

    def test_rejects_incomplete_cargo_legal_attribution(self) -> None:
        corpus = self.fixture.cargo_corpus(include_attribution=False)
        with self.assertRaisesRegex(ReleaseLegalError, "obligations are incomplete"):
            inspect_cargo_legal_corpus(
                capture_tree(corpus, label="Cargo legal corpus fixture"),
                inventory=inspect_pydantic_core_sbom(
                    self.fixture._cargo_sbom(),
                    expected_version="2.46.4",
                ),
                root=corpus,
            )


class _Fixture:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.wheelhouse = root / "wheelhouse"
        self.core_wheel = root / f"branespace-{CORE_VERSION}-py3-none-any.whl"
        self.core_sdist = root / f"branespace-{CORE_VERSION}.tar.gz"
        self.compatibility_lock = root / "compatibility-lock.json"
        self.server_lock = root / "pylock.server.toml"
        self.dev_lock = root / "pylock.dev.toml"
        self.source_license = root / "LICENSE"
        self.source_notice = root / "docs/legal/NOTICE"
        self.source_copyright = root / "docs/legal/COPYRIGHT"
        self.source_licensing = root / "LICENSING.md"
        self.coordinates: dict[str, LockCoordinate] = {}
        self.cargo_components = (
            {
                "name": "crate-alpha",
                "version": "1.2.3",
                "digest": "1" * 64,
                "declared": "MIT OR Apache-2.0",
                "selected": "MIT",
                "bom_ref": "pkg:cargo/crate-alpha@1.2.3",
            },
            {
                "name": "crate-unicode",
                "version": "2.0.0",
                "digest": "2" * 64,
                "declared": "(MIT OR Apache-2.0) AND Unicode-DFS-2016",
                "selected": "MIT AND Unicode-DFS-2016",
                "bom_ref": "pkg:cargo/crate-unicode@2.0.0",
            },
        )

    def build(self) -> None:
        self.wheelhouse.mkdir(mode=0o700)
        self.source_notice.parent.mkdir(parents=True, mode=0o700)
        self.source_license.write_bytes(CORE_LICENSE)
        self.source_notice.write_bytes(CORE_NOTICE)
        self.source_copyright.write_bytes(CORE_COPYRIGHT)
        self.source_licensing.write_bytes(CORE_LICENSING)
        os.chmod(self.source_license, 0o600)
        os.chmod(self.source_notice, 0o600)
        os.chmod(self.source_copyright, 0o600)
        os.chmod(self.source_licensing, 0o600)
        versions = {name: "1.0.0" for name in (*RUNTIME_NAMES, *BUILD_NAMES)}
        versions["pydantic-core"] = "2.46.4"
        for name in (*RUNTIME_NAMES, *BUILD_NAMES):
            self._write_dependency_wheel(name, versions[name])
        self._write_dependency_wheel("pip", "26.1.1")
        self._write_locks()
        self._write_core_wheel()
        self._write_core_sdist()
        self._write_compatibility_lock()

    def spec(self, output: Path) -> ComplianceSpec:
        return ComplianceSpec(
            output=output,
            core_wheel=self.core_wheel,
            core_sdist=self.core_sdist,
            compatibility_lock=self.compatibility_lock,
            server_lock=self.server_lock,
            dev_lock=self.dev_lock,
            wheelhouse=self.wheelhouse,
            source_date_epoch=1_800_000_000,
            document_namespace="https://example.invalid/spdx/branespace/fixture",
            strict_public=True,
            core_source_license=self.source_license,
            core_source_notice=self.source_notice,
            core_source_copyright=self.source_copyright,
            core_source_licensing=self.source_licensing,
        )

    def rebuild_wheel(self, name: str) -> None:
        coordinate = self.coordinates[name]
        self._write_dependency_wheel(name, coordinate.version)
        self._write_locks()

    def replace_dependency_wheel(
        self,
        name: str,
        *,
        license_expression: str = "MIT",
        include_license: bool = True,
    ) -> None:
        coordinate = self.coordinates[name]
        contents = _wheel_bytes(
            name,
            coordinate.version,
            coordinate.filename,
            license_expression=license_expression,
            include_license=include_license,
        )
        path = self.wheelhouse / coordinate.filename
        path.write_bytes(contents)
        os.chmod(path, 0o600)
        self.coordinates[name] = replace(
            coordinate,
            sha256=hashlib.sha256(contents).hexdigest(),
        )
        self._write_locks()

    def replace_qualified_coordinate_with_unrelated(self) -> None:
        original = self.coordinates.pop("anyio")
        (self.wheelhouse / original.filename).unlink()
        name = "totally-unrelated"
        version = "9.9.9"
        filename = _wheel_filename(name, version)
        contents = _wheel_bytes(name, version, filename)
        path = self.wheelhouse / filename
        path.write_bytes(contents)
        os.chmod(path, 0o600)
        self.coordinates[name] = LockCoordinate(
            name=name,
            version=version,
            filename=filename,
            sha256=hashlib.sha256(contents).hexdigest(),
            url=f"https://files.pythonhosted.org/packages/aa/bb/{filename}",
        )
        runtime = tuple(name if item == "anyio" else item for item in RUNTIME_NAMES)
        development = tuple(
            name if item == "anyio" else item for item in (*RUNTIME_NAMES, *BUILD_NAMES)
        )
        self.server_lock.write_bytes(_lock_bytes(self.coordinates, runtime))
        self.dev_lock.write_bytes(_lock_bytes(self.coordinates, development))
        os.chmod(self.server_lock, 0o600)
        os.chmod(self.dev_lock, 0o600)

    def cargo_corpus(self, *, include_attribution: bool = True) -> Path:
        root = self.root / "cargo-legal"
        root.mkdir(mode=0o700)
        texts = root / "texts"
        texts.mkdir(mode=0o700)
        components = []
        for index, component in enumerate(self.cargo_components):
            contents = (
                f"License evidence for {component['name']}\n"
                + (
                    f"Copyright Fixture {index}\n"
                    if include_attribution
                    else "Attribution unavailable\n"
                )
            ).encode()
            digest = hashlib.sha256(contents).hexdigest()
            path = texts / f"{digest}.txt"
            path.write_bytes(contents)
            os.chmod(path, 0o600)
            components.append(
                {
                    "files": [
                        {
                            "kinds": ["license", *(["copyright"] if include_attribution else [])],
                            "license_ids": sorted(_license_ids(component["selected"])),
                            "sha256": digest,
                        }
                    ],
                    "name": component["name"],
                    "package_sha256": component["digest"],
                    "selected_license": component["selected"],
                    "version": component["version"],
                }
            )
        manifest = {
            "components": components,
            "schema_id": "branespace.cargo-legal-corpus",
            "schema_version": 1,
        }
        manifest_path = root / "manifest.json"
        manifest_path.write_bytes(_json(manifest))
        os.chmod(manifest_path, 0o600)
        return root

    def _write_dependency_wheel(self, name: str, version: str) -> None:
        filename = _wheel_filename(name, version)
        if name == "pydantic-core":
            sbom = self._cargo_sbom()
        elif name == "ruff":
            sbom = _json({"bomFormat": "CycloneDX", "specVersion": "1.6"})
        else:
            sbom = None
        contents = _wheel_bytes(name, version, filename, sbom=sbom)
        path = self.wheelhouse / filename
        if path.exists() or path.is_symlink():
            path.unlink()
        path.write_bytes(contents)
        os.chmod(path, 0o600)
        self.coordinates[name] = LockCoordinate(
            name=name,
            version=version,
            filename=filename,
            sha256=hashlib.sha256(contents).hexdigest(),
            url=None
            if name == "pip"
            else f"https://files.pythonhosted.org/packages/aa/bb/{filename}",
        )

    def _write_locks(self) -> None:
        self.server_lock.write_bytes(_lock_bytes(self.coordinates, RUNTIME_NAMES))
        self.dev_lock.write_bytes(_lock_bytes(self.coordinates, (*RUNTIME_NAMES, *BUILD_NAMES)))
        os.chmod(self.server_lock, 0o600)
        os.chmod(self.dev_lock, 0o600)
        if (
            self.compatibility_lock.exists()
            and self.core_wheel.exists()
            and self.core_sdist.exists()
        ):
            self._write_compatibility_lock()

    def _write_compatibility_lock(self) -> None:
        value = {
            "artifacts": {
                "core_sdist": {
                    "bundle_path": f"artifacts/{self.core_sdist.name}",
                    "sha256": f"sha256:{hashlib.sha256(self.core_sdist.read_bytes()).hexdigest()}",
                },
                "core_wheel": {
                    "bundle_path": f"artifacts/{self.core_wheel.name}",
                    "sha256": f"sha256:{hashlib.sha256(self.core_wheel.read_bytes()).hexdigest()}",
                },
            },
            "dependency_locks": {
                "dev_macos_arm64_py314": {
                    "bundle_path": "locks/pylock.dev-macos-arm64-py314.toml",
                    "sha256": f"sha256:{hashlib.sha256(self.dev_lock.read_bytes()).hexdigest()}",
                },
                "server_macos_arm64_py314": {
                    "bundle_path": "locks/pylock.server-macos-arm64-py314.toml",
                    "sha256": f"sha256:{hashlib.sha256(self.server_lock.read_bytes()).hexdigest()}",
                },
            },
            "release": {"product": "branespace", "version": CORE_VERSION},
            "source_pins": {"core": {"commit": CORE_SOURCE_COMMIT, "repository_id": "branespace"}},
        }
        self.compatibility_lock.write_bytes(_json(value))
        os.chmod(self.compatibility_lock, 0o600)

    def _write_core_wheel(self, *, requirements=CORE_REQUIREMENTS, sbom=None) -> None:
        self.core_wheel.write_bytes(
            _wheel_bytes(
                "branespace",
                CORE_VERSION,
                self.core_wheel.name,
                core_requirements=requirements,
                sbom=sbom,
                license_expression=CORE_PROJECT_LICENSE,
                project_legal=True,
            )
        )
        os.chmod(self.core_wheel, 0o600)

    def _write_core_sdist(
        self,
        *,
        license_expression: str = CORE_PROJECT_LICENSE,
        license_bytes: bytes = CORE_LICENSE,
    ) -> None:
        metadata = _metadata(
            "branespace",
            CORE_VERSION,
            license_expression=license_expression,
            project_legal=True,
        )
        payloads = {
            f"branespace-{CORE_VERSION}/PKG-INFO": metadata,
            f"branespace-{CORE_VERSION}/LICENSE": license_bytes,
            f"branespace-{CORE_VERSION}/NOTICE": CORE_NOTICE,
            f"branespace-{CORE_VERSION}/COPYRIGHT": CORE_COPYRIGHT,
            f"branespace-{CORE_VERSION}/LICENSING.md": CORE_LICENSING,
        }
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, contents in sorted(payloads.items()):
                info = tarfile.TarInfo(name)
                info.size = len(contents)
                info.mode = 0o644
                info.mtime = 0
                archive.addfile(info, io.BytesIO(contents))
        self.core_sdist.write_bytes(buffer.getvalue())
        os.chmod(self.core_sdist, 0o600)

    def _cargo_sbom(self) -> bytes:
        excluded = {
            "name": "crate-build-helper",
            "version": "0.1.0",
            "digest": "3" * 64,
            "declared": "Apache-2.0 OR MIT",
            "bom_ref": "pkg:cargo/crate-build-helper@0.1.0",
        }
        all_components = (*self.cargo_components, excluded)
        root_ref = "path+file:///fixture/pydantic-core#2.46.4"
        value = {
            "bomFormat": "CycloneDX",
            "components": [
                {
                    "bom-ref": item["bom_ref"],
                    "hashes": [{"alg": "SHA-256", "content": item["digest"]}],
                    "licenses": [{"expression": item["declared"]}],
                    "name": item["name"],
                    "purl": f"pkg:cargo/{item['name']}@{item['version']}",
                    "scope": "excluded" if item is excluded else "required",
                    "type": "library",
                    "version": item["version"],
                }
                for item in all_components
            ],
            "dependencies": [
                {"dependsOn": [item["bom_ref"] for item in all_components], "ref": root_ref},
                *({"ref": item["bom_ref"]} for item in all_components),
            ],
            "metadata": {
                "component": {
                    "bom-ref": root_ref,
                    "licenses": [{"expression": "MIT"}],
                    "name": "pydantic-core",
                    "scope": "required",
                    "version": "2.46.4",
                },
                "properties": [{"name": "cdx:rustc:sbom:target:all_targets", "value": "true"}],
                "timestamp": "2027-01-15T08:00:00Z",
                "tools": [{"name": "cargo-cyclonedx", "version": "0.5.9"}],
            },
            "serialNumber": "urn:uuid:123e4567-e89b-42d3-a456-426614174000",
            "specVersion": "1.5",
            "version": 1,
        }
        return _json(value)


def _wheel_filename(name: str, version: str) -> str:
    stem = name.replace("-", "_")
    if name == "pydantic-core":
        return f"{stem}-{version}-cp314-cp314-macosx_11_0_arm64.whl"
    return f"{stem}-{version}-py3-none-any.whl"


def _wheel_bytes(
    name: str,
    version: str,
    filename: str,
    *,
    sbom: bytes | None = None,
    license_expression: str = "MIT",
    project_legal: bool = False,
    include_license: bool = True,
    core_requirements: tuple[str, ...] = CORE_REQUIREMENTS,
) -> bytes:
    dist_info = f"{name.replace('-', '_')}-{version}.dist-info"
    tag = "-".join(filename.removesuffix(".whl").split("-")[-3:])
    payloads = {
        f"{dist_info}/METADATA": _metadata(
            name,
            version,
            license_expression=license_expression,
            project_legal=project_legal,
            core_requirements=core_requirements,
        ),
        f"{dist_info}/WHEEL": (
            f"Wheel-Version: 1.0\nRoot-Is-Purelib: {'false' if name == 'pydantic-core' else 'true'}\n"
            f"Tag: {tag}\n\n"
        ).encode(),
    }
    if include_license:
        payloads[f"{dist_info}/licenses/LICENSE"] = _license_bytes(license_expression)
    if project_legal:
        payloads[f"{dist_info}/licenses/NOTICE"] = CORE_NOTICE
        payloads[f"{dist_info}/licenses/COPYRIGHT"] = CORE_COPYRIGHT
        payloads[f"{dist_info}/licenses/LICENSING.md"] = CORE_LICENSING
    if sbom is not None:
        payloads[f"{dist_info}/sboms/{name}.cyclonedx.json"] = sbom
    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, contents in sorted(payloads.items()):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, contents)
    return output.getvalue()


def _metadata(
    name: str,
    version: str,
    *,
    license_expression: str,
    project_legal: bool,
    core_requirements: tuple[str, ...] = CORE_REQUIREMENTS,
) -> bytes:
    lines = [
        "Metadata-Version: 2.4",
        f"Name: {name}",
        f"Version: {version}",
        f"License-Expression: {license_expression}",
        "License-File: LICENSE",
    ]
    if project_legal:
        lines.extend(
            (
                "License-File: NOTICE",
                "License-File: COPYRIGHT",
                "License-File: LICENSING.md",
            )
        )
    if name == "branespace":
        lines.extend(
            [
                "Requires-Python: >=3.14,<3.15",
                "Provides-Extra: dev",
                "Provides-Extra: server",
                *(f"Requires-Dist: {requirement}" for requirement in core_requirements),
            ]
        )
    return ("\n".join(lines) + "\n\n").encode()


def _license_bytes(expression: str) -> bytes:
    if expression in {"Apache-2.0", CORE_PROJECT_LICENSE}:
        return CORE_LICENSE
    return f"License terms: {expression}\nCopyright Fixture Authors\n".encode()


def _lock_bytes(coordinates: dict[str, LockCoordinate], names: tuple[str, ...]) -> bytes:
    lines = ['lock-version = "1.0"', 'created-by = "pip"', ""]
    for name in sorted(names):
        coordinate = coordinates[name]
        lines.extend(
            [
                "[[packages]]",
                f'name = "{coordinate.name}"',
                f'version = "{coordinate.version}"',
                "",
                "[[packages.wheels]]",
                f'name = "{coordinate.filename}"',
                f'url = "{coordinate.url}"',
                "",
                "[packages.wheels.hashes]",
                f'sha256 = "{coordinate.sha256}"',
                "",
            ]
        )
    return ("\n".join(lines) + "\n").encode()


def _license_ids(expression: str) -> set[str]:
    return {
        token
        for token in expression.replace("(", " ").replace(")", " ").split()
        if token not in {"AND", "OR", "WITH", "LLVM-exception"}
    }


def _json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


if __name__ == "__main__":
    unittest.main()
