from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support.release.compatibility_lock_fixtures import _lock_fixture
from tests.unit.release.web_shell_distribution.test_web_shell_compatibility import (
    _browser_manifest_identity,
    _browser_runtime_coordinates,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import (
    WebShellArtifactFixture,
    _normalized_npm_tarball,
    support_profile,
)
from tools.compatibility.compatibility_primitives import canonical_json_bytes as canonical_record
from tools.release_support.identity import CORE_VERSION
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.artifact import web_shell_artifact
from tools.web_shell.artifact.artifact_workspace import (
    WebShellArtifactQualificationWorkspace,
    web_shell_artifact_workspace,
)
from tools.web_shell.artifact.web_shell_build_receipt import canonical_json_bytes
from tools.web_shell.distribution.web_shell_compatibility import (
    canonical_integration_contract_bytes,
    create_web_shell_compatibility_record_bytes,
)
from tools.web_shell.legal.web_shell_legal import LegalBundleSpec, build_legal_bundle
from tools.web_shell.legal.web_shell_legal_scope import portable_build_target
from tools.web_shell.legal.web_shell_legal_support import capture_tree, digest

_TOOLS = {
    "typescript": ("5.9.2", "bin/tsc"),
    "vite": ("7.1.3", "bin/vite.js"),
    "vite-plugin-solid": ("2.11.8", None),
}
_LICENSE = (
    b"Permission is hereby granted, free of charge, to use this fixture.\n"
    b'THE SOFTWARE IS PROVIDED "AS IS" WITHOUT WARRANTY.\n'
)


class WebShellArtifactWorkspaceTests(unittest.TestCase):
    def test_production_fails_before_build_when_project_legal_identity_is_unassigned(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            workspace = WebShellArtifactQualificationWorkspace(
                context=SimpleNamespace(),
                root=root,
            )
            with (
                patch(
                    "tools.web_shell.artifact.artifact_workspace."
                    "web_shell_legal.PROJECT_LICENSE_SHA256",
                    None,
                ),
                self.assertRaisesRegex(WebShellAcceptanceError, "legal identity is unassigned"),
            ):
                workspace.qualify()

    def test_real_offline_ab_build_matches_selected_archive_and_retains_exact_custody(
        self,
    ) -> None:
        fixture = WebShellArtifactFixture()
        try:
            integrities = _extend_source_and_installed_closure(fixture)
            node, npm = _fake_node_distribution(fixture)
            _bind_exact_receipt_and_legal_bundle(fixture, node, npm, integrities)
            selected = web_shell_artifact.build_artifact(
                replace(
                    fixture.spec("selected.tar.gz", strict_public=True),
                    artifact_version=CORE_VERSION,
                ),
                _project_legal_policy=fixture.project_legal_policy,
                _source_repository_root=fixture.source_repository,
            )
            selected_bytes = selected.path.read_bytes()
            context = _context(fixture, selected_bytes, node, npm)

            with web_shell_artifact_workspace(
                context,
                _project_legal_policy=fixture.project_legal_policy,
                _repository_root=fixture.source_repository,
            ) as workspace:
                private_root = workspace.root
                evidence = workspace.qualify()
                identity = workspace.validate_selected_artifact(selected_bytes)
                retained = workspace.selected_node_modules

                self.assertEqual(identity.artifact_sha256, selected.artifact_sha256)
                self.assertEqual(retained.name, "node_modules")
                self.assertTrue((retained / "typescript/bin/tsc").is_file())
                self.assertTrue(evidence["selected_archive_byte_identical"])
                self.assertTrue(evidence["selected_manifest_byte_identical"])
                self.assertTrue(evidence["build_receipt_byte_identical"])
                self.assertTrue(evidence["dist_byte_identical"])
                self.assertTrue(evidence["legal_bundle_byte_identical"])
                self.assertEqual(
                    evidence["build_a_archive_sha256"],
                    evidence["build_b_archive_sha256"],
                )
                self.assertEqual(evidence["build_a_archive_sha256"], selected.artifact_sha256)

                foreign_cache_file = fixture.npm_cache / "foreign"
                foreign_cache_file.write_bytes(b"drift")
                try:
                    with self.assertRaisesRegex(WebShellAcceptanceError, "input authority"):
                        workspace.validate_selected_artifact(selected_bytes)
                finally:
                    foreign_cache_file.unlink()

                package_json = fixture.source_repository / "shell/web/package.json"
                original = package_json.read_bytes()
                package_json.write_bytes(original + b"\n")
                try:
                    with self.assertRaisesRegex(WebShellAcceptanceError, "source changed"):
                        workspace.validate_selected_artifact(selected_bytes)
                finally:
                    package_json.write_bytes(original)
                workspace.validate_selected_artifact(selected_bytes)

            self.assertFalse(private_root.exists())
        finally:
            fixture.close()

    def test_v2_reconstructs_both_archives_from_observed_tools_and_authenticated_profile(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        integrities = _extend_source_and_installed_closure(fixture)
        node, npm = _fake_node_distribution(fixture)
        target = portable_build_target(platform="darwin", architecture="arm64", libc=None)
        _bind_exact_receipt_and_legal_bundle(fixture, node, npm, integrities, build_target=target)
        bounds = support_profile()
        bounds["browser"]["versions"]["minimum"] = "26.0"
        lock = _lock_fixture()
        lock["source_pins"]["core"]["commit"] = fixture.source_commit
        host = lock["qualified_host"]
        base = fixture.spec("v2.tar.gz", strict_public=True)
        selected = web_shell_artifact.build_artifact(
            replace(
                base,
                artifact_version=CORE_VERSION,
                server_runtime={**base.server_runtime, "version": host["python_version"]},
                operating_systems=(
                    {**base.operating_systems[0], "version": host["operating_system_version"]},
                ),
                browsers=(_browser_manifest_identity(),),
                support_profile=bounds,
            ),
            _project_legal_policy=fixture.project_legal_policy,
            _source_repository_root=fixture.source_repository,
        )
        archive = selected.path.read_bytes()
        context = _context(fixture, archive, node, npm)
        contract = canonical_integration_contract_bytes(CORE_VERSION)
        record = create_web_shell_compatibility_record_bytes(
            compatibility_lock_bytes=canonical_record(lock),
            shell_archive_bytes=archive,
            integration_contract_bytes=contract,
            browser_runtime_coordinates=_browser_runtime_coordinates(),
            dependency_npm_cache=fixture.npm_cache,
            dependency_node_modules=fixture.node_modules,
            _project_legal_policy=fixture.project_legal_policy,
            support_profile=bounds,
        )
        context.captures.update(
            {
                "compatibility_lock": SimpleNamespace(contents=canonical_record(lock)),
                "integration_contract": SimpleNamespace(contents=contract),
                "compatibility_record": SimpleNamespace(contents=record),
            }
        )
        context.safari = SimpleNamespace(as_dict=_browser_runtime_coordinates)
        context.spec.expected_shell_compatibility_sha256 = digest(record)
        with web_shell_artifact_workspace(
            context,
            _project_legal_policy=fixture.project_legal_policy,
            _repository_root=fixture.source_repository,
        ) as workspace:
            evidence = workspace.qualify()
            self.assertTrue(evidence["selected_archive_byte_identical"])
            self.assertEqual(evidence["build_a_archive_sha256"], selected.artifact_sha256)
            self.assertEqual(evidence["build_b_archive_sha256"], selected.artifact_sha256)
        forged = json.loads(record)
        forged["envelope"]["support_profile"]["browser"]["versions"]["maximum_exclusive"] = "28.0"
        for raw, expected, reason in (
            (record, digest(b"unrelated record"), "record digest differs"),
            (canonical_record(forged), digest(canonical_record(forged)), "profile differs"),
        ):
            with (
                self.subTest(reason=reason),
                web_shell_artifact_workspace(
                    context,
                    _project_legal_policy=fixture.project_legal_policy,
                    _repository_root=fixture.source_repository,
                ) as workspace,
            ):
                context.captures["compatibility_record"] = SimpleNamespace(contents=raw)
                context.spec.expected_shell_compatibility_sha256 = expected
                with self.assertRaises(WebShellAcceptanceError) as error:
                    workspace.qualify()
                self.assertIn(reason, str(error.exception.__cause__).lower())


def _extend_source_and_installed_closure(
    fixture: WebShellArtifactFixture,
) -> dict[str, str]:
    package_path = fixture.source_repository / "shell/web/package.json"
    lock_path = fixture.source_repository / "shell/web/package-lock.json"
    package = json.loads(package_path.read_bytes())
    lock = json.loads(lock_path.read_bytes())
    dependencies = {name: version for name, (version, _entrypoint) in _TOOLS.items()}
    package["devDependencies"] = dependencies
    lock["packages"][""]["devDependencies"] = dependencies
    integrities: dict[str, str] = {}
    for name, (version, entrypoint) in _TOOLS.items():
        package_json = json.dumps(
            {"license": "MIT", "name": name, "version": version},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        payloads = {
            "package/LICENSE": _LICENSE,
            "package/package.json": package_json,
        }
        if entrypoint is not None:
            payloads[f"package/{entrypoint}"] = f"// fixture {name}\n".encode()
        tarball = _normalized_npm_tarball(payloads)
        raw_integrity = hashlib.sha512(tarball).digest()
        integrity = "sha512-" + base64.b64encode(raw_integrity).decode("ascii")
        integrities[name] = integrity
        cache_file = fixture.npm_cache.joinpath(
            "_cacache",
            "content-v2",
            "sha512",
            raw_integrity.hex()[:2],
            raw_integrity.hex()[2:4],
            raw_integrity.hex()[4:],
        )
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(tarball)
        installed = fixture.node_modules / name
        for relative, contents in payloads.items():
            target = installed / Path(relative).relative_to("package")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
        lock["packages"][f"node_modules/{name}"] = {
            "dev": True,
            "integrity": integrity,
            "license": "MIT",
            "resolved": f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz",
            "version": version,
        }
    package_path.write_text(
        json.dumps(package, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )
    lock_path.write_text(
        json.dumps(lock, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )
    fixture.git("add", "--all")
    fixture.git(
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
    fixture.source_commit = fixture.git("rev-parse", "--verify", "HEAD^{commit}")
    fixture._write_qualified_build_receipt()
    return integrities


def _fake_node_distribution(fixture: WebShellArtifactFixture) -> tuple[Path, Path]:
    node_root = fixture.root / "node-distribution"
    npm_root = fixture.root / "npm-package"
    node = node_root / "bin/node"
    npm = npm_root / "bin/npm-cli.js"
    node.parent.mkdir(parents=True)
    npm.parent.mkdir(parents=True)
    package_files = {
        path.relative_to(fixture.node_modules).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(fixture.node_modules.rglob("*"))
        if path.is_file()
    }
    dist_files = {
        path.relative_to(fixture.dist).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(fixture.dist.rglob("*"))
        if path.is_file()
    }
    script = f"""#!/usr/bin/python3
import pathlib
import sys

PACKAGE_FILES = {package_files!r}
DIST_FILES = {dist_files!r}
args = sys.argv[1:]
if args == ["--version"]:
    print("v24.16.0")
elif args == ["--print", "JSON.stringify({{platform:process.platform,architecture:process.arch}})"]:
    print('{{"platform":"darwin","architecture":"arm64"}}')
elif args and pathlib.Path(args[0]).name == "npm-cli.js":
    if args[1:] == ["--version"]:
        print("11.13.0")
    elif len(args) > 1 and args[1] == "ci":
        for relative, contents in PACKAGE_FILES.items():
            target = pathlib.Path.cwd() / "node_modules" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(contents, encoding="utf-8")
    else:
        raise SystemExit(9)
elif args and args[0].endswith("typescript/bin/tsc") and args[1:] == ["--noEmit"]:
    pass
elif args and args[0].endswith("vite/bin/vite.js") and args[1:] == ["build"]:
    for relative, contents in DIST_FILES.items():
        target = pathlib.Path.cwd() / "dist" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")
else:
    raise SystemExit(9)
"""
    node.write_text(script, encoding="utf-8")
    node.chmod(0o700)
    npm.write_text("// exact fixture npm CLI\n", encoding="utf-8")
    return node.resolve(strict=True), npm.resolve(strict=True)


def _bind_exact_receipt_and_legal_bundle(
    fixture: WebShellArtifactFixture,
    node: Path,
    npm: Path,
    integrities: dict[str, str],
    *,
    build_target: dict[str, object] | None = None,
) -> None:
    fixture.dependency_legal_bundle = fixture.root / "qualified-legal-bundle"
    build_legal_bundle(
        LegalBundleSpec(
            output=fixture.dependency_legal_bundle,
            build_target=build_target,
            source_root=fixture.source_repository,
            npm_cache=fixture.npm_cache,
            node_modules=fixture.node_modules,
            dist_root=fixture.dist,
            source_date_epoch=0,
            document_namespace=(
                f"https://branespace.ai/spdx/web-shell/{CORE_VERSION}/" + fixture.source_commit
            ),
        ),
        _project_legal_policy=fixture.project_legal_policy,
    )
    fixture._bind_receipt_to_legal_bundle()
    receipt = json.loads(fixture.qualified_build_receipt.read_bytes())
    receipt["toolchain"]["node"] = {
        "distribution_tree_sha256": capture_tree(
            node.parent.parent, role="fixture Node distribution"
        ).tree_sha256,
        "executable_sha256": digest(node.read_bytes()),
        "implementation": "node",
        "version": "24.16.0",
        "version_output_sha256": digest(b"v24.16.0\n"),
    }
    receipt["toolchain"]["npm"] = {
        "cli_path": "bin/npm-cli.js",
        "cli_sha256": digest(npm.read_bytes()),
        "implementation": "npm",
        "package_tree_sha256": capture_tree(
            npm.parent.parent, role="fixture npm package"
        ).tree_sha256,
        "version": "11.13.0",
        "version_output_sha256": digest(b"11.13.0\n"),
    }
    for key, name, entrypoint in (
        ("typescript", "typescript", "bin/tsc"),
        ("vite", "vite", "bin/vite.js"),
    ):
        root = fixture.node_modules / name
        receipt["toolchain"][key] = {
            "entrypoint_path": f"node_modules/{name}/{entrypoint}",
            "entrypoint_sha256": digest((root / entrypoint).read_bytes()),
            "lock_integrity": integrities[name],
            "package_tree_sha256": capture_tree(root, role=f"fixture {name}").tree_sha256,
            "version": _TOOLS[name][0],
        }
    solid = fixture.node_modules / "vite-plugin-solid"
    receipt["toolchain"]["vite_plugin_solid"] = {
        "lock_integrity": integrities["vite-plugin-solid"],
        "package_tree_sha256": capture_tree(solid, role="fixture Vite Solid").tree_sha256,
        "version": _TOOLS["vite-plugin-solid"][0],
    }
    fixture.qualified_build_receipt.write_bytes(canonical_json_bytes(receipt))


def _context(
    fixture: WebShellArtifactFixture,
    selected_bytes: bytes,
    node: Path,
    npm: Path,
) -> SimpleNamespace:
    def capture(path: Path, contents: bytes | None = None) -> SimpleNamespace:
        raw = path.read_bytes() if contents is None else contents
        return SimpleNamespace(contents=raw, sha256=digest(raw))

    return SimpleNamespace(
        spec=SimpleNamespace(
            runtime_pin=fixture.source_commit,
            node_executable=node,
            npm_cli=npm,
            npm_cache=fixture.npm_cache,
        ),
        captures={
            "shell_archive": capture(Path("selected"), selected_bytes),
            "node_executable": capture(node),
            "npm_cli": capture(npm),
        },
    )


if __name__ == "__main__":
    unittest.main()
