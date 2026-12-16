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
import unittest
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tools.web_shell.legal import web_shell_legal as legal
from tools.web_shell.legal import web_shell_legal_inventory as inventory
from tools.web_shell.legal import web_shell_legal_redistribution as redistribution
from tools.web_shell.legal.web_shell_legal import (
    LegalBundleSpec,
    LegalInputError,
    _fixture_project_legal_policy,
    _ProjectLegalPolicy,
    build_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_support import canonical_json_bytes, digest

_MIT = b"""MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy.
THE SOFTWARE IS PROVIDED "AS IS" WITHOUT WARRANTY OF ANY KIND.
"""
_MIT_ALTERNATE = _MIT.replace(b"MIT License", b"MIT License - alternate attribution")
_ISC = b"""ISC License
Permission to use, copy, modify, and distribute this software is granted.
THE SOFTWARE IS PROVIDED "AS IS" WITHOUT WARRANTY OF ANY KIND.
"""
_BSD2_VARIANT = b"""Copyright (c) Fixture
Redistribution and use in source and binary forms are permitted.
THIS IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS".
"""
_APACHE = b"Apache License\nVersion 2.0, January 2004\nfixture terms\n"
_MPL = b"Mozilla Public License Version 2.0\nfixture terms\n"
_ES_NOTICE = b"es-toolkit\nLodash-derived compatibility notice\n"
_KHROMA_MIT = _MIT.replace(b"MIT License", b"The MIT License (MIT)\nkhroma attribution")
_PROJECT_LICENSE = b"Apache License\nVersion 2.0, January 2004\nproject fixture\n"
_PROJECT_COPYRIGHT = b"Copyright fixture project\n"
_PROJECT_LICENSING = b"# Fixture licensing policy\n"
_PROJECT_NOTICE = b"Branespace fixture copyright 2026\n"
_NAMESPACE = "https://release.example.test/spdx/web-shell/fixture"
_V8_BSD3_HEADER = b"""// Copyright 2012 the V8 project authors. All rights reserved.
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions are
// met:
//
//     * Redistributions of source code must retain the above copyright
//       notice, this list of conditions and the following disclaimer.
//     * Redistributions in binary form must reproduce the above
//       copyright notice, this list of conditions and the following
//       disclaimer in the documentation and/or other materials provided
//       with the distribution.
//     * Neither the name of Google Inc. nor the names of its
//       contributors may be used to endorse or promote products derived
//       from this software without specific prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
// A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
// OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
// LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
// DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
// THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
// (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
// OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""
_STACKBACK_SOURCE = (
    _V8_BSD3_HEADER
    + b"""
function FormatStackTrace(error, frames) {
  return "stackback fixture literal fingerprint that must not enter browser output";
}
"""
)
_VITE_LITERAL = b"solid transform fixture fingerprint that must stay outside browser output"
_SHARED_STANDARD_LITERAL = b"http://www.w3.org/XML/1998/namespace"


@dataclass(frozen=True, slots=True)
class _Fixture:
    root: Path
    source_root: Path
    npm_cache: Path
    node_modules: Path
    dist: Path
    output: Path
    package_json: bytes
    package_lock: bytes
    project_license: bytes
    project_copyright: bytes
    project_licensing: bytes
    project_notice: bytes
    source_commit: str
    project_policy: _ProjectLegalPolicy
    cache_files: dict[str, Path]

    def spec(self, *, output: Path | None = None) -> LegalBundleSpec:
        return LegalBundleSpec(
            output=output or self.output,
            source_root=self.source_root,
            npm_cache=self.npm_cache,
            node_modules=self.node_modules,
            dist_root=self.dist,
            source_date_epoch=0,
            document_namespace=_NAMESPACE,
        )

    def exact_validation(self) -> dict[str, object]:
        return {
            "expected_package_json": self.package_json,
            "expected_package_lock": self.package_lock,
            "expected_project_license": self.project_license,
            "expected_project_copyright": self.project_copyright,
            "expected_project_licensing": self.project_licensing,
            "expected_project_notice": self.project_notice,
            "expected_source_commit": self.source_commit,
            "expected_npm_cache": self.npm_cache,
            "expected_node_modules": self.node_modules,
            "expected_dist_root": self.dist,
            "_project_legal_policy": self.project_policy,
        }


class WebShellLegalTests(unittest.TestCase):
    def test_production_policy_rejects_noncanonical_fixture_legal_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve())
            with self.assertRaisesRegex(LegalInputError, "legal bytes differ"):
                build_legal_bundle(fixture.spec())
            self.assertFalse(fixture.output.exists())

    def test_rejects_missing_corrupt_and_unsafe_authenticated_tarballs(self) -> None:
        cases = {
            "absent or unsafe": lambda fixture: fixture.cache_files["alpha"].unlink(),
            "differs from its lock SHA-512": lambda fixture: fixture.cache_files[
                "alpha"
            ].write_bytes(b"corrupt cached tarball"),
        }
        for message, mutate in cases.items():
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                fixture = _base_fixture(Path(temporary).resolve())
                mutate(fixture)
                with self.assertRaisesRegex(LegalInputError, message):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
                self.assertFalse(fixture.output.exists())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve(), alpha_symlink_member=True)
            with self.assertRaisesRegex(LegalInputError, "unsafe package member"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
            self.assertFalse(fixture.output.exists())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve(), alpha_tar_root="alpha")
            build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve(), alpha_second_root=True)
            with self.assertRaisesRegex(LegalInputError, "multiple package roots"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
            self.assertFalse(fixture.output.exists())

    def test_rejects_disallowed_or_ambiguous_legal_metadata_and_install_tampering(self) -> None:
        construction_cases = (
            ("unknown", {"alpha_license": "LicenseRef-Custom"}),
            ("unknown", {"alpha_license": "BUSL-1.1"}),
            ("GPL-family", {"alpha_license": "GPL-3.0-only"}),
            ("missing or ambiguous", {"alpha_license_files": {}}),
            (
                "missing or ambiguous",
                {"alpha_license_files": {"LICENSE": _MIT, "LICENSE.txt": _MIT_ALTERNATE}},
            ),
            ("licenses differ", {"alpha_lock_license": "ISC"}),
        )
        for message, options in construction_cases:
            with (
                self.subTest(message=message, options=options),
                tempfile.TemporaryDirectory() as temp,
            ):
                fixture = _base_fixture(Path(temp).resolve(), **options)
                with self.assertRaisesRegex(LegalInputError, message):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
                self.assertFalse(fixture.output.exists())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(
                Path(temporary).resolve(),
                alpha_license="BSD-2-Clause",
                alpha_license_files={"LICENSE": _BSD2_VARIANT},
            )
            build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)

        mutations = {
            "differs from authenticated tarball": lambda fixture: (
                fixture.node_modules / "alpha/LICENSE"
            ).write_bytes(_MIT_ALTERNATE),
            "nonregular": lambda fixture: _replace_with_symlink(
                fixture.node_modules / "alpha/LICENSE",
                fixture.node_modules / "shared/LICENSE",
            ),
            "aliased": lambda fixture: os.link(
                fixture.node_modules / "alpha/LICENSE",
                fixture.node_modules / "alpha/COPYING",
            ),
        }
        for message, mutate in mutations.items():
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                fixture = _base_fixture(Path(temporary).resolve())
                mutate(fixture)
                with self.assertRaisesRegex(LegalInputError, message):
                    build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
                self.assertFalse(fixture.output.exists())

    def test_dirty_source_and_staging_failure_leave_no_final_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve())
            (fixture.source_root / "untracked.txt").write_bytes(b"dirty\n")
            with self.assertRaisesRegex(LegalInputError, "exact clean Git checkout"):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
            self.assertFalse(fixture.output.exists())

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _base_fixture(Path(temporary).resolve())
            with (
                patch.object(
                    legal,
                    "validate_legal_bundle",
                    side_effect=LegalInputError("forced full stage validation failure"),
                ),
                self.assertRaisesRegex(LegalInputError, "forced full stage validation failure"),
            ):
                build_legal_bundle(fixture.spec(), _project_legal_policy=fixture.project_policy)
            self.assertFalse(fixture.output.exists())
            self.assertFalse(
                any(path.name.startswith(".legal-bundle-legal-") for path in fixture.root.iterdir())
            )


def _base_fixture(
    root: Path,
    *,
    alpha_license: str = "MIT",
    alpha_lock_license: str | None = None,
    alpha_license_files: dict[str, bytes] | None = None,
    alpha_symlink_member: bool = False,
    alpha_tar_root: str = "package",
    alpha_second_root: bool = False,
) -> _Fixture:
    source, npm_cache, node_modules, dist = _fixture_directories(root)
    cache_files: dict[str, Path] = {}
    alpha_files = {"LICENSE": _MIT} if alpha_license_files is None else dict(alpha_license_files)
    alpha = _add_package(
        npm_cache,
        node_modules,
        name="alpha",
        version="1.0.0",
        license_id=alpha_license,
        files=alpha_files,
        dependencies={"shared": "2.0.0"},
        symlink_member=alpha_symlink_member,
        tar_root=alpha_tar_root,
        second_root=alpha_second_root,
    )
    if alpha_lock_license is not None:
        alpha["entry"]["license"] = alpha_lock_license
    cache_files["alpha"] = alpha["cache_path"]
    builder = _add_package(
        npm_cache,
        node_modules,
        name="builder",
        version="3.0.0",
        license_id="MIT",
        files={"LICENSE": _MIT},
        dependencies={"shared": "2.0.0"},
        dev=True,
    )
    cache_files["builder"] = builder["cache_path"]
    shared = _add_package(
        npm_cache,
        node_modules,
        name="shared",
        version="2.0.0",
        license_id="ISC",
        files={"LICENSE": _ISC},
    )
    cache_files["shared"] = shared["cache_path"]
    package_json, package_lock = _write_source(
        source,
        {
            "node_modules/alpha": alpha["entry"],
            "node_modules/builder": builder["entry"],
            "node_modules/shared": shared["entry"],
        },
        dependencies={"alpha": "1.0.0"},
        dev_dependencies={"builder": "3.0.0"},
    )
    return _finish_fixture(
        root, source, npm_cache, node_modules, dist, package_json, package_lock, cache_files
    )


def _scope_fixture(
    root: Path,
    *,
    compatible_direct: bool = False,
    install_incompatible: bool = False,
    optional_direct: bool = True,
    shared_active: bool = False,
) -> _Fixture:
    source, npm_cache, node_modules, dist = _fixture_directories(root)
    alpha = _add_package(
        npm_cache,
        node_modules,
        name="alpha",
        version="1.0.0",
        license_id="MIT",
        files={"LICENSE": _MIT},
    )
    builder = _add_package(
        npm_cache,
        node_modules,
        name="builder",
        version="2.0.0",
        license_id="MIT",
        files={"LICENSE": _MIT},
        dependencies={"wasm-helper": "1.0.0"} if shared_active else None,
        dev=True,
    )
    platform = _add_package(
        npm_cache,
        node_modules,
        name="platform-binary",
        version="3.0.0",
        license_id="MIT",
        files={},
        dependencies={"wasm-helper": "1.0.0"},
        dev=True,
        optional=optional_direct,
        cpu_restrictions=["arm64" if compatible_direct else "x64"],
        install=install_incompatible,
        cache=install_incompatible,
    )
    helper = _add_package(
        npm_cache,
        node_modules,
        name="wasm-helper",
        version="1.0.0",
        license_id="MIT",
        files={},
        dev=True,
        optional=True,
        install=False,
        cache=False,
    )
    entries = {
        "node_modules/alpha": alpha["entry"],
        "node_modules/builder": builder["entry"],
        "node_modules/platform-binary": platform["entry"],
        "node_modules/wasm-helper": helper["entry"],
    }
    package_json, package_lock = _write_source(
        source,
        entries,
        dependencies={"alpha": "1.0.0"},
        dev_dependencies={"builder": "2.0.0", "platform-binary": "3.0.0"},
    )
    return _finish_fixture(
        root,
        source,
        npm_cache,
        node_modules,
        dist,
        package_json,
        package_lock,
        {
            "alpha": alpha["cache_path"],
            "builder": builder["cache_path"],
            "platform-binary": platform["cache_path"],
            "wasm-helper": helper["cache_path"],
        },
    )


def _missing_text_fixture(
    root: Path,
    *,
    include_stackback_license: bool = False,
) -> _Fixture:
    source, npm_cache, node_modules, dist = _fixture_directories(root)
    alpha = _add_package(
        npm_cache,
        node_modules,
        name="alpha",
        version="1.0.0",
        license_id="MIT",
        files={"LICENSE": _MIT},
    )
    stack_files = {
        "formatstack.js": _STACKBACK_SOURCE,
        "index.js": b'module.exports = require("./formatstack");\n',
    }
    if include_stackback_license:
        stack_files["LICENSE"] = _MIT
    stackback = _add_package(
        npm_cache,
        node_modules,
        name="stackback",
        version="0.0.2",
        license_id="MIT",
        files=stack_files,
        dev=True,
    )
    vite_plugin = _add_package(
        npm_cache,
        node_modules,
        name="vite-plugin-solid",
        version="2.11.12",
        license_id="MIT",
        files={
            "dist/esm/index.mjs": (
                b'export const fixture = "'
                + _VITE_LITERAL
                + b'";\nexport const standard = "'
                + _SHARED_STANDARD_LITERAL
                + b'";\n'
            )
        },
        dev=True,
    )
    package_json, package_lock = _write_source(
        source,
        {
            "node_modules/alpha": alpha["entry"],
            "node_modules/stackback": stackback["entry"],
            "node_modules/vite-plugin-solid": vite_plugin["entry"],
        },
        dependencies={"alpha": "1.0.0"},
        dev_dependencies={"stackback": "0.0.2", "vite-plugin-solid": "2.11.12"},
    )
    (dist / "assets/app.js").write_bytes(b'console.log("' + _SHARED_STANDARD_LITERAL + b'")\n')
    return _finish_fixture(
        root,
        source,
        npm_cache,
        node_modules,
        dist,
        package_json,
        package_lock,
        {
            "alpha": alpha["cache_path"],
            "stackback": stackback["cache_path"],
            "vite-plugin-solid": vite_plugin["cache_path"],
        },
    )


def _special_fixture(
    root: Path,
    *,
    omit_katex: str | None = None,
    omit_es_notice: bool = False,
) -> tuple[_Fixture, tuple[bytes, ...]]:
    source, npm_cache, node_modules, dist = _fixture_directories(root)
    cache_files: dict[str, Path] = {}
    entries: dict[str, dict[str, object]] = {}

    def add(name: str, version: str, license_id: str | None, files: dict[str, bytes]) -> None:
        captured = _add_package(
            npm_cache,
            node_modules,
            name=name,
            version=version,
            license_id=license_id,
            files=files,
        )
        entries[f"node_modules/{name}"] = captured["entry"]
        cache_files[name] = captured["cache_path"]

    add(
        "dompurify",
        "3.4.14",
        "(MPL-2.0 OR Apache-2.0)",
        {"LICENSE": _APACHE, "LICENSE-MPL": _MPL},
    )
    add("khroma", "2.1.0", None, {"license": _KHROMA_MIT})
    es_files = {"LICENSE": _MIT}
    if not omit_es_notice:
        es_files["NOTICE"] = _ES_NOTICE
    add("es-toolkit", "1.51.0", "MIT", es_files)
    katex_evidence = {
        "src/fonts/lib/Space.ttx": (
            b"Copyright (c) 2009-2010, Design Science\n"
            b"Copyright (c) 2014-2018 Khan Academy\n"
            b"Reserved Font Name Fixture\nSIL Open Font License, Version 1.1\n"
        ),
        "src/fonts/xbbold.mf": (
            b"Copyright 1995, 2009 American Mathematical Society\n"
            b"SIL Open Font License\nVersion 1.1\n"
        ),
        "src/stretchy.ts": b"Licensed under the SIL Open Font License, Version 1.1\n",
    }
    katex_files = {
        "LICENSE": _MIT,
        **katex_evidence,
        "dist/fonts/KaTeX_Main-Regular.ttf": b"ttf-font",
        "dist/fonts/KaTeX_Main-Regular.woff": b"woff-font",
        "dist/fonts/KaTeX_Main-Regular.woff2": b"woff2-font",
    }
    if omit_katex is not None:
        katex_files.pop(omit_katex)
    add("katex", "0.18.4", "MIT", katex_files)
    for extension in ("ttf", "woff", "woff2"):
        (dist / f"assets/KaTeX_Main-Regular-fixture.{extension}").write_bytes(
            katex_files[f"dist/fonts/KaTeX_Main-Regular.{extension}"]
        )
    direct = {
        path.removeprefix("node_modules/"): entry["version"] for path, entry in entries.items()
    }
    package_json, package_lock = _write_source(
        source, entries, dependencies=direct, dev_dependencies={}
    )
    fixture = _finish_fixture(
        root, source, npm_cache, node_modules, dist, package_json, package_lock, cache_files
    )
    attributions = tuple(
        contents for path, contents in katex_evidence.items() if path != omit_katex
    )
    return fixture, attributions


def _fixture_directories(root: Path) -> tuple[Path, Path, Path, Path]:
    source = root / "source"
    npm_cache = root / "npm-cache"
    node_modules = root / "node_modules"
    dist = root / "dist"
    for path in (source, npm_cache, node_modules):
        path.mkdir()
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_bytes(b"<!doctype html>\n")
    (dist / "assets/app.js").write_bytes(b"console.log('fixture')\n")
    return source, npm_cache, node_modules, dist


def _add_package(
    npm_cache: Path,
    node_modules: Path,
    *,
    name: str,
    version: str,
    license_id: str | None,
    files: dict[str, bytes],
    dependencies: dict[str, str] | None = None,
    optional_dependencies: dict[str, str] | None = None,
    package_metadata: dict[str, object] | None = None,
    dev: bool = False,
    optional: bool = False,
    os_restrictions: list[str] | None = None,
    cpu_restrictions: list[str] | None = None,
    install: bool = True,
    cache: bool = True,
    symlink_member: bool = False,
    tar_root: str = "package",
    second_root: bool = False,
) -> dict[str, object]:
    package_json: dict[str, object] = {"name": name, "version": version}
    if license_id is not None:
        package_json["license"] = license_id
    if dependencies:
        package_json["dependencies"] = dependencies
    if optional_dependencies:
        package_json["optionalDependencies"] = optional_dependencies
    if package_metadata:
        package_json.update(package_metadata)
    package_files = {"package.json": canonical_json_bytes(package_json), **files}
    if install:
        install_root = node_modules / PurePosixPath(name)
        for relative, contents in package_files.items():
            destination = install_root / PurePosixPath(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(contents)
    tarball = _npm_tarball(
        package_files,
        symlink_member=symlink_member,
        tar_root=tar_root,
        second_root=second_root,
    )
    raw_integrity = hashlib.sha512(tarball).digest()
    integrity = "sha512-" + base64.b64encode(raw_integrity).decode("ascii")
    encoded = raw_integrity.hex()
    cache_path = npm_cache / "_cacache/content-v2/sha512" / encoded[:2] / encoded[2:4] / encoded[4:]
    if cache:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(tarball)
    entry: dict[str, object] = {
        "integrity": integrity,
        "resolved": f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz",
        "version": version,
    }
    if license_id is not None:
        entry["license"] = license_id
    if dependencies:
        entry["dependencies"] = dependencies
    if optional_dependencies:
        entry["optionalDependencies"] = optional_dependencies
    if dev:
        entry["dev"] = True
    if optional:
        entry["optional"] = True
    if os_restrictions is not None:
        entry["os"] = list(os_restrictions)
    if cpu_restrictions is not None:
        entry["cpu"] = list(cpu_restrictions)
    return {"cache_path": cache_path, "entry": entry}


def _npm_tarball(
    files: dict[str, bytes],
    *,
    symlink_member: bool = False,
    tar_root: str = "package",
    second_root: bool = False,
) -> bytes:
    compressed = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=compressed, mode="wb", filename="", mtime=0) as zipped,
        tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        for relative, contents in sorted(files.items()):
            member = tarfile.TarInfo(f"{tar_root}/{relative}")
            member.mode = 0o644
            member.mtime = 0
            member.size = len(contents)
            member.uid = 0
            member.gid = 0
            member.uname = ""
            member.gname = ""
            archive.addfile(member, io.BytesIO(contents))
        if symlink_member:
            linked = tarfile.TarInfo(f"{tar_root}/linked-license")
            linked.type = tarfile.SYMTYPE
            linked.linkname = "LICENSE"
            linked.mode = 0o777
            linked.mtime = 0
            archive.addfile(linked)
        if second_root:
            extra = b"{}"
            member = tarfile.TarInfo("other/package.json")
            member.mode = 0o644
            member.mtime = 0
            member.size = len(extra)
            archive.addfile(member, io.BytesIO(extra))
    return compressed.getvalue()


def _write_source(
    source: Path,
    entries: dict[str, dict[str, object]],
    *,
    dependencies: dict[str, str],
    dev_dependencies: dict[str, str],
) -> tuple[bytes, bytes]:
    package = {
        "dependencies": dependencies,
        "devDependencies": dev_dependencies,
        "license": "AGPL-3.0-only",
        "name": "@branespace/shell-web",
        "version": "0.0.0",
    }
    lock = {
        "lockfileVersion": 3,
        "name": package["name"],
        "packages": {"": dict(package), **entries},
        "requires": True,
        "version": package["version"],
    }
    package_json = canonical_json_bytes(package)
    package_lock = canonical_json_bytes(lock)
    shell_web = source / "shell/web"
    shell_web.mkdir(parents=True)
    (shell_web / "package.json").write_bytes(package_json)
    (shell_web / "package-lock.json").write_bytes(package_lock)
    (source / "LICENSE").write_bytes(_PROJECT_LICENSE)
    (source / "docs/legal").mkdir(parents=True)
    (source / "docs/legal/COPYRIGHT").write_bytes(_PROJECT_COPYRIGHT)
    (source / "LICENSING.md").write_bytes(_PROJECT_LICENSING)
    (source / "docs/legal/NOTICE").write_bytes(_PROJECT_NOTICE)
    _git(source, "init", "--quiet")
    _git(source, "config", "maintenance.auto", "false")
    _git(source, "add", "--all")
    _git(
        source,
        "-c",
        "user.name=Branespace Test",
        "-c",
        "user.email=branespace-test@invalid.example",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--quiet",
        "--message",
        "exact legal source fixture",
    )
    return package_json, package_lock


def _finish_fixture(
    root: Path,
    source: Path,
    npm_cache: Path,
    node_modules: Path,
    dist: Path,
    package_json: bytes,
    package_lock: bytes,
    cache_files: dict[str, Path],
) -> _Fixture:
    return _Fixture(
        root=root,
        source_root=source.resolve(strict=True),
        npm_cache=npm_cache.resolve(strict=True),
        node_modules=node_modules.resolve(strict=True),
        dist=dist.resolve(strict=True),
        output=root / "legal-bundle",
        package_json=package_json,
        package_lock=package_lock,
        project_license=_PROJECT_LICENSE,
        project_copyright=_PROJECT_COPYRIGHT,
        project_licensing=_PROJECT_LICENSING,
        project_notice=_PROJECT_NOTICE,
        source_commit=_git(source, "rev-parse", "--verify", "HEAD^{commit}"),
        project_policy=_fixture_project_legal_policy(
            license_bytes=_PROJECT_LICENSE,
            copyright_bytes=_PROJECT_COPYRIGHT,
            licensing_bytes=_PROJECT_LICENSING,
            notice_bytes=_PROJECT_NOTICE,
        ),
        cache_files=cache_files,
    )


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ("/usr/bin/git", "-C", str(root), *arguments),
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


def _special_digest_policy() -> ExitStack:
    stack = ExitStack()
    stack.enter_context(patch.object(inventory, "DOMPURIFY_APACHE_SHA256", digest(_APACHE)))
    stack.enter_context(patch.object(inventory, "KHROMA_LICENSE_SHA256", digest(_KHROMA_MIT)))
    stack.enter_context(patch.object(inventory, "ES_TOOLKIT_NOTICE_SHA256", digest(_ES_NOTICE)))
    return stack


def _stackback_digest_policy() -> ExitStack:
    stack = ExitStack()
    stack.enter_context(
        patch.object(
            redistribution,
            "_STACKBACK_SOURCE_SHA256",
            digest(_STACKBACK_SOURCE),
        )
    )
    stack.enter_context(
        patch.object(redistribution, "_STACKBACK_SOURCE_SIZE", len(_STACKBACK_SOURCE))
    )
    stack.enter_context(patch.object(redistribution, "_V8_HEADER_SHA256", digest(_V8_BSD3_HEADER)))
    stack.enter_context(patch.object(redistribution, "_V8_HEADER_SIZE", len(_V8_BSD3_HEADER)))
    return stack


def _replace_with_symlink(path: Path, target: Path) -> None:
    path.unlink()
    path.symlink_to(target)


def _json(path: Path) -> dict[str, object]:
    return json.loads(path.read_bytes())


def _bundle_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
