"""Authenticated npm lock, package, and legal-policy model for Web Shell releases."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from tools.web_shell.legal.web_shell_legal_cache import (
    MAX_PACKAGE_BYTES,
    AuthenticatedTarball,
    capture_authenticated_tarball,
    integrity_bytes,
)
from tools.web_shell.legal.web_shell_legal_canvas import canvas_license_supplement
from tools.web_shell.legal.web_shell_legal_redistribution import (
    identity_evidence,
    missing_text_evidence,
    retain_probe_file,
)
from tools.web_shell.legal.web_shell_legal_support import (
    CaptureBudget,
    FileRecord,
    LegalInputError,
    TreeCapture,
    canonical_existing_path,
    capture_tree,
    digest,
    exact_keys,
    mapping,
    safe_string,
    sequence,
    strict_json,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OFL_LICENSE_PATH = REPOSITORY_ROOT / "docs/release/licenses/OFL-1.1.txt"
OFL_LICENSE_SHA256 = "sha256:7e65c60d3a0ea6ddf7050d352a5e6e20ad49f5deaae1bcffa3909150825bb62b"
KHROMA_LICENSE_SHA256 = "sha256:66b333b0f66759a0b710459e03f7029abe17f4358114a128d2c972e642961b49"
DOMPURIFY_APACHE_SHA256 = "sha256:cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
ES_TOOLKIT_NOTICE_SHA256 = "sha256:11ee5e3bce9b0a4dde7f73811caf98978e710228d891c3111ad8ef8d7d2a916f"
ALLOWED_LICENSES = frozenset(
    {
        "0BSD",
        "Apache-2.0",
        "BlueOak-1.0.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "CC-BY-4.0",
        "CC0-1.0",
        "ISC",
        "MIT",
        "MIT-0",
        "MPL-2.0",
        "OFL-1.1",
        "Unlicense",
    }
)
SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")
_DOMPURIFY_DECLARED = "(MPL-2.0 OR Apache-2.0)"
_KATEX_VERSIONS = frozenset({"0.16.47", "0.18.4"})
_NPM_NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*\Z")
_THIRD_PARTY_NOTICE_NAME = re.compile(
    r"third[-_]?party[-_]?notice(?:s|[-_]?text)?(?:\.(?:md|txt))?\Z"
)
_LICENSE_MARKERS = {
    "0BSD": (b"Permission to use, copy, modify", b'THE SOFTWARE IS PROVIDED "AS IS"'),
    "Apache-2.0": (b"Apache License", b"Version 2.0"),
    "BlueOak-1.0.0": (b"Blue Oak Model License", b"Version 1.0.0"),
    "BSD-2-Clause": (
        b"Redistribution and use in source and binary forms",
        b'PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"',
    ),
    "BSD-3-Clause": (
        b"Redistribution and use in source and binary forms",
        b"endorse or promote products",
    ),
    "CC-BY-4.0": (b"Creative Commons Attribution 4.0 International Public License",),
    "CC0-1.0": (b"CC0 1.0 Universal",),
    "ISC": (b"Permission to use, copy, modify", b'THE SOFTWARE IS PROVIDED "AS IS"'),
    "MIT": (b"Permission is hereby granted, free of charge", b"THE SOFTWARE IS PROVIDED"),
    "MIT-0": (b"Permission is hereby granted, free of charge", b"THE SOFTWARE IS PROVIDED"),
    "MPL-2.0": (b"Mozilla Public License", b"2.0"),
    "Unlicense": (b"free and unencumbered software released into the public domain",),
}
_KATEX_EVIDENCE = {
    "src/fonts/lib/Space.ttx": (
        b"Copyright (c) 2009-2010, Design Science",
        b"Copyright (c) 2014-2018 Khan Academy",
        b"Reserved Font Name",
        b"SIL Open Font License, Version 1.1",
    ),
    "src/fonts/xbbold.mf": (
        b"Copyright 1995, 2009 American Mathematical Society",
        b"SIL Open Font License",
        b"Version 1.1",
    ),
    "src/stretchy.ts": (b"Licensed under the SIL Open Font License, Version 1.1",),
}


@dataclass(frozen=True, slots=True)
class LockModel:
    entries: dict[str, dict[str, object]]
    all_paths: tuple[str, ...]
    production_paths: tuple[str, ...]
    build_paths: tuple[str, ...]
    build_only_paths: tuple[str, ...]
    dependencies: dict[str, tuple[str, ...]]
    root_name: str
    root_version: str
    root_license: str
    root_production_dependencies: tuple[str, ...]
    root_build_dependencies: tuple[str, ...]
    required_dependencies: dict[str, tuple[str, ...]]
    root_required_dependencies: tuple[str, ...]

    def scope(self, lock_path: str) -> str:
        production = lock_path in self.production_paths
        build = lock_path in self.build_paths
        if production and build:
            return "production_and_build"
        return "production" if production else "build_only"


@dataclass(frozen=True, slots=True)
class PackageCapture:
    packages: tuple[dict[str, object], ...]
    legal_texts: dict[str, bytes]
    font_records: tuple[FileRecord, ...]
    cache_records: tuple[dict[str, object], ...]
    install_records: tuple[dict[str, object], ...]


@dataclass(frozen=True, slots=True)
class _PackageEvidence:
    record: dict[str, object]
    texts: tuple[bytes, ...]
    font_records: tuple[FileRecord, ...]


def load_lock(contents: bytes, package_json_contents: bytes) -> LockModel:
    value = strict_json(contents, role="Web Shell package lock")
    source = strict_json(package_json_contents, role="Web Shell package.json")
    if value.get("lockfileVersion") != 3 or value.get("requires") is not True:
        raise LegalInputError("Web Shell package lock must use exact npm lockfile version 3")
    packages = mapping(value.get("packages"), role="package-lock packages")
    root = mapping(packages.get(""), role="package-lock root package")
    root_name = safe_string(source.get("name"), role="Web Shell package name")
    root_version = safe_string(source.get("version"), role="Web Shell package version")
    root_license = safe_string(source.get("license"), role="Web Shell package license")
    if root_license != "AGPL-3.0-only":
        raise LegalInputError("Web Shell package license must be AGPL-3.0-only")
    if value.get("name") != root_name or value.get("version") != root_version:
        raise LegalInputError("package-lock top-level identity differs from package.json")
    for field in ("name", "version"):
        if root.get(field) != source.get(field):
            raise LegalInputError("package-lock root identity differs from package.json")
    if root.get("license") != root_license:
        raise LegalInputError("package-lock root license differs from package.json")
    for field in ("dependencies", "optionalDependencies", "devDependencies"):
        if _dependency_mapping(root, field, role="package-lock root") != _dependency_mapping(
            source, field, role="package.json"
        ):
            raise LegalInputError(f"package-lock root {field} differs from package.json")

    entries: dict[str, dict[str, object]] = {}
    production_flags: set[str] = set()
    for path, raw in packages.items():
        if path == "":
            continue
        if type(path) is not str or not _valid_lock_path(path):
            raise LegalInputError("package-lock contains an ambiguous install path")
        entry = mapping(raw, role=f"package-lock entry {path}")
        for flag in ("dev", "devOptional", "optional", "peer"):
            if flag in entry and type(entry[flag]) is not bool:
                raise LegalInputError(f"package-lock {flag} flag is ambiguous")
        if "link" in entry:
            raise LegalInputError("package-lock link aliases are not allowed")
        safe_string(entry.get("version"), role=f"{path} version")
        _registry_url(entry.get("resolved"), role=f"{path} resolved URL")
        _integrity(entry.get("integrity"), role=f"{path} integrity")
        entries[path] = entry
        if not entry.get("dev", False) and not entry.get("devOptional", False):
            production_flags.add(path)

    dependencies = _all_dependencies(entries)
    root_production = _root_paths(root, entries, ("dependencies", "optionalDependencies"))
    root_build = _root_paths(root, entries, ("devDependencies",))
    all_reached = _reachable(set(root_production) | set(root_build), dependencies)
    if all_reached != set(entries):
        raise LegalInputError("package-lock contains an unreachable or incomplete package graph")
    production_reached = _reachable(set(root_production), dependencies)
    if production_reached != production_flags:
        raise LegalInputError("package-lock production flags and dependency graph disagree")
    if any(
        dependency not in production_reached
        for path in production_reached
        for dependency in dependencies[path]
    ):
        raise LegalInputError("production dependency graph crosses into build-only packages")
    build_reached = _reachable(set(root_build), dependencies)
    build_only = set(entries) - production_reached
    return LockModel(
        entries=entries,
        all_paths=tuple(sorted(entries)),
        production_paths=tuple(sorted(production_reached)),
        build_paths=tuple(sorted(build_reached)),
        build_only_paths=tuple(sorted(build_only)),
        dependencies={path: tuple(sorted(values)) for path, values in dependencies.items()},
        root_name=root_name,
        root_version=root_version,
        root_license=root_license,
        root_production_dependencies=tuple(sorted(root_production)),
        root_build_dependencies=tuple(sorted(root_build)),
        required_dependencies={
            path: tuple(sorted(_required_paths(path, entry, entries)))
            for path, entry in entries.items()
        },
        root_required_dependencies=tuple(
            sorted(
                _required_paths("", root, entries)
                | _root_paths(root, entries, ("devDependencies",))
            )
        ),
    )


def capture_packages(
    npm_cache: Path,
    node_modules: Path,
    lock: LockModel,
    *,
    authenticated_paths: Sequence[str],
    dist: TreeCapture,
    ofl_bytes: bytes,
) -> PackageCapture:
    npm_cache = canonical_existing_path(npm_cache, role="Web Shell npm cache")
    node_modules = canonical_existing_path(node_modules, role="Web Shell node_modules")
    budget = CaptureBudget(maximum_files=200_000, maximum_bytes=1024 * 1024 * 1024)
    seen_inodes: set[tuple[int, int]] = set()
    texts: dict[str, bytes] = {}
    records: list[dict[str, object]] = []
    cache_records: list[dict[str, object]] = []
    install_records: list[dict[str, object]] = []
    all_fonts: list[FileRecord] = []
    authenticated = tuple(authenticated_paths)
    if authenticated != tuple(sorted(set(authenticated))) or any(
        path not in lock.entries for path in authenticated
    ):
        raise LegalInputError("authenticated npm package paths are invalid")
    authenticated_set = set(authenticated)
    for lock_path in authenticated:
        entry = lock.entries[lock_path]
        integrity = _integrity(entry.get("integrity"), role=f"{lock_path} integrity")
        tarball = capture_authenticated_tarball(
            npm_cache,
            integrity=integrity,
            role=f"npm cache tarball {lock_path}",
            retain=_retain_package_file,
        )
        evidence = _package_evidence(
            lock_path,
            entry,
            tuple(
                dependency
                for dependency in lock.dependencies[lock_path]
                if dependency in authenticated_set
            ),
            lock.scope(lock_path),
            tarball,
            dist=dist,
            ofl_bytes=ofl_bytes,
            license_source_loader=lambda name, version, tarball=tarball: canvas_license_supplement(
                name,
                version,
                tarball,
                npm_cache=npm_cache,
                entries=lock.entries,
                authenticated_paths=authenticated_set,
            ),
            probe_loader=lambda entry=entry, lock_path=lock_path: capture_authenticated_tarball(
                npm_cache,
                integrity=_integrity(entry.get("integrity"), role=f"{lock_path} probe integrity"),
                role=f"npm cache dist-probe tarball {lock_path}",
                retain=retain_probe_file,
            ),
        )
        records.append(evidence.record)
        cache_records.append(
            tarball.cache_record(
                lock_path=lock_path,
                name=evidence.record["name"],
                version=evidence.record["version"],
                resolved=evidence.record["resolved"],
                scope=evidence.record["scope"],
            )
        )
        install_records.append(
            _validate_installed_package(
                node_modules,
                lock_path,
                tarball,
                name=evidence.record["name"],
                version=evidence.record["version"],
                scope=evidence.record["scope"],
                budget=budget,
                seen_inodes=seen_inodes,
            )
        )
        for contents in evidence.texts:
            text_digest = digest(contents)
            previous = texts.setdefault(text_digest, contents)
            if previous != contents:
                raise LegalInputError("SHA-256 collision in Web Shell legal texts")
        all_fonts.extend(evidence.font_records)
    return PackageCapture(
        packages=tuple(records),
        legal_texts=texts,
        font_records=tuple(all_fonts),
        cache_records=tuple(cache_records),
        install_records=tuple(install_records),
    )


def validate_katex_dist(
    dist: TreeCapture,
    package_fonts: Sequence[FileRecord],
    packages: Sequence[Mapping[str, object]],
) -> None:
    dist_fonts = tuple(
        record
        for record in dist.files
        if PurePosixPath(record.path).name.startswith("KaTeX_")
        and PurePosixPath(record.path).suffix in {".otf", ".ttf", ".woff", ".woff2"}
    )
    has_katex = any(
        package["name"] == "katex" and package["scope"] != "build_only" for package in packages
    )
    if has_katex and not dist_fonts:
        raise LegalInputError("Web Shell dist omits expected KaTeX font evidence")
    if dist_fonts and not has_katex:
        raise LegalInputError("Web Shell dist contains KaTeX fonts without a production package")
    for shipped in dist_fonts:
        shipped_path = PurePosixPath(shipped.path)
        if not any(
            shipped.sha256 == source.sha256
            and shipped_path.suffix == PurePosixPath(source.path).suffix
            and shipped_path.name.startswith(f"{PurePosixPath(source.path).stem}-")
            for source in package_fonts
        ):
            raise LegalInputError("Web Shell dist contains an unbound KaTeX font")
    if dist_fonts and not {".ttf", ".woff", ".woff2"}.issubset(
        {PurePosixPath(record.path).suffix for record in dist_fonts}
    ):
        raise LegalInputError("Web Shell dist KaTeX font-format coverage is incomplete")


def text_path(contents: bytes) -> str:
    return text_path_from_digest(digest(contents))


def text_path_from_digest(sha256: str) -> str:
    return f"licenses/{sha256[7:]}.txt"


def _package_evidence(
    lock_path: str,
    entry: Mapping[str, object],
    dependencies: Sequence[str],
    scope: str,
    tarball: AuthenticatedTarball,
    *,
    dist: TreeCapture,
    ofl_bytes: bytes,
    probe_loader: Callable[[], AuthenticatedTarball],
    license_source_loader: Callable[[str, str], tuple[bytes, bytes] | None],
) -> _PackageEvidence:
    package_json = strict_json(tarball.retained["package.json"], role=f"{lock_path} package.json")
    name = safe_string(package_json.get("name"), role=f"{lock_path} name")
    version = safe_string(package_json.get("version"), role=f"{lock_path} version")
    if name != _installed_name(lock_path) or version != entry.get("version"):
        raise LegalInputError(f"authenticated npm tarball and lock identities differ: {lock_path}")
    declared = entry.get("license")
    if package_json.get("license") != declared:
        raise LegalInputError(f"npm lock and authenticated tarball licenses differ: {lock_path}")
    concluded = _concluded_license(name, version, declared)
    selected_license = _select_license_text(name, version, concluded, tarball)
    license_provenance = None
    if selected_license is None:
        supplement = license_source_loader(name, version)
        if supplement is not None:
            selected_license, license_provenance = supplement
    license_texts = [] if selected_license is None else [selected_license]
    notice_texts = list(_notice_texts(name, version, tarball))
    attribution_texts: list[bytes] = [] if license_provenance is None else [license_provenance]
    redistribution_evidence = (
        ["lock:production_closure"]
        if scope != "build_only"
        else list(identity_evidence(name, dist))
    )
    if scope == "build_only" and (
        selected_license is None or (name == "stackback" and version == "0.0.2")
    ):
        probe_evidence, embedded_attributions = missing_text_evidence(
            name,
            version,
            probe_loader(),
            dist,
        )
        redistribution_evidence = sorted({*redistribution_evidence, *probe_evidence})
        attribution_texts.extend(embedded_attributions)
    redistributed = scope != "build_only" or bool(redistribution_evidence)
    if selected_license is None and redistributed:
        raise LegalInputError(
            "npm package license text is missing or ambiguous for production or "
            f"redistributed material: {name}@{version}"
        )
    if attribution_texts and name == "stackback" and version == "0.0.2":
        concluded = "MIT AND BSD-3-Clause"
    fonts: tuple[FileRecord, ...] = ()
    if name == "katex":
        if selected_license is None:
            raise LegalInputError("KaTeX package omits its MIT license text")
        attribution_texts = list(_validate_katex_package(version, tarball))
        license_texts.append(ofl_bytes)
        concluded = "MIT AND OFL-1.1"
        fonts = tuple(
            record
            for record in tarball.files
            if record.path.startswith("dist/fonts/KaTeX_")
            and PurePosixPath(record.path).suffix in {".otf", ".ttf", ".woff", ".woff2"}
        )
    record = {
        "attribution_texts": sorted(text_path(contents) for contents in attribution_texts),
        "concluded_license": concluded,
        "declared_license": declared if type(declared) is str else "NOASSERTION",
        "dependencies": list(dependencies),
        "integrity": _integrity(entry.get("integrity"), role=f"{lock_path} integrity"),
        "license_texts": sorted(text_path(contents) for contents in license_texts),
        "lock_path": lock_path,
        "name": name,
        "notice_texts": sorted(text_path(contents) for contents in notice_texts),
        "resolved": _registry_url(entry.get("resolved"), role=f"{lock_path} resolved URL"),
        "redistributed": redistributed,
        "redistribution_evidence": sorted(redistribution_evidence),
        "scope": scope,
        "spdx_id": _spdx_id(lock_path),
        "tarball_sha256": tarball.tarball_sha256,
        "tarball_tree_sha256": tarball.tree_sha256,
        "version": version,
    }
    return _PackageEvidence(
        record,
        tuple([*license_texts, *notice_texts, *attribution_texts]),
        fonts,
    )


def _validate_installed_package(
    node_modules: Path,
    lock_path: str,
    tarball: AuthenticatedTarball,
    *,
    name: str,
    version: str,
    scope: str,
    budget: CaptureBudget,
    seen_inodes: set[tuple[int, int]],
) -> dict[str, object]:
    root = node_modules / PurePosixPath(lock_path).relative_to("node_modules")
    if not os.path.lexists(root):
        raise LegalInputError(f"authenticated installed npm package is missing: {lock_path}")
    capture = capture_tree(
        root,
        role=f"installed npm package {lock_path}",
        skip_root_node_modules=True,
        budget=budget,
        seen_inodes=seen_inodes,
        # Installed native dependencies obey the same package bound as the
        # authenticated archive; the default bound is for input documents.
        maximum_file_bytes=MAX_PACKAGE_BYTES,
    )
    if capture.files != tarball.files:
        raise LegalInputError(
            f"installed npm package differs from authenticated tarball: {lock_path}"
        )
    return {
        "file_count": len(capture.files),
        "installed": True,
        "lock_path": lock_path,
        "name": name,
        "scope": scope,
        "total_bytes": capture.total_bytes,
        "tree_sha256": capture.tree_sha256,
        "version": version,
    }


def _concluded_license(name: str, version: str, declared: object) -> str:
    if name == "khroma" and version == "2.1.0" and declared is None:
        return "MIT"
    if name == "dompurify" and version == "3.4.14" and declared == _DOMPURIFY_DECLARED:
        return "Apache-2.0"
    if type(declared) is not str or declared not in ALLOWED_LICENSES:
        category = (
            "GPL-family" if type(declared) is str and "GPL" in declared.upper() else "unknown"
        )
        raise LegalInputError(
            f"{category} npm license is not explicitly policy-allowed: {declared!r}"
        )
    return declared


def _select_license_text(
    name: str,
    version: str,
    concluded: str,
    tarball: AuthenticatedTarball,
) -> bytes | None:
    if name == "dompurify" and version == "3.4.14":
        contents = tarball.retained.get("LICENSE", b"")
        if digest(contents) != DOMPURIFY_APACHE_SHA256 or not _license_matches(
            "Apache-2.0", contents
        ):
            raise LegalInputError("DOMPurify Apache-2.0 license choice is not exact")
        return contents
    if name == "khroma" and version == "2.1.0":
        contents = tarball.retained.get("license", b"")
        if digest(contents) != KHROMA_LICENSE_SHA256 or not _license_matches("MIT", contents):
            raise LegalInputError("khroma MIT license is not verified from exact tarball bytes")
        return contents
    named = [
        contents
        for path, contents in tarball.retained.items()
        if len(PurePosixPath(path).parts) == 1 and _is_license_filename(PurePosixPath(path).name)
    ]
    candidates = {contents for contents in named if _license_matches(concluded, contents)}
    if not candidates and concluded == "MIT":
        candidates = {
            contents
            for contents in _readme_license_sections(tarball)
            if _license_matches("MIT", contents)
        }
    if len(candidates) > 1 or (named and not candidates):
        raise LegalInputError(f"npm package license text is missing or ambiguous: {name}@{version}")
    return candidates.pop() if candidates else None


def _notice_texts(
    name: str,
    version: str,
    tarball: AuthenticatedTarball,
) -> tuple[bytes, ...]:
    notices = tuple(
        contents
        for path, contents in sorted(tarball.retained.items())
        if len(PurePosixPath(path).parts) == 1
        and _is_notice_filename(PurePosixPath(path).name)
        and _valid_legal_text(contents)
    )
    if name == "es-toolkit" and (
        version != "1.51.0" or len(notices) != 1 or digest(notices[0]) != ES_TOOLKIT_NOTICE_SHA256
    ):
        raise LegalInputError("es-toolkit NOTICE coverage is missing or differs from policy")
    return notices


def _validate_katex_package(
    version: str,
    tarball: AuthenticatedTarball,
) -> tuple[bytes, ...]:
    if version not in _KATEX_VERSIONS:
        raise LegalInputError("KaTeX version requires an explicit OFL policy review")
    texts: list[bytes] = []
    for path, markers in _KATEX_EVIDENCE.items():
        contents = tarball.retained.get(path, b"")
        if not contents or any(marker not in contents for marker in markers):
            raise LegalInputError(f"KaTeX OFL attribution evidence is incomplete: {path}")
        texts.append(contents)
    extensions = {
        PurePosixPath(record.path).suffix
        for record in tarball.files
        if record.path.startswith("dist/fonts/KaTeX_")
    }
    if not {".ttf", ".woff", ".woff2"}.issubset(extensions):
        raise LegalInputError("KaTeX package font evidence is incomplete")
    return tuple(texts)


def _retain_package_file(path: str) -> bool:
    pure = PurePosixPath(path)
    if path in _KATEX_EVIDENCE:
        return True
    if len(pure.parts) != 1:
        return False
    folded = pure.name.casefold()
    return (
        pure.name == "package.json"
        or folded in {"readme", "readme.md", "readme.txt"}
        or _is_license_filename(pure.name)
        or _is_notice_filename(pure.name)
    )


def _is_license_filename(name: str) -> bool:
    folded = name.casefold()
    return folded in {
        "copying",
        "copying.md",
        "copying.txt",
        "licence",
        "licence.md",
        "licence.txt",
        "license",
        "license.md",
        "license.txt",
    } or bool(re.fullmatch(r"(?:copying|licen[cs]e)-[a-z0-9+_-]+(?:\.(?:md|txt))?", folded))


def _is_notice_filename(name: str) -> bool:
    folded = name.casefold()
    return folded in {
        "copyright",
        "copyright.md",
        "copyright.txt",
        "notice",
        "notice.md",
        "notice.txt",
    } or bool(
        re.fullmatch(r"(?:copyright|notice)-[a-z0-9+_-]+(?:\.(?:md|txt))?", folded)
        or _THIRD_PARTY_NOTICE_NAME.fullmatch(folded)
    )


def _license_matches(license_id: str, contents: bytes) -> bool:
    markers = _LICENSE_MARKERS.get(license_id)
    return _valid_legal_text(contents) and (
        markers is None or all(marker in contents for marker in markers)
    )


def _valid_legal_text(contents: bytes) -> bool:
    if not contents or b"\x00" in contents or len(contents) > 16 * 1024 * 1024:
        return False
    try:
        contents.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _readme_license_sections(tarball: AuthenticatedTarball) -> list[bytes]:
    sections: list[bytes] = []
    for path, contents in tarball.retained.items():
        if PurePosixPath(path).name.casefold() in {"readme", "readme.md", "readme.txt"}:
            match = re.search(rb"(?m)^## License\s*\r?\n", contents)
            if match is not None:
                sections.append(contents[match.end() :].lstrip(b"\r\n"))
    return sections


def _all_dependencies(entries: Mapping[str, dict[str, object]]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for path, entry in entries.items():
        result[path] = set()
        peer_meta = mapping(entry.get("peerDependenciesMeta", {}), role=f"{path} peer metadata")
        for field in ("dependencies", "optionalDependencies", "peerDependencies"):
            dependencies = _dependency_mapping(entry, field, role=path)
            for name in dependencies:
                optional_peer = field == "peerDependencies" and _peer_is_optional(peer_meta, name)
                resolved = _resolve_dependency(path, name, entries)
                if resolved is None:
                    if field == "optionalDependencies" or optional_peer:
                        continue
                    raise LegalInputError(f"lock dependency cannot resolve: {path} -> {name}")
                result[path].add(resolved)
    return result


def _required_paths(
    path: str, entry: Mapping[str, object], entries: Mapping[str, dict[str, object]]
) -> set[str]:
    """Preserve mandatory edges instead of trusting a package's optional flag."""
    optional = _dependency_mapping(entry, "optionalDependencies", role=path or "root")
    peer_meta = mapping(entry.get("peerDependenciesMeta", {}), role="peer metadata")
    required = set(_dependency_mapping(entry, "dependencies", role=path or "root")) - set(optional)
    required.update(
        name
        for name in _dependency_mapping(entry, "peerDependencies", role=path or "root")
        if name not in optional and not _peer_is_optional(peer_meta, name)
    )
    result = set()
    for name in required:
        resolved = _resolve_dependency(path, name, entries)
        if resolved is None:
            raise LegalInputError("required dependency is absent from the package lock")
        result.add(resolved)
    return result


