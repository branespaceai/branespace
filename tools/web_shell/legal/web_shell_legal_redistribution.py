"""Bounded browser-dist content model for build-only legal classification."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from tools.web_shell.legal.web_shell_legal_cache import AuthenticatedTarball
from tools.web_shell.legal.web_shell_legal_support import (
    FileRecord,
    LegalInputError,
    TreeCapture,
    capture_tree,
    digest,
    exact_keys,
    mapping,
    record_tree_digest,
    safe_string,
    sequence,
)

DIST_CONTENT_MODEL_ID = "branespace.web_shell_bounded_dist_content_scan.v1"
DIST_CONTENT_MODEL_LIMITATION = (
    "Exact package identities, embedded headers, complete retained source files, and "
    "literal fingerprints are scanned across exact dist bytes; this is not semantic or "
    "cryptographic proof against arbitrary transformed fragments."
)

_PROBE_SUFFIXES = frozenset({".cjs", ".css", ".js", ".jsx", ".mjs", ".ts", ".tsx"})
_LITERAL = re.compile(rb'"([^"\r\n]{48,512})"|\'([^\'\r\n]{48,512})\'|`([^`\r\n]{48,512})`')
_STACKBACK_SOURCE_SHA256 = "sha256:3c1191bd7094a36098418e7d1606e2a49e7ee25b5ddee54b0b2514ea1a43b8a7"
_STACKBACK_SOURCE_SIZE = 2360
_V8_HEADER_SHA256 = "sha256:b154c4cabeeb587f5cc63a41d0551ae69504460762d189a72ae141558ec5d184"
_V8_HEADER_SIZE = 1597
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}\Z")


def capture_dist(root: Path) -> TreeCapture:
    """Capture every exact dist byte so the bounded scan has no file-type blind spot."""

    return capture_tree(root, role="Web Shell dist", retain=lambda _: True)


def retain_probe_file(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in _PROBE_SUFFIXES


def identity_evidence(name: str, dist: TreeCapture) -> tuple[str, ...]:
    marker = name.encode("utf-8")
    return tuple(
        f"dist:{path}:package_identity"
        for path, contents in dist.retained.items()
        if marker in contents
    )


def missing_text_evidence(
    name: str,
    version: str,
    tarball: AuthenticatedTarball,
    dist: TreeCapture,
) -> tuple[tuple[str, ...], tuple[bytes, ...]]:
    """Find exact evidence that a no-text build dependency entered browser output."""

    evidence = set(identity_evidence(name, dist))
    attribution: list[bytes] = []
    for source_path, source in sorted(tarball.retained.items()):
        if len(source) > 4 * 1024 * 1024:
            raise LegalInputError(
                f"build-only dist probe source exceeds its bound: {name}@{version}"
            )
        if len(source) >= 64:
            for dist_path, output in dist.retained.items():
                if source in output:
                    evidence.add(f"dist:{dist_path}:complete_source:{source_path}")
        literals = _literal_fingerprints(source)
        for dist_path, output in dist.retained.items():
            if any(literal in output for literal in literals):
                evidence.add(f"dist:{dist_path}:source_literal:{source_path}")

    if name == "stackback" and version == "0.0.2":
        header = _stackback_v8_header(tarball)
        matched = False
        for dist_path, output in dist.retained.items():
            if header in output:
                evidence.add(f"dist:{dist_path}:embedded_v8_bsd3_header")
                matched = True
        if matched:
            attribution.append(header)
    return tuple(sorted(evidence)), tuple(attribution)


def scan_record(
    dist: TreeCapture,
    packages: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    matched = sorted(
        package["lock_path"]
        for package in packages
        if package["scope"] == "build_only" and package["redistributed"] is True
    )
    retained_records = tuple(
        FileRecord(path, len(contents), digest(contents))
        for path, contents in dist.retained.items()
    )
    if tuple(record.path for record in retained_records) != tuple(dist.retained):
        raise LegalInputError("dist content scan inventory is noncanonical")
    return {
        "limitation": DIST_CONTENT_MODEL_LIMITATION,
        "matched_build_only_packages": matched,
        "model_id": DIST_CONTENT_MODEL_ID,
        "scanned_file_count": len(retained_records),
        "scanned_tree_sha256": record_tree_digest(retained_records),
    }


def validate_scan_record(
    value: object,
    packages: Sequence[Mapping[str, object]],
    *,
    dist_tree_sha256: str,
) -> dict[str, object]:
    record = mapping(value, role="dist content scan")
    exact_keys(
        record,
        {
            "limitation",
            "matched_build_only_packages",
            "model_id",
            "scanned_file_count",
            "scanned_tree_sha256",
        },
        role="dist content scan",
    )
    matched = sequence(record["matched_build_only_packages"], role="matched build-only packages")
    expected = sorted(
        package["lock_path"]
        for package in packages
        if package["scope"] == "build_only" and package["redistributed"] is True
    )
    if (
        record["model_id"] != DIST_CONTENT_MODEL_ID
        or record["limitation"] != DIST_CONTENT_MODEL_LIMITATION
        or matched != expected
        or any(type(path) is not str for path in matched)
        or type(record["scanned_file_count"]) is not int
        or not 0 < record["scanned_file_count"] <= 100_000
        or not _SHA256.fullmatch(str(record["scanned_tree_sha256"]))
        or record["scanned_tree_sha256"] != dist_tree_sha256
    ):
        raise LegalInputError("dist content scan record differs from closed policy")
    return record


def validate_evidence(value: object, *, redistributed: bool, scope: str) -> list[str]:
    evidence = sequence(value, role="package redistribution evidence")
    if any(type(item) is not str or len(item) > 4096 for item in evidence) or evidence != sorted(
        set(evidence)
    ):
        raise LegalInputError("package redistribution evidence is noncanonical")
    if scope == "build_only":
        if redistributed is not bool(evidence):
            raise LegalInputError("build-only package redistribution state differs")
    elif redistributed is not True or evidence != ["lock:production_closure"]:
        raise LegalInputError("production package redistribution state differs")
    for item in evidence:
        safe_string(item, role="package redistribution evidence")
    return evidence


def _literal_fingerprints(contents: bytes) -> tuple[bytes, ...]:
    fingerprints: set[bytes] = set()
    for match in _LITERAL.finditer(contents):
        value = next(group for group in match.groups() if group is not None)
        if all(byte in b"\t " or 0x20 <= byte <= 0x7E for byte in value):
            fingerprints.add(value)
    if len(fingerprints) > 4096:
        raise LegalInputError("build-only dist probe has too many literal fingerprints")
    return tuple(sorted(fingerprints))


def _stackback_v8_header(tarball: AuthenticatedTarball) -> bytes:
    source = tarball.retained.get("formatstack.js", b"")
    if len(source) != _STACKBACK_SOURCE_SIZE or digest(source) != _STACKBACK_SOURCE_SHA256:
        raise LegalInputError("stackback V8 embedded-header source differs from exact policy")
    prefix, separator, _ = source.partition(b"\n\n")
    header = prefix + b"\n"
    if (
        separator != b"\n\n"
        or len(header) != _V8_HEADER_SIZE
        or digest(header) != _V8_HEADER_SHA256
        or b"Copyright 2012 the V8 project authors" not in header
        or b"Neither the name of Google Inc." not in header
    ):
        raise LegalInputError("stackback V8 embedded BSD-3 header differs from exact policy")
    return header
