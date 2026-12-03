from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

from tools.web_shell.artifact import web_shell_artifact
from tools.web_shell.artifact._web_shell_artifact_legal import artifact_dist_tree_sha256
from tools.web_shell.artifact.web_shell_build_receipt import (
    COMMANDS,
    PACKAGE_JSON_PATH,
    PACKAGE_LOCK_PATH,
    tarball_inventory_sha256,
)
from tools.web_shell.artifact.web_shell_build_receipt import (
    canonical_json_bytes as canonical_receipt_json_bytes,
)
from tools.web_shell.legal.web_shell_legal import (
    LegalBundleSpec,
    _fixture_project_legal_policy,
    build_legal_bundle,
)

_DIGEST = "sha256:" + "1" * 64


def support_profile():
    """Synthetic support bounds, never a declaration of qualified platforms."""
    return {
        "architecture": "arm64",
        "python": {"implementation": "cpython", "version": "3.14.5"},
        "operating_system": {
            "name": "macos",
            "versions": {"minimum": "26.5", "maximum_exclusive": "27.0"},
        },
        "service": {"manager": "launchd", "scope": "user-login"},
        "browser": {
            "name": "safari",
            "versions": {"minimum": "26.5", "maximum_exclusive": "27.0"},
            "required_features": [
                "eventsource",
                "indexeddb",
                "same-origin-fetch",
                "webcrypto-ecdsa-p256",
            ],
        },
    }


def firefox_identity():
    """Synthetic exact Linux observation; never release qualification evidence."""
    return {
        "name": "firefox",
        "version": "153.5.0",
        "build": "20261006170429",
        "platform": "linux",
        "architecture": "arm64",
        "geckodriver_version": "0.37.1",
        **dict.fromkeys(
            (
                "firefox_binary_sha256",
                "firefox_application_ini_sha256",
                "firefox_version_output_sha256",
                "geckodriver_binary_sha256",
                "geckodriver_version_output_sha256",
            ),
            _DIGEST,
        ),
    }


def linux_firefox_profile():
    profile = support_profile()
    profile["operating_system"] = {
        "name": "linux",
        "versions": {"minimum": "6.1.0", "maximum_exclusive": "8.0.0"},
        "libc": {"family": "glibc", "minimum": "2.36"},
    }
    profile["service"] = {"manager": "systemd", "scope": "user-login", "minimum": 252}
    profile["browser"].update(
        name="firefox", versions={"minimum": "153.5.0", "maximum_exclusive": "154.0"}
    )
    return profile


def edge_identity():
    """Synthetic Windows evidence, never a qualified platform declaration."""
    return {
        "name": "edge",
        "version": "155.0.4283.62",
        "platform": "win32",
        "architecture": "x86_64",
        "msedgedriver_version": "155.0.4283.62",
        **dict.fromkeys(
            (
                "edge_binary_sha256",
                "msedgedriver_binary_sha256",
                "msedgedriver_version_output_sha256",
            ),
            _DIGEST,
        ),
    }


def windows_edge_profile():
    profile = support_profile()
    profile["architecture"] = "x86_64"
    profile["python"]["version"] = "3.14.8"
    profile["operating_system"] = {
        "name": "windows",
        "kind": "server",
        "versions": {"minimum": "10.0.26100", "maximum_exclusive": "10.0.26200"},
    }
    profile["service"] = {"manager": "task-scheduler", "scope": "user-login"}
    profile["browser"].update(
        name="edge", versions={"minimum": "155.0", "maximum_exclusive": "156.0"}
    )
    return profile