def _root_paths(
    root: Mapping[str, object],
    entries: Mapping[str, dict[str, object]],
    fields: Sequence[str],
) -> set[str]:
    result: set[str] = set()
    for field in fields:
        for name in _dependency_mapping(root, field, role="root"):
            path = f"node_modules/{name}"
            if path not in entries:
                raise LegalInputError(f"root dependency is absent from package-lock: {name}")
            result.add(path)
    return result


def _reachable(roots: set[str], dependencies: Mapping[str, set[str]]) -> set[str]:
    reached: set[str] = set()
    queue = list(roots)
    while queue:
        path = queue.pop()
        if path in reached:
            continue
        if path not in dependencies:
            raise LegalInputError(f"lock graph points outside its package inventory: {path}")
        reached.add(path)
        queue.extend(dependencies[path])
    return reached


def _dependency_mapping(
    value: Mapping[str, object],
    field: str,
    *,
    role: str,
) -> dict[str, str]:
    raw = mapping(value.get(field, {}), role=f"{role} {field}")
    result: dict[str, str] = {}
    for name, requested in raw.items():
        if type(name) is not str or _NPM_NAME.fullmatch(name) is None:
            raise LegalInputError(f"{role} contains an invalid dependency name")
        result[name] = safe_string(requested, role=f"{role} dependency request")
    return result


