"""Closed validation for authenticated Web Shell legal package records."""

from __future__ import annotations

from tools.web_shell.legal.web_shell_legal_canvas import validate_canvas_provenance
from tools.web_shell.legal.web_shell_legal_inventory import (
    _DOMPURIFY_DECLARED,
    ALLOWED_LICENSES,
    SHA256_PATTERN,
    _installed_name,
    _integrity,
    _path_list,
    _registry_url,
    _spdx_id,
    _valid_lock_path,
)
from tools.web_shell.legal.web_shell_legal_redistribution import validate_evidence
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    exact_keys,
    mapping,
    safe_string,
)


def validate_package_records(value: object) -> tuple[dict[str, object], ...]:
    """Validate the exact authenticated subset and its legal conclusions."""

    if type(value) is not list or not value:
        raise LegalInputError("legal manifest package records are invalid")
    records: list[dict[str, object]] = []
    paths: set[str] = set()
    spdx_ids: set[str] = set()
    expected_keys = {
        "attribution_texts",
        "concluded_license",
        "declared_license",
        "dependencies",
        "integrity",
        "license_texts",
        "lock_path",
        "name",
        "notice_texts",
        "resolved",
        "redistributed",
        "redistribution_evidence",
        "scope",
        "spdx_id",
        "tarball_sha256",
        "tarball_tree_sha256",
        "version",
    }
    for raw in value:
        record = mapping(raw, role="legal package record")
        exact_keys(record, expected_keys, role="legal package record")
        lock_path = record["lock_path"]
        if type(lock_path) is not str or not _valid_lock_path(lock_path):
            raise LegalInputError("legal package lock path is invalid")
        name = safe_string(record["name"], role="legal package name")
        safe_string(record["version"], role="legal package version")
        if name != _installed_name(lock_path) or record["spdx_id"] != _spdx_id(lock_path):
            raise LegalInputError("legal package identity is inconsistent")
        _registry_url(record["resolved"], role="legal package resolved URL")
        _integrity(record["integrity"], role="legal package integrity")
        if any(
            not SHA256_PATTERN.fullmatch(str(record[field]))
            for field in ("tarball_sha256", "tarball_tree_sha256")
        ):
            raise LegalInputError("legal package tarball identity is invalid")
        if record["scope"] not in {"production", "build_only", "production_and_build"}:
            raise LegalInputError("legal package dependency scope is invalid")
        allowed_conclusions = ALLOWED_LICENSES | {
            "MIT AND BSD-3-Clause",
            "MIT AND OFL-1.1",
        }
        declared = record["declared_license"]
        if type(declared) is not str or record["concluded_license"] not in allowed_conclusions:
            raise LegalInputError("legal package license policy is invalid")
        if declared not in ALLOWED_LICENSES | {_DOMPURIFY_DECLARED, "NOASSERTION"}:
            raise LegalInputError("legal package declared license is outside policy")
        if declared == "NOASSERTION" and not (name == "khroma" and record["version"] == "2.1.0"):
            raise LegalInputError("legal package lacks an approved declared-license exception")
        license_texts = _path_list(record["license_texts"], role="package license texts")
        _path_list(record["notice_texts"], role="package notice texts")
        _path_list(record["attribution_texts"], role="package attribution texts")
        if type(record["redistributed"]) is not bool:
            raise LegalInputError("legal package redistribution flag is invalid")
        validate_evidence(
            record["redistribution_evidence"],
            redistributed=record["redistributed"],
            scope=record["scope"],
        )
        if not license_texts and (
            record["scope"] != "build_only" or record["redistributed"] is True
        ):
            raise LegalInputError("redistributed or production package omits its license text")
        dependencies = record["dependencies"]
        if type(dependencies) is not list or dependencies != sorted(set(dependencies)):
            raise LegalInputError("legal package dependency records are not canonical")
        if lock_path in paths or record["spdx_id"] in spdx_ids:
            raise LegalInputError("legal package identity is duplicated")
        paths.add(lock_path)
        spdx_ids.add(record["spdx_id"])
        records.append(dict(record))
    if records != sorted(records, key=lambda item: item["lock_path"]):
        raise LegalInputError("legal package records are not canonically ordered")
    if any(dependency not in paths for record in records for dependency in record["dependencies"]):
        raise LegalInputError("legal package dependency points outside the closure")
    validate_canvas_provenance(records)
    return tuple(records)
