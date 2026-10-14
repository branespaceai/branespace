"""Closed target and installed-material scope for Web Shell legal evidence."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.web_shell.legal.web_shell_legal_inventory import (
    LockModel,
    _installed_name,
    _integrity,
    _registry_url,
    _spdx_id,
)
from tools.web_shell.legal.web_shell_legal_redistribution import identity_evidence
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    TreeCapture,
    canonical_existing_path,
    safe_string,
)

BUILD_TARGET_SCHEMA_ID = "branespace.web_shell_legal_build_target.v1"
LOCK_COORDINATE_SCHEMA_ID = "branespace.npm_lock_materialization.v1"
BUILD_TARGET_V2_SCHEMA_ID = "branespace.web_shell_legal_build_target.v2"
LOCK_COORDINATE_V2_SCHEMA_ID = "branespace.npm_lock_materialization.v2"
NODE_VERSION = "24.16.0"
NPM_VERSION = "11.13.0"
TARGET_ARCHITECTURE = "arm64"
TARGET_PLATFORM = "darwin"

_RESTRICTION = re.compile(r"!?[a-z0-9][a-z0-9._-]*\Z")
_SCOPE = re.compile(r"@[a-z0-9][a-z0-9._-]*\Z")
_AUTHENTICATED = "authenticated_installed"
_EXCLUDED = "lock_only_excluded_optional"


@dataclass(frozen=True, slots=True)
class MaterializationScope:
    """One exact lock split into installed/authenticated and excluded coordinates."""

    authenticated_paths: tuple[str, ...]
    coordinates: tuple[dict[str, object], ...]
    direct_exclusion_roots: tuple[str, ...]
    excluded_paths: tuple[str, ...]
    build_target: dict[str, object]


def build_target_record() -> dict[str, object]:
    """Return the release-policy-owned target coordinates."""

    return {
        "architecture": TARGET_ARCHITECTURE,
        "node_version": NODE_VERSION,
        "npm_version": NPM_VERSION,
        "platform": TARGET_PLATFORM,
        "schema_id": BUILD_TARGET_SCHEMA_ID,
    }


def portable_build_target(
    *, platform: str, architecture: str, libc: str | None
) -> dict[str, object]:
    """Explicit npm build coordinates; unrelated to the installed Core OS bounds."""
    return validate_build_target(
        {
            "schema_id": BUILD_TARGET_V2_SCHEMA_ID,
            "node_version": NODE_VERSION,
            "npm_version": NPM_VERSION,
            "platform": platform,
            "architecture": architecture,
            "libc": libc,
        }
    )


def classify_materialization(
    lock: LockModel, node_modules: Path, *, build_target: dict | None = None
) -> MaterializationScope:
    """Derive the only optional lock coordinates that the exact target may omit."""

    target = validate_build_target(build_target_record() if build_target is None else build_target)
    portable = target["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID
    node_modules = canonical_existing_path(node_modules, role="Web Shell node_modules")
    installed = _enumerate_installed_packages(node_modules)
    unknown = installed - set(lock.all_paths)
    if unknown:
        raise LegalInputError(
            f"node_modules contains a package outside the exact lock: {min(unknown)}"
        )

    incompatible = {
        path for path in lock.all_paths if not _supports_target(lock.entries[path], target)
    }
    installed_incompatible = installed & incompatible
    if installed_incompatible:
        raise LegalInputError(
            "node_modules contains a package incompatible with the exact build target: "
            f"{min(installed_incompatible)}"
        )
    direct_roots = {
        path
        for path in incompatible
        if lock.entries[path].get("optional") is True
        and (portable or lock.scope(path) == "build_only")
    }
    invalid_incompatible = incompatible - direct_roots
    if invalid_incompatible:
        requirement = "optional" if portable else "optional build-only"
        raise LegalInputError(
            f"target-incompatible lock coordinate is not {requirement}: {min(invalid_incompatible)}"
        )

    roots = set(lock.root_production_dependencies) | set(lock.root_build_dependencies)
    authenticated = _reachable_without(roots, lock.dependencies, direct_roots)
    excluded = set(lock.all_paths) - authenticated
    if any(
        lock.entries[path].get("optional") is not True
        or (not portable and lock.scope(path) != "build_only")
        for path in excluded
    ):
        reason = "a nonoptional package" if portable else "a nonoptional or non-build package"
        raise LegalInputError(f"platform-excluded dependency graph contains {reason}")
    if portable:
        _require_mandatory_edges(
            authenticated, excluded, lock.required_dependencies, lock.root_required_dependencies
        )
    if installed != authenticated:
        missing = authenticated - installed
        unexpected = installed - authenticated
        if missing:
            raise LegalInputError(
                "host-applicable installed npm package is missing: " + min(missing)
            )
        raise LegalInputError(
            "platform-excluded npm package is unexpectedly installed: " + min(unexpected)
        )

    exclusion_roots = {
        path: tuple(
            sorted(
                root
                for root in direct_roots
                if path in _reachable_without({root}, lock.dependencies, set())
            )
        )
        for path in excluded
    }
    if any(not values for values in exclusion_roots.values()):
        raise LegalInputError("optional exclusion is not dominated by an incompatible root")
    coordinates = tuple(
        _coordinate_record(
            lock,
            path,
            materialization=_AUTHENTICATED if path in authenticated else _EXCLUDED,
            exclusion_roots=exclusion_roots.get(path, ()),
            target=target,
        )
        for path in lock.all_paths
    )
    return MaterializationScope(
        authenticated_paths=tuple(sorted(authenticated)),
        coordinates=coordinates,
        direct_exclusion_roots=tuple(sorted(direct_roots)),
        excluded_paths=tuple(sorted(excluded)),
        build_target=dict(target),
    )


def validate_build_target(value: object) -> dict[str, object]:
    if type(value) is dict and value.get("schema_id") == BUILD_TARGET_V2_SCHEMA_ID:
        if (
            set(value)
            != {"schema_id", "platform", "architecture", "libc", "node_version", "npm_version"}
            or value["platform"] not in ("darwin", "linux", "win32")
            or value["architecture"] not in ("arm64", "x64")
            or (value["platform"] == "linux" and value["libc"] not in ("glibc", "musl"))
            or (value["platform"] != "linux" and value["libc"] is not None)
            or value["node_version"] != NODE_VERSION
            or value["npm_version"] != NPM_VERSION
        ):
            raise LegalInputError("Web Shell v2 legal build target is invalid")
        return dict(value)
    if type(value) is not dict or value != build_target_record():
        raise LegalInputError("Web Shell legal build target differs from exact policy")
    return value


def validate_coordinate_records(
    value: object, *, build_target: dict | None = None
) -> tuple[dict[str, object], ...]:
    target = validate_build_target(build_target_record() if build_target is None else build_target)
    portable = target["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID
    if type(value) is not list or not value:
        raise LegalInputError("lock materialization coordinates are invalid")
    keys = {
        "architecture",
        "classification",
        "cpu",
        "declared_license",
        "dependencies",
        "exclusion_roots",
        "integrity",
        "lock_path",
        "name",
        "optional",
        "os",
        "platform",
        "resolved",
        "scope",
        "spdx_id",
        "target_compatible",
        "version",
    }
    if portable:
        keys |= {"libc", "target_libc", "required_dependencies"}
    records: list[dict[str, object]] = []
    for raw in value:
        if type(raw) is not dict or set(raw) != keys:
            raise LegalInputError("lock materialization coordinate fields differ")
        record = dict(raw)
        path = safe_string(record["lock_path"], role="lock coordinate path")
        name = safe_string(record["name"], role="lock coordinate name")
        if name != _installed_name(path) or record["spdx_id"] != _spdx_id(path):
            raise LegalInputError("lock materialization coordinate identity differs")
        safe_string(record["version"], role="lock coordinate version")
        _registry_url(record["resolved"], role="lock coordinate resolved URL")
        _integrity(record["integrity"], role="lock coordinate integrity")
        if record["scope"] not in {"build_only", "production", "production_and_build"}:
            raise LegalInputError("lock materialization coordinate scope differs")
        if type(record["optional"]) is not bool or type(record["target_compatible"]) is not bool:
            raise LegalInputError("lock materialization coordinate flags are invalid")
        if (
            record["platform"] != target["platform"]
            or record["architecture"] != target["architecture"]
        ):
            raise LegalInputError("lock materialization target coordinates differ")
        _canonical_strings(record["dependencies"], role="lock coordinate dependencies")
        _canonical_strings(record["os"], role="lock coordinate os restrictions")
        _canonical_strings(record["cpu"], role="lock coordinate cpu restrictions")
        if portable:
            _canonical_strings(record["libc"], role="lock coordinate libc restrictions")
            required = _canonical_strings(
                record["required_dependencies"], role="required dependencies"
            )
            if (
                not set(required) <= set(record["dependencies"])
                or record["target_libc"] != target["libc"]
            ):
                raise LegalInputError("lock coordinate required edges or libc target differ")
        if record["target_compatible"] is not _supports_target(record, target):
            raise LegalInputError("lock materialization target compatibility differs")
        exclusion_roots = _canonical_strings(
            record["exclusion_roots"], role="lock coordinate exclusion roots"
        )
        declared = record["declared_license"]
        if declared is not None and type(declared) is not str:
            raise LegalInputError("lock coordinate declared license is invalid")
        if type(declared) is str:
            safe_string(declared, role="lock coordinate declared license")
        classification = record["classification"]
        if classification == _AUTHENTICATED:
            if exclusion_roots or record["target_compatible"] is not True:
                raise LegalInputError("authenticated lock coordinate exclusion state differs")
        elif classification == _EXCLUDED:
            if (
                not exclusion_roots
                or record["optional"] is not True
                or (not portable and record["scope"] != "build_only")
            ):
                raise LegalInputError("excluded lock coordinate policy differs")
        else:
            raise LegalInputError("lock materialization classification is invalid")
        records.append(record)
    if records != sorted(records, key=lambda item: item["lock_path"]):
        raise LegalInputError("lock materialization coordinates are noncanonical")
    paths = {record["lock_path"] for record in records}
    if len(paths) != len(records):
        raise LegalInputError("lock materialization coordinate is duplicated")
    if any(
        dependency not in paths for record in records for dependency in record["dependencies"]
    ) or any(root not in paths for record in records for root in record["exclusion_roots"]):
        raise LegalInputError("lock materialization graph points outside the lock")
    return tuple(records)


def validate_materialization_graph(
    coordinates: Sequence[Mapping[str, object]],
    *,
    root_production_dependencies: Sequence[str],
    root_build_dependencies: Sequence[str],
    root_required_dependencies: Sequence[str] | None = None,
) -> None:
    by_path = {record["lock_path"]: record for record in coordinates}
    dependencies = {path: tuple(record["dependencies"]) for path, record in by_path.items()}
    roots = set(root_production_dependencies) | set(root_build_dependencies)
    if not roots <= set(by_path):
        raise LegalInputError("lock materialization root points outside its coordinates")
    direct_roots = {
        path
        for path, record in by_path.items()
        if record["classification"] == _EXCLUDED and record["target_compatible"] is False
    }
    authenticated = _reachable_without(roots, dependencies, direct_roots)
    expected_excluded = set(by_path) - authenticated
    observed_excluded = {
        path for path, record in by_path.items() if record["classification"] == _EXCLUDED
    }
    if observed_excluded != expected_excluded:
        raise LegalInputError("lock materialization classifications differ from its graph")
    if root_required_dependencies is not None:
        _require_mandatory_edges(
            authenticated,
            expected_excluded,
            {path: record["required_dependencies"] for path, record in by_path.items()},
            root_required_dependencies,
        )
    for path in expected_excluded:
        expected_roots = sorted(
            root for root in direct_roots if path in _reachable_without({root}, dependencies, set())
        )
        if by_path[path]["exclusion_roots"] != expected_roots:
            raise LegalInputError("lock materialization exclusion proof differs from its graph")


def _coordinate_record(
    lock: LockModel,
    path: str,
    *,
    materialization: str,
    exclusion_roots: Sequence[str],
    target: dict,
) -> dict[str, object]:
    entry = lock.entries[path]
    os_restrictions = _restriction_values(entry, "os")
    cpu_restrictions = _restriction_values(entry, "cpu")
    portable = target["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID
    extra = (
        {
            "libc": list(_restriction_values(entry, "libc")),
            "target_libc": target["libc"],
            "required_dependencies": list(lock.required_dependencies[path]),
        }
        if portable
        else {}
    )
    return {
        **extra,
        "architecture": target["architecture"],
        "classification": materialization,
        "cpu": list(cpu_restrictions),
        "declared_license": entry.get("license"),
        "dependencies": list(lock.dependencies[path]),
        "exclusion_roots": list(exclusion_roots),
        "integrity": entry["integrity"],
        "lock_path": path,
        "name": _installed_name(path),
        "optional": entry.get("optional") is True,
        "os": list(os_restrictions),
        "platform": target["platform"],
        "resolved": entry["resolved"],
        "scope": lock.scope(path),
        "spdx_id": _spdx_id(path),
        "target_compatible": _supports_target(entry, target),
        "version": entry["version"],
    }


def _supports_target(entry: Mapping[str, object], target: dict) -> bool:
    return (
        _allows(_restriction_values(entry, "os"), target["platform"])
        and _allows(_restriction_values(entry, "cpu"), target["architecture"])
        and (
            target["schema_id"] != BUILD_TARGET_V2_SCHEMA_ID
            or target["platform"] != "linux"
            or _allows(_restriction_values(entry, "libc"), target["libc"])
        )
    )


def _require_mandatory_edges(
    authenticated: set[str],
    excluded: set[str],
    required_dependencies: Mapping[str, Sequence[str]],
    root_required: Sequence[str],
) -> None:
    if set(root_required) & excluded or any(
        set(required_dependencies[path]) & excluded for path in authenticated
    ):
        raise LegalInputError("platform exclusion would omit a required dependency")


def validate_excluded_dist(materialization: MaterializationScope, dist: TreeCapture) -> None:
    """Reject visible excluded identities; this is a bounded scan, not semantic proof."""
    if materialization.build_target["schema_id"] == BUILD_TARGET_V2_SCHEMA_ID:
        for record in materialization.coordinates:
            if record["classification"] == _EXCLUDED and identity_evidence(record["name"], dist):
                raise LegalInputError("platform-excluded package identity appears in browser dist")


def _restriction_values(entry: Mapping[str, object], field: str) -> tuple[str, ...]:
    raw = entry.get(field, [])
    if type(raw) is not list or any(
        type(item) is not str or _RESTRICTION.fullmatch(item) is None for item in raw
    ):
        raise LegalInputError(f"npm lock {field} restriction is invalid")
    if len(raw) > 32 or len(set(raw)) != len(raw):
        raise LegalInputError(f"npm lock {field} restriction is ambiguous")
    return tuple(sorted(raw))


def _allows(restrictions: Sequence[str], target: str) -> bool:
    if f"!{target}" in restrictions:
        return False
    positive = {value for value in restrictions if not value.startswith("!")}
    return not positive or target in positive


def _canonical_strings(value: object, *, role: str) -> list[str]:
    if type(value) is not list or any(type(item) is not str for item in value):
        raise LegalInputError(f"{role} is invalid")
    if value != sorted(set(value)):
        raise LegalInputError(f"{role} is noncanonical")
    return value


def _reachable_without(
    roots: set[str],
    dependencies: Mapping[str, Sequence[str]],
    excluded_roots: set[str],
) -> set[str]:
    reached: set[str] = set()
    queue = list(roots)
    while queue:
        path = queue.pop()
        if path in reached or path in excluded_roots:
            continue
        try:
            children = dependencies[path]
        except KeyError as exc:
            raise LegalInputError(
                "lock materialization graph points outside its inventory"
            ) from exc
        reached.add(path)
        queue.extend(children)
    return reached


def _enumerate_installed_packages(node_modules: Path) -> set[str]:
    found: set[str] = set()
    _scan_container(node_modules, PurePosixPath("node_modules"), found)
    return found


def _scan_container(root: Path, prefix: PurePosixPath, found: set[str]) -> None:
    try:
        names = tuple(sorted(os.listdir(root)))
    except OSError as exc:
        raise LegalInputError("node_modules changed during package enumeration") from exc
    for name in names:
        path = root / name
        try:
            state = os.stat(path, follow_symlinks=False)
        except OSError as exc:
            raise LegalInputError("node_modules changed during package enumeration") from exc
        if name == ".package-lock.json" and stat.S_ISREG(state.st_mode):
            continue
        if name == ".bin" and stat.S_ISDIR(state.st_mode):
            continue
        if name.startswith("@"):
            if not stat.S_ISDIR(state.st_mode) or not _SCOPE.fullmatch(name):
                raise LegalInputError("node_modules contains an unsafe package scope")
            _scan_scope(path, prefix / name, found)
            continue
        if name.startswith(".") or not stat.S_ISDIR(state.st_mode):
            raise LegalInputError("node_modules contains an unexpected nonpackage entry")
        _record_package(path, prefix / name, found)
    try:
        if tuple(sorted(os.listdir(root))) != names:
            raise LegalInputError("node_modules changed during package enumeration")
    except OSError as exc:
        raise LegalInputError("node_modules changed during package enumeration") from exc


def _scan_scope(root: Path, prefix: PurePosixPath, found: set[str]) -> None:
    try:
        names = tuple(sorted(os.listdir(root)))
    except OSError as exc:
        raise LegalInputError("node_modules package scope changed during enumeration") from exc
    if not names:
        raise LegalInputError("node_modules contains an empty package scope")
    for name in names:
        path = root / name
        try:
            state = os.stat(path, follow_symlinks=False)
        except OSError as exc:
            raise LegalInputError("node_modules package scope changed during enumeration") from exc
        if name.startswith(".") or not stat.S_ISDIR(state.st_mode):
            raise LegalInputError("node_modules package scope contains a nonpackage entry")
        _record_package(path, prefix / name, found)
    try:
        if tuple(sorted(os.listdir(root))) != names:
            raise LegalInputError("node_modules package scope changed during enumeration")
    except OSError as exc:
        raise LegalInputError("node_modules package scope changed during enumeration") from exc


def _record_package(root: Path, path: PurePosixPath, found: set[str]) -> None:
    text = path.as_posix()
    if text in found:
        raise LegalInputError("node_modules contains an aliased package coordinate")
    found.add(text)
    nested = root / "node_modules"
    if os.path.lexists(nested):
        try:
            state = os.stat(nested, follow_symlinks=False)
        except OSError as exc:
            raise LegalInputError("installed package dependency directory changed") from exc
        if not stat.S_ISDIR(state.st_mode):
            raise LegalInputError("installed package dependency directory is nonregular")
        _scan_container(nested, path / "node_modules", found)
