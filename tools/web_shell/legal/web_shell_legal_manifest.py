"""Closed manifest primitives for authenticated Web Shell legal bundles."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from tools.web_shell.legal.web_shell_legal_inventory import (
    ALLOWED_LICENSES,
    OFL_LICENSE_SHA256,
    SHA256_PATTERN,
)
from tools.web_shell.legal.web_shell_legal_redistribution import DIST_CONTENT_MODEL_ID
from tools.web_shell.legal.web_shell_legal_scope import (
    LOCK_COORDINATE_SCHEMA_ID,
    validate_build_target,
)
from tools.web_shell.legal.web_shell_legal_support import (
    FileRecord,
    LegalInputError,
    canonical_json_bytes,
    digest,
    exact_keys,
    mapping,
    safe_string,
    sequence,
)

SCHEMA_ID = "branespace.web_shell_legal_bundle.v2"
CACHE_INVENTORY_SCHEMA_ID = "branespace.npm_authenticated_tarballs.v1"
INSTALLED_TREE_SCHEMA_ID = "branespace.npm_installed_lock_package_trees.v1"
LOCK_INVENTORY_SCHEMA_ID = LOCK_COORDINATE_SCHEMA_ID
AUTHENTICATED_LEGAL_SCHEMA_ID = "branespace.npm_authenticated_legal_packages.v1"
_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
_SCOPES = frozenset({"build_only", "production", "production_and_build"})


def record_set_digest(schema_id: str, records: Sequence[Mapping[str, object]]) -> str:
    return digest(canonical_json_bytes({"records": list(records), "schema_id": schema_id}))


def source_record(path: str, contents: bytes) -> dict[str, object]:
    return {"path": path, "sha256": digest(contents), "size": len(contents)}


def output_record(path: str, contents: bytes) -> dict[str, object]:
    return {"path": path, "sha256": digest(contents), "size": len(contents)}


def validate_source(
    value: object,
    *,
    package_json_path: str,
    package_lock_path: str,
    project_license_path: str,
    project_copyright_path: str,
    project_licensing_path: str,
    project_notice_path: str,
    project_license_sha256: str,
    project_copyright_sha256: str,
    project_licensing_sha256: str,
    project_notice_sha256: str,
) -> dict[str, object]:
    source = mapping(value, role="legal source")
    exact_keys(
        source,
        {
            "commit",
            "package_json",
            "package_lock",
            "project_license",
            "project_copyright",
            "project_licensing",
            "project_notice",
        },
        role="legal source",
    )
    if type(source["commit"]) is not str or _COMMIT_PATTERN.fullmatch(source["commit"]) is None:
        raise LegalInputError("legal source commit is invalid")
    expected = {
        "package_json": (package_json_path, None),
        "package_lock": (package_lock_path, None),
        "project_license": (project_license_path, project_license_sha256),
        "project_copyright": (project_copyright_path, project_copyright_sha256),
        "project_licensing": (project_licensing_path, project_licensing_sha256),
        "project_notice": (project_notice_path, project_notice_sha256),
    }
    for slot, (path, expected_digest) in expected.items():
        record = mapping(source[slot], role=f"legal source {slot}")
        exact_keys(record, {"path", "sha256", "size"}, role=f"legal source {slot}")
        _record_digest_size(record, role=f"legal source {slot}")
        if record["path"] != path or (
            expected_digest is not None and record["sha256"] != expected_digest
        ):
            raise LegalInputError(f"legal source {slot} identity differs")
    return source


def validate_inputs(value: object) -> dict[str, object]:
    inputs = mapping(value, role="legal inputs")
    exact_keys(
        inputs,
        {"build_target", "dist", "node_modules", "npm_cache", "redistribution_scan"},
        role="legal inputs",
    )
    validate_build_target(inputs["build_target"])
    dist = mapping(inputs["dist"], role="manifest dist")
    exact_keys(dist, {"file_count", "total_bytes", "tree_sha256"}, role="manifest dist")
    _summary_values(dist, role="manifest dist")
    cache = mapping(inputs["npm_cache"], role="manifest npm cache")
    exact_keys(
        cache,
        {"schema_id", "tarball_count", "tarballs", "tree_sha256"},
        role="manifest npm cache",
    )
    if cache["schema_id"] != CACHE_INVENTORY_SCHEMA_ID:
        raise LegalInputError("npm cache inventory schema identity differs")
    tarballs = _validate_cache_records(cache["tarballs"])
    if cache["tarball_count"] != len(tarballs) or cache["tree_sha256"] != record_set_digest(
        CACHE_INVENTORY_SCHEMA_ID, tarballs
    ):
        raise LegalInputError("npm cache tarball inventory digest differs")
    installed = mapping(inputs["node_modules"], role="manifest node_modules")
    exact_keys(
        installed,
        {
            "installed_package_count",
            "package_count",
            "packages",
            "schema_id",
            "tree_sha256",
        },
        role="manifest node_modules",
    )
    if installed["schema_id"] != INSTALLED_TREE_SCHEMA_ID:
        raise LegalInputError("installed package inventory schema identity differs")
    install_records = _validate_install_records(installed["packages"])
    if (
        installed["package_count"] != len(install_records)
        or installed["installed_package_count"]
        != sum(record["installed"] for record in install_records)
        or installed["tree_sha256"] != record_set_digest(INSTALLED_TREE_SCHEMA_ID, install_records)
    ):
        raise LegalInputError("installed package inventory digest differs")
    return inputs


def validate_lock_counts(
    value: object,
    coordinates: Sequence[Mapping[str, object]],
    packages: Sequence[Mapping[str, object]],
) -> None:
    counts = mapping(value, role="lock counts")
    exact_keys(
        counts,
        {
            "authenticated_installed",
            "build_only",
            "full_lock",
            "lock_only_excluded_optional",
            "production",
            "production_and_build",
            "redistributed_build_only",
        },
        role="lock counts",
    )
    expected = {
        "authenticated_installed": len(packages),
        "build_only": sum(coordinate["scope"] == "build_only" for coordinate in coordinates),
        "full_lock": len(coordinates),
        "lock_only_excluded_optional": sum(
            coordinate["classification"] == "lock_only_excluded_optional"
            for coordinate in coordinates
        ),
        "production": sum(coordinate["scope"] != "build_only" for coordinate in coordinates),
        "production_and_build": sum(
            coordinate["scope"] == "production_and_build" for coordinate in coordinates
        ),
        "redistributed_build_only": sum(
            package["scope"] == "build_only" and package["redistributed"] is True
            for package in packages
        ),
    }
    if counts != expected:
        raise LegalInputError("lock package counts differ from package scopes")


def validate_lock_root(
    value: object,
    coordinates: Sequence[Mapping[str, object]],
    *,
    required_edges: bool = False,
) -> None:
    root = mapping(value, role="lock root")
    exact_keys(
        root,
        {"build_dependencies", "license", "name", "production_dependencies", "version"}
        | ({"required_dependencies"} if required_edges else set()),
        role="lock root",
    )
    safe_string(root["name"], role="lock root name")
    safe_string(root["version"], role="lock root version")
    if root["license"] != "AGPL-3.0-only":
        raise LegalInputError("lock root license differs from project policy")
    by_path = {coordinate["lock_path"]: coordinate for coordinate in coordinates}
    production = _canonical_string_list(root["production_dependencies"], role="root production")
    build = _canonical_string_list(root["build_dependencies"], role="root build")
    if required_edges:
        required = _canonical_string_list(
            root["required_dependencies"], role="root required dependencies"
        )
        if not set(required) <= set(production) | set(build):
            raise LegalInputError("required root dependencies are outside the root graph")
    if (
        any(path not in by_path or by_path[path]["scope"] == "build_only" for path in production)
        or any(path not in by_path for path in build)
        or set(production) & set(build)
    ):
        raise LegalInputError("lock root dependencies are inconsistent with package scopes")


def correlate_cache_packages(
    cache_value: object,
    packages: Sequence[Mapping[str, object]],
) -> None:
    cache = mapping(cache_value, role="manifest npm cache")
    records = sequence(cache["tarballs"], role="npm cache tarballs")
    expected = [
        {
            "integrity": package["integrity"],
            "lock_path": package["lock_path"],
            "name": package["name"],
            "resolved": package["resolved"],
            "scope": package["scope"],
            "sha256": package["tarball_sha256"],
            "size": record["size"],
            "version": package["version"],
        }
        for package, record in zip(packages, records, strict=True)
    ]
    if records != expected:
        raise LegalInputError("npm cache records do not exactly project the lock packages")


def correlate_installed_packages(
    installed_value: object,
    packages: Sequence[Mapping[str, object]],
) -> None:
    installed = mapping(installed_value, role="manifest node_modules")
    records = sequence(installed["packages"], role="installed packages")
    if len(records) != len(packages):
        raise LegalInputError("installed package records do not cover authenticated packages")
    for package, record in zip(packages, records, strict=True):
        if any(
            record[field] != package[field] for field in ("lock_path", "name", "scope", "version")
        ):
            raise LegalInputError("installed package coordinate differs from its lock package")


def correlate_lock_packages(
    coordinates: Sequence[Mapping[str, object]],
    packages: Sequence[Mapping[str, object]],
) -> None:
    by_path = {package["lock_path"]: package for package in packages}
    expected_paths = {
        coordinate["lock_path"]
        for coordinate in coordinates
        if coordinate["classification"] == "authenticated_installed"
    }
    if set(by_path) != expected_paths:
        raise LegalInputError("authenticated packages differ from lock materialization")
    for coordinate in coordinates:
        if coordinate["classification"] != "authenticated_installed":
            continue
        package = by_path[coordinate["lock_path"]]
        for field in (
            "declared_license",
            "integrity",
            "lock_path",
            "name",
            "resolved",
            "scope",
            "spdx_id",
            "version",
        ):
            expected = coordinate[field]
            if field == "declared_license" and expected is None:
                expected = "NOASSERTION"
            if package[field] != expected:
                raise LegalInputError("authenticated package differs from its lock coordinate")


def validate_policy(
    value: object,
    *,
    project_license_sha256: str,
    project_copyright_sha256: str,
    project_licensing_sha256: str,
    project_notice_sha256: str,
) -> None:
    policy = mapping(value, role="legal policy")
    exact_keys(
        policy,
        {
            "allowed_licenses",
            "build_only_missing_license_text",
            "dist_content_model_id",
            "dompurify_license_selection",
            "ofl_1_1",
            "project_license_sha256",
            "project_copyright_sha256",
            "project_licensing_sha256",
            "project_notice_sha256",
        },
        role="legal policy",
    )
    if (
        policy["allowed_licenses"] != sorted(ALLOWED_LICENSES)
        or policy["build_only_missing_license_text"] != "authenticated-and-no-bounded-dist-evidence"
        or policy["dist_content_model_id"] != DIST_CONTENT_MODEL_ID
        or policy["dompurify_license_selection"] != "Apache-2.0"
        or policy["project_license_sha256"] != project_license_sha256
        or policy["project_copyright_sha256"] != project_copyright_sha256
        or policy["project_licensing_sha256"] != project_licensing_sha256
        or policy["project_notice_sha256"] != project_notice_sha256
    ):
        raise LegalInputError("legal manifest license policy differs")
    ofl = mapping(policy["ofl_1_1"], role="legal OFL policy")
    if ofl != {
        "path": "docs/release/licenses/OFL-1.1.txt",
        "sha256": OFL_LICENSE_SHA256,
    }:
        raise LegalInputError("legal manifest OFL policy differs")


def correlate_project_output(source_value: object, output_value: object) -> None:
    source = mapping(source_value, role="project legal source")
    output = mapping(output_value, role="project legal output")
    if source["sha256"] != output.get("sha256") or source["size"] != output.get("size"):
        raise LegalInputError("project legal output differs from its source record")


def validate_license_payloads(
    output: Mapping[str, object],
    payloads: Mapping[str, bytes],
) -> tuple[FileRecord, ...]:
    exact_keys(
        output,
        {"file_count", "files", "root", "tree_sha256"},
        role="license-text output",
    )
    if output["root"] != "licenses" or not SHA256_PATTERN.fullmatch(str(output["tree_sha256"])):
        raise LegalInputError("license-text output root or digest is invalid")
    records: list[FileRecord] = []
    for raw in sequence(output["files"], role="license-text files"):
        record = mapping(raw, role="license-text file")
        exact_keys(record, {"path", "sha256", "size"}, role="license-text file")
        path = safe_string(record["path"], role="license-text path")
        if not SHA256_PATTERN.fullmatch(str(record["sha256"])) or path != (
            f"licenses/{record['sha256'][7:]}.txt"
        ):
            raise LegalInputError("license-text filename and digest differ")
        validate_output_payload(record, payloads)
        records.append(FileRecord(path, record["size"], record["sha256"]))
    if output["file_count"] != len(records) or records != sorted(
        records, key=lambda item: item.path
    ):
        raise LegalInputError("license-text output inventory is not canonical")
    return tuple(records)


def record_paths(value: object, *, role: str) -> set[str]:
    paths: set[str] = set()
    for raw in sequence(value, role=role):
        record = mapping(raw, role=role)
        path = safe_string(record.get("path"), role=f"{role} path")
        if path in paths:
            raise LegalInputError(f"{role} contains duplicate paths")
        paths.add(path)
    return paths


def validate_output_payload(record: Mapping[str, object], payloads: Mapping[str, bytes]) -> None:
    exact_keys(record, {"path", "sha256", "size"}, role="output record")
    path = safe_string(record["path"], role="output path")
    _record_digest_size(record, role=f"output {path}")
    try:
        contents = payloads[path]
    except KeyError as exc:
        raise LegalInputError(f"Web Shell legal output is missing: {path}") from exc
    if len(contents) != record["size"] or digest(contents) != record["sha256"]:
        raise LegalInputError(f"Web Shell legal output digest differs: {path}")


def require_expected_digest(expected: str | None, observed: object, *, role: str) -> None:
    if expected is None:
        return
    if not SHA256_PATTERN.fullmatch(expected) or expected != observed:
        raise LegalInputError(f"Web Shell legal bundle {role} correlation differs")


def _validate_cache_records(value: object) -> tuple[dict[str, object], ...]:
    records: list[dict[str, object]] = []
    keys = {"integrity", "lock_path", "name", "resolved", "scope", "sha256", "size", "version"}
    for raw in sequence(value, role="npm cache tarballs"):
        record = mapping(raw, role="npm cache tarball")
        exact_keys(record, keys, role="npm cache tarball")
        for field in ("integrity", "lock_path", "name", "resolved", "scope", "version"):
            safe_string(record[field], role=f"npm cache {field}")
        if record["scope"] not in _SCOPES:
            raise LegalInputError("npm cache package scope is invalid")
        _record_digest_size(record, role="npm cache tarball")
        records.append(dict(record))
    if not records or records != sorted(records, key=lambda item: item["lock_path"]):
        raise LegalInputError("npm cache tarball records are empty or noncanonical")
    return tuple(records)


def _validate_install_records(value: object) -> tuple[dict[str, object], ...]:
    records: list[dict[str, object]] = []
    keys = {
        "file_count",
        "installed",
        "lock_path",
        "name",
        "scope",
        "total_bytes",
        "tree_sha256",
        "version",
    }
    for raw in sequence(value, role="installed packages"):
        record = mapping(raw, role="installed package")
        exact_keys(record, keys, role="installed package")
        for field in ("lock_path", "name", "scope", "version"):
            safe_string(record[field], role=f"installed package {field}")
        if record["scope"] not in _SCOPES or record["installed"] is not True:
            raise LegalInputError("installed package scope or state is invalid")
        summary = {
            "file_count": record["file_count"],
            "total_bytes": record["total_bytes"],
            "tree_sha256": record["tree_sha256"],
        }
        _summary_values(summary, role="installed package")
        records.append(dict(record))
    if not records or records != sorted(records, key=lambda item: item["lock_path"]):
        raise LegalInputError("installed package records are empty or noncanonical")
    return tuple(records)


def _record_digest_size(record: Mapping[str, object], *, role: str) -> None:
    if (
        not SHA256_PATTERN.fullmatch(str(record.get("sha256")))
        or type(record.get("size")) is not int
    ):
        raise LegalInputError(f"{role} digest or size is invalid")
    if not 0 <= record["size"] <= 1024 * 1024 * 1024:
        raise LegalInputError(f"{role} size is outside its bound")


def _summary_values(value: Mapping[str, object], *, role: str) -> None:
    if (
        type(value["file_count"]) is not int
        or type(value["total_bytes"]) is not int
        or not 0 < value["file_count"] <= 200_000
        or not 0 <= value["total_bytes"] <= 1024 * 1024 * 1024
        or not SHA256_PATTERN.fullmatch(str(value["tree_sha256"]))
    ):
        raise LegalInputError(f"{role} summary is invalid")


def _canonical_string_list(value: object, *, role: str) -> list[str]:
    values = sequence(value, role=role)
    if any(type(item) is not str for item in values) or values != sorted(set(values)):
        raise LegalInputError(f"{role} is not a canonical string list")
    return values