def _peer_is_optional(metadata: Mapping[str, object], name: str) -> bool:
    if name not in metadata:
        return False
    value = mapping(metadata[name], role=f"peer metadata for {name}")
    exact_keys(value, {"optional"}, role=f"peer metadata for {name}")
    if type(value["optional"]) is not bool:
        raise LegalInputError("peer dependency optional flag is ambiguous")
    return value["optional"]


def _resolve_dependency(
    lock_path: str,
    name: str,
    entries: Mapping[str, object],
) -> str | None:
    ancestor = PurePosixPath(lock_path)
    while True:
        candidate = (ancestor / "node_modules" / name).as_posix()
        if candidate in entries:
            return candidate
        parent = ancestor.parent
        if parent.name == "node_modules":
            parent = parent.parent
        ancestor = parent
        if not ancestor.parts:
            candidate = (PurePosixPath("node_modules") / name).as_posix()
            return candidate if candidate in entries else None


def _valid_lock_path(path: str) -> bool:
    if not path.isascii() or "\\" in path:
        return False
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or pure.as_posix() != path
        or not pure.parts
        or pure.parts[0] != "node_modules"
    ):
        return False
    try:
        _installed_name(path)
    except LegalInputError:
        return False
    return True


def _installed_name(lock_path: str) -> str:
    parts = PurePosixPath(lock_path).parts
    if len(parts) >= 3 and parts[-3] == "node_modules" and parts[-2].startswith("@"):
        name = f"{parts[-2]}/{parts[-1]}"
    elif len(parts) >= 2 and parts[-2] == "node_modules":
        name = parts[-1]
    else:
        raise LegalInputError("npm install path is ambiguous")
    if _NPM_NAME.fullmatch(name) is None:
        raise LegalInputError("npm install path contains an invalid package name")
    return name


def _registry_url(value: object, *, role: str) -> str:
    text = safe_string(value, role=role)
    parsed = urlsplit(text)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "registry.npmjs.org"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith(".tgz")
    ):
        raise LegalInputError(f"{role} is not an exact public npm tarball URL")
    return text


def _integrity(value: object, *, role: str) -> str:
    if type(value) is not str:
        raise LegalInputError(f"{role} is not exact SHA-512")
    integrity_bytes(value)
    return value


def _spdx_id(lock_path: str) -> str:
    return f"SPDXRef-Package-{hashlib.sha256(lock_path.encode('ascii')).hexdigest()[:24]}"


def _path_list(value: object, *, role: str) -> list[str]:
    raw = sequence(value, role=role)
    if any(type(item) is not str for item in raw) or raw != sorted(set(raw)):
        raise LegalInputError(f"{role} is not a canonical path list")
    if any(re.fullmatch(r"licenses/[0-9a-f]{64}\.txt", item) is None for item in raw):
        raise LegalInputError(f"{role} contains an unsafe path")
    return raw