class WebShellArtifactFixture:
    def __init__(self, root: Path | None = None) -> None:
        self.temporary = tempfile.TemporaryDirectory() if root is None else None
        self.root = (
            Path(self.temporary.name).resolve()
            if self.temporary is not None
            else root.resolve(strict=True)
        )
        self.source_repository = self.root / "source"
        self.source_repository.mkdir()
        self.source_repository = self.source_repository.resolve(strict=True)
        self.git("init", "--quiet")
        # An asynchronous repack would change metadata while the builder verifies the checkout.
        self.git("config", "maintenance.auto", "false")
        (self.source_repository / ".gitignore").write_text(
            "ignored.material\n",
            encoding="utf-8",
        )
        (self.source_repository / "tracked.txt").write_text(
            "exact Web Shell source fixture\n",
            encoding="utf-8",
        )
        self.git("add", "--all")
        self.git(
            "-c",
            "user.name=Branespace Test",
            "-c",
            "user.email=branespace-test@invalid.example",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "--message",
            "exact source fixture",
        )
        self.source_commit = self.git("rev-parse", "--verify", "HEAD^{commit}")
        self.dist = self.root / "dist"
        assets = self.dist / "assets"
        assets.mkdir(parents=True)
        (self.dist / "index.html").write_text(
            "<!doctype html><html><head></head><body>"
            "<script src='/assets/app-12345678.js'></script></body></html>",
            encoding="utf-8",
        )
        (self.dist / "plugin-view-host.html").write_text(
            "<!doctype html><html><head>"
            "<meta http-equiv='Content-Security-Policy' "
            "content=\"default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'\">"
            "</head><body><script>globalThis.fixtureHost = true;</script></body></html>",
            encoding="utf-8",
        )
        (self.dist / "plugin-app-bootstrap.js").write_text(
            "globalThis.fixtureAppHost = true;\n",
            encoding="utf-8",
        )
        for name in ("plugin-app-host.html", "plugin-worker-app-host.html"):
            (self.dist / name).write_text(
                f"<!doctype html><html><head><title>{name}</title></head><body></body></html>",
                encoding="utf-8",
            )
        (assets / "app-12345678.js").write_text("globalThis.fixture = true;\n", encoding="utf-8")
        (self.dist / "bootstrap.json").write_text('{"fixture":true}', encoding="utf-8")
        fixture_package_json = json.dumps(
            {"license": "MIT", "name": "fixture", "version": "1.0.0"},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        fixture_license = (
            b"Permission is hereby granted, free of charge, to use this fixture.\n"
            b'THE SOFTWARE IS PROVIDED "AS IS" WITHOUT WARRANTY.\n'
        )
        npm_tarball = _normalized_npm_tarball(
            {
                "package/LICENSE": fixture_license,
                "package/package.json": fixture_package_json,
            }
        )
        npm_tarball_sha512 = hashlib.sha512(npm_tarball).digest()
        self.npm_integrity = "sha512-" + base64.b64encode(npm_tarball_sha512).decode("ascii")
        package_lock_source = self.root / "package-lock.json"
        package_lock_source.write_text(
            json.dumps(
                {
                    "lockfileVersion": 3,
                    "name": "web-shell-fixture",
                    "packages": {
                        "": {
                            "dependencies": {"fixture": "1.0.0"},
                            "license": "AGPL-3.0-only",
                            "name": "web-shell-fixture",
                            "version": "0.0.0",
                        },
                        "node_modules/fixture": {
                            "integrity": self.npm_integrity,
                            "license": "MIT",
                            "resolved": "https://registry.npmjs.org/fixture/-/fixture-1.0.0.tgz",
                            "version": "1.0.0",
                        },
                    },
                    "requires": True,
                    "version": "0.0.0",
                },
                separators=(",", ":"),
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        source_runtime = self.source_repository / "shell/runtime"
        source_runtime.mkdir(parents=True)
        for name in web_shell_artifact.runtime_module().SERVER_SOURCE_PATHS:
            original = (web_shell_artifact.REPOSITORY_ROOT / "shell/runtime" / name).read_bytes()
            # Preserve a runnable server while distinguishing product bytes from packaging tools.
            (source_runtime / name).write_bytes(original + b"\n# Selected fixture source.\n")
        source_web = self.source_repository / "shell/web"
        source_web.mkdir(parents=True)
        (source_web / "package.json").write_text(
            json.dumps(
                {
                    "dependencies": {"fixture": "1.0.0"},
                    "license": "AGPL-3.0-only",
                    "name": "web-shell-fixture",
                    "private": True,
                    "type": "module",
                    "version": "0.0.0",
                },
                separators=(",", ":"),
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        self.package_lock = source_web / "package-lock.json"
        self.package_lock.write_bytes(package_lock_source.read_bytes())
        self.project_license = (
            b"Apache License\nVersion 2.0, January 2004\nFixture-only project license text.\n"
        )
        self.project_copyright = b"Copyright fixture project\n"
        self.project_licensing = b"# Fixture licensing policy\n"
        self.project_notice = b"Branespace fixture project NOTICE\n"
        (self.source_repository / "LICENSE").write_bytes(self.project_license)
        (self.source_repository / "docs/legal").mkdir(parents=True)
        (self.source_repository / "docs/legal/COPYRIGHT").write_bytes(self.project_copyright)
        (self.source_repository / "LICENSING.md").write_bytes(self.project_licensing)
        (self.source_repository / "docs/legal/NOTICE").write_bytes(self.project_notice)
        self.project_legal_policy = _fixture_project_legal_policy(
            license_bytes=self.project_license,
            copyright_bytes=self.project_copyright,
            licensing_bytes=self.project_licensing,
            notice_bytes=self.project_notice,
        )
        self.git("add", "--all")
        self.git(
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
        self.source_commit = self.git("rev-parse", "--verify", "HEAD^{commit}")
        self.node_modules = self.root / "node_modules"
        package_root = self.node_modules / "fixture"
        package_root.mkdir(parents=True)
        (package_root / "package.json").write_bytes(fixture_package_json)
        (package_root / "LICENSE").write_bytes(fixture_license)
        self.npm_cache = self.root / "npm-cache"
        cache_path = self.npm_cache.joinpath(
            "_cacache",
            "content-v2",
            "sha512",
            npm_tarball_sha512.hex()[:2],
            npm_tarball_sha512.hex()[2:4],
            npm_tarball_sha512.hex()[4:],
        )
        cache_path.parent.mkdir(parents=True)
        cache_path.write_bytes(npm_tarball)
        self.npm_tarball = cache_path
        self.sbom = self.root / "dependencies.spdx.json"
        self.sbom.write_text(
            json.dumps(
                {
                    "SPDXID": "SPDXRef-DOCUMENT",
                    "creationInfo": {
                        "created": "2026-08-25T00:00:00Z",
                        "creators": ["Tool: branespace-test-fixture"],
                    },
                    "dataLicense": "CC0-1.0",
                    "documentNamespace": "https://branespace.ai/spdx/web-shell-fixture",
                    "name": "branespace-web-shell-fixture",
                    "packages": [
                        {
                            "SPDXID": "SPDXRef-Package-fixture",
                            "downloadLocation": "NOASSERTION",
                            "filesAnalyzed": False,
                            "name": "fixture",
                            "versionInfo": "1.0.0",
                        }
                    ],
                    "spdxVersion": "SPDX-2.3",
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        self.legal_files: dict[str, Path | None] = {
            "license": None,
            "copyright": None,
            "licensing": None,
            "notice": None,
            "third_party_notices": None,
        }
        self.license_texts_root: Path | None = None
        self.dependency_legal_bundle: Path | None = None
        self.qualified_build_receipt = self.root / "qualified-build-receipt.json"
        self._write_qualified_build_receipt()
        self._source_repository_patch = patch.object(
            web_shell_artifact,
            "SOURCE_REPOSITORY_ROOT",
            self.source_repository,
        )
        self._source_repository_patch.start()

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ("/usr/bin/git", "-C", str(self.source_repository), *arguments),
            check=True,
            capture_output=True,
            encoding="utf-8",
            env={
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
                "LANG": "C",
                "LC_ALL": "C",
                "PATH": "/usr/bin:/bin",
                "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
            },
        )
        return result.stdout.strip()

    def _write_qualified_build_receipt(self) -> None:
        package_json = (self.source_repository / PACKAGE_JSON_PATH).read_bytes()
        package_lock = (self.source_repository / PACKAGE_LOCK_PATH).read_bytes()
        dist_payloads = {
            path.relative_to(self.dist).as_posix(): path.read_bytes()
            for path in sorted(self.dist.rglob("*"))
            if path.is_file()
        }
        npm_tarball = self.npm_tarball.read_bytes()
        cache_records: list[object] = [
            {
                "integrity": self.npm_integrity,
                "lock_path": "node_modules/fixture",
                "name": "fixture",
                "resolved": "https://registry.npmjs.org/fixture/-/fixture-1.0.0.tgz",
                "scope": "production",
                "sha256": _sha256(npm_tarball),
                "size": len(npm_tarball),
                "version": "1.0.0",
            }
        ]
        receipt = {
            "commands": COMMANDS,
            "offline_cache": {
                "inventory_sha256": tarball_inventory_sha256(cache_records),
                "protocol": "branespace.npm_cache_tarball_inventory.v1",
                "records": cache_records,
                "tarball_count": len(cache_records),
                "total_size": sum(record["size"] for record in cache_records),
            },
            "output": {
                "files_count": len(dist_payloads),
                "protocol": "branespace.regular_file_tree.v1",
                "root": "dist",
                "total_size": sum(len(contents) for contents in dist_payloads.values()),
                "tree_sha256": artifact_dist_tree_sha256(dist_payloads),
            },
            "profile_id": "branespace.web_shell.offline_locked_build.v1",
            "schema_id": "branespace.web_shell_qualified_build_receipt.v1",
            "schema_version": 1,
            "source": {
                "commit": self.source_commit,
                "package_json": {
                    "path": PACKAGE_JSON_PATH,
                    "sha256": _sha256(package_json),
                    "size": len(package_json),
                },
                "package_lock": {
                    "path": PACKAGE_LOCK_PATH,
                    "sha256": _sha256(package_lock),
                    "size": len(package_lock),
                },
                "repository_id": "branespace",
                "root": "shell/web",
            },
            "source_date_epoch": 0,
            "toolchain": {
                "architecture": "arm64",
                "installed_lock_closure_protocol": (
                    "branespace.npm_installed_lock_package_trees.v1"
                ),
                "installed_lock_closure_tree_sha256": _DIGEST,
                "node": {
                    "distribution_tree_sha256": _DIGEST,
                    "executable_sha256": _DIGEST,
                    "implementation": "node",
                    "version": "24.16.0",
                    "version_output_sha256": _DIGEST,
                },
                "npm": {
                    "cli_path": "bin/npm-cli.js",
                    "cli_sha256": _DIGEST,
                    "implementation": "npm",
                    "package_tree_sha256": _DIGEST,
                    "version": "11.13.0",
                    "version_output_sha256": _DIGEST,
                },
                "platform": "darwin",
                "typescript": _package_tool_coordinate(
                    entrypoint="node_modules/typescript/bin/tsc",
                    integrity=self.npm_integrity,
                    version="5.9.2",
                ),
                "vite": _package_tool_coordinate(
                    entrypoint="node_modules/vite/bin/vite.js",
                    integrity=self.npm_integrity,
                    version="7.1.3",
                ),
                "vite_plugin_solid": {
                    "lock_integrity": self.npm_integrity,
                    "package_tree_sha256": _DIGEST,
                    "version": "2.11.8",
                },
            },
        }
        self.qualified_build_receipt.write_bytes(canonical_receipt_json_bytes(receipt))

    def close(self) -> None:
        self._source_repository_patch.stop()
        if self.temporary is not None:
            self.temporary.cleanup()

    def build_artifact(
        self,
        spec: web_shell_artifact.ArtifactSpec,
    ) -> web_shell_artifact.ArtifactIdentity:
        return web_shell_artifact.build_artifact(
            spec,
            _project_legal_policy=(self.project_legal_policy if spec.strict_public else None),
        )

    def add_public_legal_files(self) -> None:
        self.dependency_legal_bundle = self.root / "dependency-legal-bundle"
        build_legal_bundle(
            LegalBundleSpec(
                output=self.dependency_legal_bundle,
                source_root=self.source_repository,
                npm_cache=self.npm_cache,
                node_modules=self.node_modules,
                dist_root=self.dist,
                source_date_epoch=0,
                document_namespace="https://branespace.ai/spdx/web-shell-artifact-fixture",
            ),
            _project_legal_policy=self.project_legal_policy,
        )
        self._bind_receipt_to_legal_bundle()

    def _bind_receipt_to_legal_bundle(self) -> None:
        legal = json.loads((self.dependency_legal_bundle / "manifest.json").read_bytes())
        receipt = json.loads(self.qualified_build_receipt.read_bytes())
        cache_records = legal["inputs"]["npm_cache"]["tarballs"]
        receipt["offline_cache"] = {
            "inventory_sha256": tarball_inventory_sha256(cache_records),
            "protocol": "branespace.npm_cache_tarball_inventory.v1",
            "records": cache_records,
            "tarball_count": len(cache_records),
            "total_size": sum(record["size"] for record in cache_records),
        }
        receipt["toolchain"]["installed_lock_closure_tree_sha256"] = legal["inputs"][
            "node_modules"
        ]["tree_sha256"]
        self.qualified_build_receipt.write_bytes(canonical_receipt_json_bytes(receipt))

    def spec(
        self,
        output_name: str,
        *,
        strict_public: bool = False,
    ) -> web_shell_artifact.ArtifactSpec:
        return web_shell_artifact.ArtifactSpec(
            output=self.root / output_name,
            dist_root=self.dist,
            dependency_sbom=None if strict_public else self.sbom,
            artifact_version="0.1.0rc1",
            build_command=tuple(COMMANDS[-1]["argv"]),
            node={
                "architecture": "arm64",
                "implementation": "node",
                "platform": "darwin",
                "version": "24.16.0",
            },
            npm={"implementation": "npm", "version": "11.13.0"},
            server_runtime={
                "architecture": "arm64",
                "implementation": "cpython",
                "platform": "darwin",
                "version": "3.14.0",
            },
            operating_systems=({"architecture": "arm64", "name": "macos", "version": "15.6.1"},),
            browsers=(
                {
                    "build": "20621.3.11.11.3",
                    "bundle_identifier": "com.apple.Safari",
                    "name": "safari",
                    "safari_executable_sha256": _DIGEST,
                    "safari_info_plist_sha256": _DIGEST,
                    "safaridriver_binary_sha256": _DIGEST,
                    "safaridriver_version": "18.6",
                    "safaridriver_version_output_sha256": _DIGEST,
                    "version": "18.6",
                },
            ),
            legal_files=dict(self.legal_files),
            license_texts_root=self.license_texts_root,
            dependency_legal_bundle=self.dependency_legal_bundle if strict_public else None,
            dependency_node_modules=self.node_modules if strict_public else None,
            qualified_build_receipt=self.qualified_build_receipt if strict_public else None,
            dependency_npm_cache=self.npm_cache if strict_public else None,
            strict_public=strict_public,
        )


def _package_tool_coordinate(
    *,
    entrypoint: str,
    integrity: str,
    version: str,
) -> dict[str, str]:
    return {
        "entrypoint_path": entrypoint,
        "entrypoint_sha256": _DIGEST,
        "lock_integrity": integrity,
        "package_tree_sha256": _DIGEST,
        "version": version,
    }


def _normalized_npm_tarball(payloads: dict[str, bytes]) -> bytes:
    target = io.BytesIO()
    with (
        gzip.GzipFile(filename="", fileobj=target, mode="wb", compresslevel=9, mtime=0) as zipped,
        tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        for name, contents in sorted(payloads.items()):
            member = tarfile.TarInfo(name)
            member.mode = 0o644
            member.mtime = 0
            member.size = len(contents)
            member.uid = 0
            member.gid = 0
            member.uname = ""
            member.gname = ""
            archive.addfile(member, io.BytesIO(contents))
    return target.getvalue()


def _sha256(contents: bytes) -> str:
    return "sha256:" + hashlib.sha256(contents).hexdigest()


def materialize_artifact(archive_path: Path, destination: Path) -> Path:
    web_shell_artifact.validate_artifact(archive_path)
    destination.mkdir()
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for member in archive.getmembers():
            relative = Path(*Path(member.name).parts[1:])
            target = destination / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            source = archive.extractfile(member)
            if source is None:
                raise AssertionError("validated artifact member is unreadable")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read())
    return destination


def normalized_unsafe_archive(member: tarfile.TarInfo, contents: bytes = b"") -> bytes:
    target = io.BytesIO()
    with (
        gzip.GzipFile(
            filename="",
            fileobj=target,
            mode="wb",
            compresslevel=9,
            mtime=0,
        ) as zipped,
        tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        archive.addfile(member, io.BytesIO(contents) if contents else None)
    return target.getvalue()
