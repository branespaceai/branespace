from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tarfile
import unittest
import zlib
from unittest.mock import patch

from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
    WebShellArtifactFixture,
    edge_identity,
    firefox_identity,
    linux_firefox_profile,
    normalized_unsafe_archive,
    windows_edge_profile,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes, validate_schema_value
from tools.web_shell.artifact import web_shell_artifact
from tools.web_shell.artifact._web_shell_artifact_legal import (
    ArtifactLegalError,
    CapturedLegalBundle,
    validate_receipt_legal_correlations,
)
from tools.web_shell.distribution import web_shell_compatibility as compatibility
from tools.web_shell.legal.web_shell_legal import validate_legal_bundle


class WebShellArtifactTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = WebShellArtifactFixture()

    def tearDown(self) -> None:
        self.fixture.close()

    def test_builder_is_deterministic_and_binds_every_packaged_identity(self) -> None:
        first = web_shell_artifact.build_artifact(
            self.fixture.spec("first.tar.gz"),
            _source_repository_root=self.fixture.source_repository,
        )
        os.utime(self.fixture.dist / "index.html", ns=(42_000_000_000, 42_000_000_000))
        second = web_shell_artifact.build_artifact(self.fixture.spec("second.tar.gz"))

        self.assertEqual(first.artifact_sha256, second.artifact_sha256)
        self.assertEqual(first.path.read_bytes(), second.path.read_bytes())
        self.assertEqual(first.manifest_bytes, second.manifest_bytes)
        self.assertEqual(first.path, (self.fixture.root / "first.tar.gz").resolve())

        manifest = web_shell_artifact.validate_manifest_bytes(first.manifest_bytes)
        self.assertEqual(manifest["source"], {"commit": self.fixture.source_commit})
        self.assertNotIn("source_commit", web_shell_artifact.ArtifactSpec.__dataclass_fields__)
        self.assertEqual(
            manifest["integration_contract"],
            {
                "bundle_path": "docs/release/0.1.0rc1-web-shell-integration-v2.md",
                "id": "branespace.web_shell.integration.v2",
                "sha256": "sha256:"
                + hashlib.sha256(
                    (
                        web_shell_artifact.REPOSITORY_ROOT
                        / "docs/release/0.1.0rc1-web-shell-integration-v2.md"
                    ).read_bytes()
                ).hexdigest(),
                "version": 2,
            },
        )
        self.assertEqual(manifest["build"]["package_lock_path"], "provenance/package-lock.json")
        self.assertEqual(manifest["build"]["dependency_sbom"]["format"], "spdx-json-2.3")
        self.assertEqual(
            [record["path"] for record in manifest["server"]["files"]],
            ["_web_shell_artifact.py", "_web_shell_http.py", "_web_shell_windows.py", "server.py"],
        )
        self.assertNotIn("artifact_sha256", manifest)

        with tarfile.open(first.path, mode="r:gz") as archive:
            for record in manifest["server"]["files"]:
                name = record["path"]
                with self.subTest(selected_server=name):
                    selected = (
                        self.fixture.source_repository / "shell/runtime" / name
                    ).read_bytes()
                    tools = (
                        web_shell_artifact.REPOSITORY_ROOT / "shell/runtime" / name
                    ).read_bytes()
                    self.assertNotEqual(
                        hashlib.sha256(selected).digest(), hashlib.sha256(tools).digest()
                    )
                    member = archive.extractfile(f"branespace-web-shell/{name}").read()
                    self.assertEqual(
                        hashlib.sha256(member).digest(), hashlib.sha256(selected).digest()
                    )
                    self.assertEqual(record["size"], len(selected))
                    self.assertEqual(
                        record["sha256"], "sha256:" + hashlib.sha256(selected).hexdigest()
                    )
            names = set(archive.getnames())
            self.assertIn("branespace-web-shell/provenance/package-lock.json", names)
            self.assertIn("branespace-web-shell/provenance/dependencies.spdx.json", names)
            sbom = archive.extractfile(
                "branespace-web-shell/provenance/dependencies.spdx.json"
            ).read()
            self.assertEqual(
                sbom,
                json.dumps(
                    json.loads(sbom),
                    allow_nan=False,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8"),
            )

    def test_path_and_captured_bytes_validation_return_the_same_identity(self) -> None:
        built = web_shell_artifact.build_artifact(self.fixture.spec("shell.tar.gz"))
        captured = built.path.read_bytes()
        by_path = web_shell_artifact.validate_artifact(built.path)
        by_bytes = web_shell_artifact.validate_artifact_bytes(captured)

        self.assertEqual(by_path.path, built.path.resolve())
        self.assertIsNone(by_bytes.path)
        self.assertEqual(by_path.artifact_sha256, by_bytes.artifact_sha256)
        self.assertEqual(by_path.manifest_sha256, by_bytes.manifest_sha256)
        self.assertEqual(by_path.asset_tree_sha256, by_bytes.asset_tree_sha256)
        self.assertEqual(by_bytes.manifest_bytes, built.manifest_bytes)
        self.assertEqual(
            by_bytes.artifact_sha256,
            "sha256:" + hashlib.sha256(captured).hexdigest(),
        )

    def test_stable_artifact_binds_the_stable_integration_contract(self) -> None:
        from dataclasses import replace

        spec = replace(self.fixture.spec("stable.tar.gz"), artifact_version="0.1.0")
        built = web_shell_artifact.build_artifact(spec)
        manifest = web_shell_artifact.validate_manifest_bytes(built.manifest_bytes)
        contract = manifest["integration_contract"]
        source = web_shell_artifact.INTEGRATION_CONTRACT_SOURCE_PATH.with_name(
            "0.1.0-web-shell-integration-v2.md"
        )
        self.assertEqual(contract["bundle_path"], "docs/release/" + source.name)
        self.assertEqual(
            contract["sha256"], "sha256:" + hashlib.sha256(source.read_bytes()).hexdigest()
        )

    def test_builder_captures_fixed_integration_contract_and_rejects_substitutes(self) -> None:
        self.assertNotIn(
            "integration_contract", web_shell_artifact.ArtifactSpec.__dataclass_fields__
        )
        for name, contents in (
            ("empty.md", b""),
            ("wrong.md", b"# A different integration contract\n"),
        ):
            candidate = self.fixture.root / name
            candidate.write_bytes(contents)
            with (
                self.subTest(name=name),
                patch.object(
                    web_shell_artifact,
                    "INTEGRATION_CONTRACT_SOURCE_PATH",
                    candidate,
                ),
                self.assertRaisesRegex(
                    web_shell_artifact.WebShellArtifactError,
                    "integration-contract source",
                ),
            ):
                web_shell_artifact.build_artifact(self.fixture.spec(f"{name}.tar.gz"))

    def test_builder_rejects_tracked_index_untracked_and_ignored_source_dirt(self) -> None:
        tracked = self.fixture.source_repository / "tracked.txt"

        tracked.write_text("modified worktree source\n", encoding="utf-8")
        try:
            self._assert_dirty_source_rejected("tracked.tar.gz")
        finally:
            self.fixture.git("restore", "--worktree", "--", "tracked.txt")

        tracked.write_text("staged source\n", encoding="utf-8")
        self.fixture.git("add", "--", "tracked.txt")
        try:
            self._assert_dirty_source_rejected("index.tar.gz")
        finally:
            self.fixture.git("restore", "--staged", "--worktree", "--", "tracked.txt")

        untracked = self.fixture.source_repository / "untracked.material"
        untracked.write_text("untracked\n", encoding="utf-8")
        try:
            self._assert_dirty_source_rejected("untracked.tar.gz")
        finally:
            untracked.unlink()

        ignored = self.fixture.source_repository / "ignored.material"
        ignored.write_text("ignored\n", encoding="utf-8")
        try:
            self._assert_dirty_source_rejected("ignored.tar.gz")
        finally:
            ignored.unlink()

    def _assert_dirty_source_rejected(self, output_name: str) -> None:
        with self.assertRaisesRegex(
            web_shell_artifact.WebShellArtifactError,
            "exact clean Git checkout",
        ):
            web_shell_artifact.build_artifact(self.fixture.spec(output_name))

    def test_strict_public_requires_and_packages_complete_legal_slots(self) -> None:
        with self.assertRaisesRegex(
            web_shell_artifact.WebShellArtifactError,
            "generated legal evidence",
        ):
            self.fixture.build_artifact(self.fixture.spec("incomplete.tar.gz", strict_public=True))

        self.fixture.add_public_legal_files()
        built = self.fixture.build_artifact(self.fixture.spec("public.tar.gz", strict_public=True))
        with self.assertRaisesRegex(
            web_shell_artifact.WebShellArtifactError,
            "exact dependency npm cache and node_modules",
        ):
            web_shell_artifact.validate_artifact(built.path, strict_public=True)
        identity = web_shell_artifact.validate_artifact(
            built.path,
            strict_public=True,
            dependency_npm_cache=self.fixture.npm_cache,
            dependency_node_modules=self.fixture.node_modules,
            _project_legal_policy=self.fixture.project_legal_policy,
        )
        manifest = web_shell_artifact.validate_manifest_bytes(identity.manifest_bytes)
        self.assertTrue(all(value is not None for value in manifest["legal"].values()))
        with tarfile.open(built.path, mode="r:gz") as archive:
            names = archive.getnames()
            self.assertIn(
                "branespace-web-shell/provenance/dependency-legal-bundle-manifest.json",
                names,
            )
            self.assertTrue(
                any(name.startswith("branespace-web-shell/legal/licenses/") for name in names)
            )

    def test_strict_public_reconciles_exact_lock_dist_and_installed_dependencies(self) -> None:
        self.fixture.add_public_legal_files()
        license_path = self.fixture.node_modules / "fixture/LICENSE"
        cases = (
            ("package-lock", self.fixture.package_lock, "exact clean Git checkout"),
            (
                "dist",
                self.fixture.dist / "bootstrap.json",
                "qualified-build receipt differs",
            ),
            ("node-modules", license_path, "legal bundle validation failed"),
            ("npm-cache", self.fixture.npm_tarball, "legal bundle validation failed"),
        )
        for label, path, expected_error in cases:
            with self.subTest(label=label):
                original = path.read_bytes()
                path.write_bytes(
                    original
                    + (b"\n" if label == "package-lock" else b"\nchanged after legal generation\n")
                )
                try:
                    with self.assertRaisesRegex(
                        web_shell_artifact.WebShellArtifactError,
                        expected_error,
                    ):
                        self.fixture.build_artifact(
                            self.fixture.spec(f"{label}.tar.gz", strict_public=True)
                        )
                finally:
                    path.write_bytes(original)

    def test_strict_public_receipt_legal_correlation_rejects_every_target_and_count_drift(
        self,
    ) -> None:
        self.fixture.add_public_legal_files()
        bundle_root = self.fixture.dependency_legal_bundle
        assert bundle_root is not None
        package_json = (self.fixture.source_repository / "shell/web/package.json").read_bytes()
        package_lock = (self.fixture.source_repository / "shell/web/package-lock.json").read_bytes()
        identity = validate_legal_bundle(
            bundle_root,
            expected_package_json=package_json,
            expected_package_lock=package_lock,
            expected_project_license=self.fixture.project_license,
            expected_project_copyright=self.fixture.project_copyright,
            expected_project_licensing=self.fixture.project_licensing,
            expected_project_notice=self.fixture.project_notice,
            expected_source_commit=self.fixture.source_commit,
            expected_npm_cache=self.fixture.npm_cache,
            expected_node_modules=self.fixture.node_modules,
            expected_dist_root=self.fixture.dist,
            _project_legal_policy=self.fixture.project_legal_policy,
        )
        manifest_bytes = (bundle_root / "manifest.json").read_bytes()
        bundle = CapturedLegalBundle(
            identity=identity,
            manifest=manifest_bytes,
            sbom=b"",
            third_party_notices=b"",
            project_license=b"",
            project_copyright=b"",
            project_licensing=b"",
            project_notice=b"",
            license_texts={},
            manifest_value=json.loads(manifest_bytes),
        )
        receipt = json.loads(self.fixture.qualified_build_receipt.read_bytes())
        validate_receipt_legal_correlations(receipt, bundle)

        coordinate_cases = (
            ("platform", ("platform",), "linux"),
            ("architecture", ("architecture",), "x86_64"),
            ("node", ("node", "version"), "24.16.1"),
            ("npm", ("npm", "version"), "11.13.1"),
        )
        for label, path, value in coordinate_cases:
            with self.subTest(coordinate=label):
                mutated = copy.deepcopy(receipt)
                target = mutated["toolchain"]
                for component in path[:-1]:
                    target = target[component]
                target[path[-1]] = value
                with self.assertRaisesRegex(ArtifactLegalError, "differs"):
                    validate_receipt_legal_correlations(mutated, bundle)

        for field in (
            "authenticated_installed_package_count",
            "lock_only_excluded_optional_package_count",
            "full_lock_package_count",
        ):
            with self.subTest(counter=field):
                changed_identity = copy.replace(
                    identity,
                    **{field: getattr(identity, field) + 1},
                )
                with self.assertRaisesRegex(ArtifactLegalError, "differs"):
                    validate_receipt_legal_correlations(
                        receipt,
                        copy.replace(bundle, identity=changed_identity),
                    )

    def test_symlink_nonregular_path_and_output_reuse_fail_closed(self) -> None:
        target = self.fixture.dist / "assets/app-12345678.js"
        target.unlink()
        target.symlink_to(self.fixture.dist / "index.html")
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "non-regular"):
            web_shell_artifact.build_artifact(self.fixture.spec("symlink.tar.gz"))

        target.unlink()
        target.write_text("fixture", encoding="utf-8")
        existing = self.fixture.root / "existing.tar.gz"
        existing.write_bytes(b"owned")
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "new regular path"):
            web_shell_artifact.build_artifact(self.fixture.spec("existing.tar.gz"))

        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "inside dist"):
            web_shell_artifact.build_artifact(
                copy.replace(
                    self.fixture.spec("unused.tar.gz"),
                    output=self.fixture.dist / "artifact.tar.gz",
                )
            )

        self.fixture.package_lock.write_bytes(b"{}")
        self.fixture.git("add", "--", "shell/web/package-lock.json")
        self.fixture.git(
            "-c",
            "user.name=Branespace Test",
            "-c",
            "user.email=branespace-test@invalid.example",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "--amend",
            "--no-edit",
        )
        with self.assertRaisesRegex(
            web_shell_artifact.WebShellArtifactError,
            "fixed source package inputs",
        ):
            web_shell_artifact.build_artifact(self.fixture.spec("invalid-lock.tar.gz"))

    def test_archive_rejects_trailing_streams_symlinks_and_noncanonical_manifest(self) -> None:
        built = web_shell_artifact.build_artifact(self.fixture.spec("shell.tar.gz"))
        canonical = built.path.read_bytes()
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "gzip member"):
            web_shell_artifact.validate_artifact_bytes(canonical + b"trailing")

        raw_tar = zlib.decompress(canonical[10:-8], wbits=-zlib.MAX_WBITS)
        compressor = zlib.compressobj(level=1, wbits=-zlib.MAX_WBITS)
        alternate = (
            canonical[:10] + compressor.compress(raw_tar) + compressor.flush() + canonical[-8:]
        )
        self.assertNotEqual(alternate, canonical)
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "not canonical"):
            web_shell_artifact.validate_artifact_bytes(alternate)

        member = tarfile.TarInfo("branespace-web-shell/server.py")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../outside"
        member.mode = 0o644
        member.uid = 0
        member.gid = 0
        member.uname = ""
        member.gname = ""
        member.mtime = 0
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "metadata"):
            web_shell_artifact.validate_artifact_bytes(normalized_unsafe_archive(member))

        manifest = json.loads(built.manifest_bytes)
        manifest["unexpected"] = True
        mutated = json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode()
        with self.assertRaisesRegex(web_shell_artifact.WebShellArtifactError, "manifest"):
            web_shell_artifact.validate_manifest_bytes(mutated)

    def test_v2_firefox_archive_correlates_exact_linux_runtime_observations(self):
        profile = linux_firefox_profile()
        browser = firefox_identity()
        spec = copy.replace(
            self.fixture.spec("firefox.tar.gz"),
            support_profile=profile,
            browsers=(browser,),
            server_runtime={
                "implementation": "cpython",
                "version": "3.14.5",
                "platform": "linux",
                "architecture": "arm64",
            },
            operating_systems=({"name": "linux", "version": "7.0.14", "architecture": "arm64"},),
        )
        built = web_shell_artifact.build_artifact(spec)
        observed = web_shell_artifact.validate_artifact_bytes(built.path.read_bytes())
        manifest = json.loads(observed.manifest_bytes)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["support"]["browsers"], [browser])
        schema = json.loads(
            web_shell_artifact.SCHEMA_PATH.with_name(
                "web-shell-artifact-manifest-v2.schema.json"
            ).read_bytes()
        )
        _assert_schema_value(manifest, schema, schema)
        lock = {
            "source_pins": {
                "core": {"repository_id": "branespace", "commit": self.fixture.source_commit}
            },
            "qualified_host": {
                "operating_system": "linux",
                "operating_system_version": "7.0.14",
                "architecture": "arm64",
                "python_implementation": "CPython",
                "python_version": "3.14.5",
            },
        }
        # A disposable partial lock checks correlation, not the fixed macOS
        # qualification profile or publication eligibility.
        record = compatibility._derived_record_value(
            lock=lock,
            compatibility_lock_bytes=canonical_json_bytes(lock),
            artifact_identity=observed,
            manifest=manifest,
            integration_contract_bytes=compatibility.INTEGRATION_CONTRACT_PATH.read_bytes(),
            browser_identity=compatibility._stable_browser_identity({"identity": browser}),
            support_profile=profile,
        )
        record_schema = json.loads(
            compatibility.SCHEMA_PATH.with_name(
                "web-shell-compatibility-v2.schema.json"
            ).read_bytes()
        )
        validate_schema_value(record, schema=record_schema, root=record_schema, path="$", depth=0)
        compatibility._validate_host_correlations(envelope=record["envelope"], lock=lock)
        self.assertEqual(record["envelope"]["build"]["node"]["platform"], "darwin")
        changed = copy.deepcopy(record["envelope"])
        changed["browser"]["architecture"] = "x86_64"
        with self.assertRaises(compatibility.WebShellCompatibilityError):
            compatibility._validate_host_correlations(envelope=changed, lock=lock)

    def test_firefox_metadata_is_v2_only_and_its_manifest_shape_is_closed(self):
        legacy = json.loads(
            web_shell_artifact.build_artifact(self.fixture.spec("legacy.tar.gz")).manifest_bytes
        )
        legacy["support"]["browsers"] = [firefox_identity()]
        with self.assertRaises(web_shell_artifact.WebShellArtifactError):
            web_shell_artifact.validate_manifest_bytes(canonical_json_bytes(legacy))
        original = copy.deepcopy(legacy)
        original.update(schema_id="branespace.web_shell_artifact_manifest.v2", schema_version=2)
        original["support"]["profile_sha256"] = "sha256:" + "1" * 64
        schema = json.loads(
            web_shell_artifact.SCHEMA_PATH.with_name(
                "web-shell-artifact-manifest-v2.schema.json"
            ).read_bytes()
        )
        for changes in (
            {"unknown": "value"},
            {"platform": "darwin"},
            {"architecture": "emulated"},
            {"version": "153.5.0beta"},
            {"version": "153.5.0\n"},
            {"build": "invalid"},
            {"geckodriver_version": "0.37"},
            {"firefox_binary_sha256": "missing"},
        ):
            changed = copy.deepcopy(original)
            changed["support"]["browsers"][0].update(changes)
            with self.subTest(changes=changes):
                with self.assertRaises(web_shell_artifact.WebShellArtifactError):
                    web_shell_artifact.validate_manifest_bytes(canonical_json_bytes(changed))
                with self.assertRaises(AssertionError):
                    _assert_schema_value(changed, schema, schema)
        missing = copy.deepcopy(original)
        del missing["support"]["browsers"][0]["firefox_application_ini_sha256"]
        with self.assertRaises(web_shell_artifact.WebShellArtifactError):
            web_shell_artifact.validate_manifest_bytes(canonical_json_bytes(missing))

    def test_edge_artifact_binds_windows_observations_and_requires_v2(self):
        for architecture in ("x86_64", "arm64"):
            with self.subTest(architecture=architecture):
                browser = {**edge_identity(), "architecture": architecture}
                spec = copy.replace(
                    self.fixture.spec(f"edge-{architecture}.tar.gz"),
                    support_profile={**windows_edge_profile(), "architecture": architecture},
                    browsers=(browser,),
                    server_runtime={
                        "implementation": "cpython",
                        "version": "3.14.8",
                        "platform": "win32",
                        "architecture": architecture,
                    },
                    operating_systems=(
                        {"name": "windows", "version": "10.0.26100", "architecture": architecture},
                    ),
                )
                artifact = web_shell_artifact.build_artifact(spec)
                observed = web_shell_artifact.validate_artifact_bytes(artifact.path.read_bytes())
                manifest = json.loads(observed.manifest_bytes)
                self.assertEqual(manifest["support"]["browsers"], [browser])
                self.assertEqual(
                    compatibility._stable_browser_identity({"identity": browser}), browser
                )
                schema = json.loads(
                    web_shell_artifact.SCHEMA_PATH.with_name(
                        "web-shell-artifact-manifest-v2.schema.json"
                    ).read_bytes()
                )
                _assert_schema_value(manifest, schema, schema)
                legacy = copy.deepcopy(manifest)
                legacy.update(
                    schema_id="branespace.web_shell_artifact_manifest.v1", schema_version=1
                )
                del legacy["support"]["profile_sha256"]
                with self.assertRaises(web_shell_artifact.WebShellArtifactError):
                    web_shell_artifact.validate_manifest_bytes(canonical_json_bytes(legacy))

    def test_edge_metadata_refuses_missing_fields_platform_and_driver_substitution(self):
        valid = edge_identity()
        candidates = [
            {key: value for key, value in valid.items() if key != missing} for missing in valid
        ]
        candidates.extend(
            {**valid, **change}
            for change in (
                {"unknown": "value"},
                {"platform": "linux"},
                {"architecture": "arm64ec"},
                {"edge_binary_sha256": "missing"},
                {"msedgedriver_binary_sha256": "missing"},
                {"msedgedriver_version_output_sha256": "missing"},
                {"version": "155.0.4283.62beta"},
                {"version": "155.0.4283.62\n"},
                {"msedgedriver_version": "156.0.4283.62"},
                {"msedgedriver_version": "155.0.4284.62"},
            )
        )
        for browser in candidates:
            with (
                self.subTest(browser=browser),
                self.assertRaises(compatibility.WebShellCompatibilityError),
            ):
                compatibility._stable_browser_identity({"identity": browser})
        patched_driver = {**valid, "msedgedriver_version": "155.0.4283.63"}
        self.assertEqual(
            compatibility._stable_browser_identity({"identity": patched_driver}), patched_driver
        )

    def test_closed_json_schema_accepts_the_built_manifest_and_rejects_unknown_fields(self) -> None:
        built = web_shell_artifact.build_artifact(self.fixture.spec("schema.tar.gz"))
        manifest = json.loads(built.manifest_bytes)
        schema = json.loads(web_shell_artifact.SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(schema["additionalProperties"])
        _assert_schema_value(manifest, schema, schema)

        mutated = copy.deepcopy(manifest)
        mutated["server"]["ambient_runtime_path"] = "/usr/bin/python"
        with self.assertRaises(AssertionError):
            _assert_schema_value(mutated, schema, schema)

        nullable = copy.deepcopy(manifest)
        nullable["legal"]["license"] = None
        _assert_schema_value(nullable, schema, schema)


def _assert_schema_value(value: object, schema: dict[str, object], root: dict[str, object]) -> None:
    reference = schema.get("$ref")
    if reference is not None:
        target: object = root
        for component in str(reference).removeprefix("#/").split("/"):
            target = target[component]
        _assert_schema_value(value, target, root)
    for branch in schema.get("allOf", []):
        _assert_schema_value(value, branch, root)
    if "oneOf" in schema:
        matches = 0
        for branch in schema["oneOf"]:
            try:
                _assert_schema_value(value, branch, root)
            except AssertionError:
                continue
            matches += 1
        assert matches == 1
    if "const" in schema:
        assert type(value) is type(schema["const"]) and value == schema["const"]
    expected_type = schema.get("type")
    if expected_type == "null":
        assert value is None
    elif expected_type == "object":
        assert isinstance(value, dict)
        properties = schema.get("properties", {})
        assert set(schema.get("required", ())) <= set(value)
        if schema.get("additionalProperties") is False:
            assert set(value) <= set(properties)
        for key, item in value.items():
            if key in properties:
                _assert_schema_value(item, properties[key], root)
    elif expected_type == "array":
        assert isinstance(value, list)
        assert len(value) >= schema.get("minItems", 0)
        assert len(value) <= schema.get("maxItems", len(value))
        prefix = schema.get("prefixItems", [])
        for index, item in enumerate(value):
            child = prefix[index] if index < len(prefix) else schema.get("items")
            if isinstance(child, dict):
                _assert_schema_value(item, child, root)
    elif expected_type == "string":
        assert isinstance(value, str)
        assert len(value) >= schema.get("minLength", 0)
        assert len(value) <= schema.get("maxLength", len(value))
        if "pattern" in schema:
            assert re.fullmatch(schema["pattern"], value)
    elif expected_type == "integer":
        assert type(value) is int
        assert value >= schema.get("minimum", value)
        assert value <= schema.get("maximum", value)


if __name__ == "__main__":
    unittest.main()
