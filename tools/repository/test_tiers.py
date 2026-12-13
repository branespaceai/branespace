#!/usr/bin/env python3
"""Validate and run explicit unittest tiers without changing default discovery."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

PROJECT_ROOT: Final = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST_PATH: Final = PROJECT_ROOT / "tools/repository/test-tiers.toml"

TestCategory = Literal["unit", "contract", "architecture", "integration", "system"]
LaneName = Literal[
    "unit",
    "contract",
    "architecture",
    "fast",
    "integration",
    "system",
    "extended",
    "live",
]
FirstStableLane = Literal["first-stable-focused", "first-stable-remaining"]
FIRST_STABLE_LANES: Final[tuple[FirstStableLane, ...]] = (
    "first-stable-focused",
    "first-stable-remaining",
)

CATEGORIES: Final[tuple[TestCategory, ...]] = (
    "unit",
    "contract",
    "architecture",
    "integration",
    "system",
)
FAST_CATEGORIES: Final = frozenset({"unit", "contract", "architecture"})
EXTENDED_CATEGORIES: Final = frozenset({"integration", "system"})
LANES: Final[tuple[LaneName, ...]] = (
    "unit",
    "contract",
    "architecture",
    "fast",
    "integration",
    "system",
    "extended",
    "live",
)
EXPECTED_TOP_LEVEL_FIELDS: Final = frozenset(
    {
        "fast_support",
        "lanes",
        "live_test_id",
        "module_files",
        "schema_version",
        "test_count",
        "test_id_sha256",
    }
)
EXPECTED_V5_REQUIRED_FIELDS: Final = frozenset(
    {"fast_support", "live_test_id", "module_files", "schema_version"}
)
MODULE_NAME_PATTERN: Final = re.compile(
    r"tests\.(?:unit|contract|architecture|integration|system)"
    r"(?:\.[a-z][a-z0-9_]*)*\.test_[a-z0-9_]+"
)
SUPPORT_MODULE_PATTERN: Final = re.compile(r"tests\.support(?:\.[a-z][a-z0-9_]*)+")
SHA256_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
MAX_SHARDS: Final = 16


class TestTierManifestError(ValueError):
    """Raised when the explicit tier manifest or discovered inventory is invalid."""


@dataclass(frozen=True, slots=True)
class LaneExpectation:
    test_count: int
    test_id_sha256: str


@dataclass(frozen=True, slots=True)
class TestTierManifest:
    schema_version: int
    test_count: int | None
    test_id_sha256: str | None
    live_test_id: str
    lanes: tuple[tuple[str, LaneExpectation], ...]
    fast_support: tuple[tuple[str, str], ...]
    modules: tuple[tuple[str, str], ...]
    first_stable_modules: tuple[str, ...] = ()
    parallel_modules: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class TestTierStructure:
    assignments: dict[str, TestCategory]
    module_paths: dict[str, Path]
    fast_support: dict[str, TestCategory]


@dataclass(frozen=True, slots=True)
class TestInventory:
    test_ids: tuple[str, ...]
    module_suites: dict[str, unittest.TestSuite]


def load_test_tier_manifest(path: Path = DEFAULT_MANIFEST_PATH) -> TestTierManifest:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, tomllib.TOMLDecodeError, UnicodeError) as exc:
        raise TestTierManifestError(f"cannot load test tier manifest {path}: {exc}") from exc
    schema_version = raw.get("schema_version")
    if schema_version == 5:
        allowed_fields = EXPECTED_V5_REQUIRED_FIELDS | {"first_stable_modules"}
        if not set(raw) >= EXPECTED_V5_REQUIRED_FIELDS or not set(raw) <= allowed_fields:
            raise TestTierManifestError(
                f"schema_version 5 manifest must contain {sorted(EXPECTED_V5_REQUIRED_FIELDS)} "
                f"(and optional first_stable_modules); found {sorted(raw)}"
            )
    else:
        fields = EXPECTED_TOP_LEVEL_FIELDS
        if schema_version == 4:
            fields = fields | {"first_stable_modules"}
        if set(raw) != fields:
            raise TestTierManifestError(
                f"test tier manifest must contain exactly {sorted(fields)}; found {sorted(raw)}"
            )
    first_stable_modules = raw.get("first_stable_modules", [])
    if not isinstance(first_stable_modules, list) or not all(
        isinstance(module, str) for module in first_stable_modules
    ):
        raise TestTierManifestError("first_stable_modules must be a list of module names")
    fast_support = raw["fast_support"]
    modules, parallel = _load_module_assignments(path.parent, raw["module_files"], schema_version)
    if not isinstance(fast_support, dict):
        raise TestTierManifestError("fast_support must be a TOML table")
    lane_expectations: list[tuple[str, LaneExpectation]] = []
    if schema_version != 5:
        lanes = raw["lanes"]
        if not isinstance(lanes, dict):
            raise TestTierManifestError("lanes must be a TOML table")
        for lane_name, lane_raw in lanes.items():
            if not isinstance(lane_raw, dict) or set(lane_raw) != {"test_count", "test_id_sha256"}:
                found = sorted(lane_raw) if isinstance(lane_raw, dict) else type(lane_raw).__name__
                raise TestTierManifestError(
                    f"lane {lane_name!r} must contain exactly test_count and "
                    f"test_id_sha256; found {found}"
                )
            expectation = LaneExpectation(lane_raw["test_count"], lane_raw["test_id_sha256"])
            lane_expectations.append((lane_name, expectation))
    return TestTierManifest(
        schema_version=schema_version,
        test_count=raw.get("test_count"),
        test_id_sha256=raw.get("test_id_sha256"),
        live_test_id=raw["live_test_id"],
        lanes=tuple(lane_expectations),
        fast_support=tuple(fast_support.items()),
        modules=tuple(modules.items()),
        parallel_modules=parallel,
        first_stable_modules=tuple(first_stable_modules),
    )


def _load_module_assignments(
    directory: Path, names: object, version: int
) -> tuple[dict[str, TestCategory], frozenset[str]]:
    if (
        not isinstance(names, list)
        or not names
        or any(
            not isinstance(name, str)
            or re.fullmatch(r"test-modules-[a-z]+(?:-[a-z]+)*\.toml", name) is None
            for name in names
        )
    ):
        raise TestTierManifestError("module_files must list local test-modules names")
    if names != sorted(set(names)):
        raise TestTierManifestError("module_files must be sorted and unique")
    assignments: dict[str, TestCategory] = {}
    parallel: set[str] = set()
    for name in names:
        path = directory / name
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise TestTierManifestError(
                    f"module file must be regular and not a symlink: {name}"
                )
            fragment = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError, UnicodeError) as exc:
            raise TestTierManifestError(f"cannot load module file {name}: {exc}") from exc
        if set(fragment) != {"modules"} or not isinstance(fragment["modules"], dict):
            raise TestTierManifestError(f"module file {name} must contain only a modules table")
        modules = fragment["modules"]
        for module, value in modules.items():
            if version == 5 and isinstance(value, dict):
                if set(value) != {"category", "parallel"} or value["parallel"] is not True:
                    raise TestTierManifestError(f"invalid parallel opt-in for {module!r}")
                parallel.add(module)
                modules[module] = value["category"]
        entries = _validate_assignment_entries(tuple(modules.items()))
        duplicates = sorted(assignments.keys() & entries.keys())
        if duplicates:
            raise TestTierManifestError(f"duplicate assignments across module files: {duplicates}")
        assignments.update(entries)
    return dict(sorted(assignments.items())), frozenset(parallel)


def validate_manifest_structure(
    project_root: Path, manifest: TestTierManifest
) -> TestTierStructure:
    _validate_scalar_fields(manifest)
    assignments = _validate_assignment_entries(manifest.modules)
    if not manifest.parallel_modules <= assignments.keys():
        raise TestTierManifestError("parallel opt-in for an unknown module")
    fast_support = _validate_support_entries(manifest.fast_support)
    module_paths = discover_test_module_paths(project_root)

    missing = sorted(set(module_paths) - set(assignments))
    stale = sorted(set(assignments) - set(module_paths))
    if missing or stale:
        raise TestTierManifestError(
            f"module assignments do not match tests/test_*.py; missing={missing}, stale={stale}"
        )

    live_module = _test_module_name(manifest.live_test_id, assignments)
    if live_module not in assignments:
        raise TestTierManifestError(f"live_test_id belongs to unknown test module {live_module!r}")
    if assignments[live_module] != "integration":
        raise TestTierManifestError("the live override's base module must remain integration")

    for support_module in fast_support:
        _validate_support_module(project_root=project_root, module_name=support_module)

    return TestTierStructure(
        assignments=assignments, module_paths=module_paths, fast_support=fast_support
    )


def discover_test_module_paths(project_root: Path) -> dict[str, Path]:
    tests_root = project_root / "tests"
    if not tests_root.is_dir():
        raise TestTierManifestError(f"tests directory is unavailable: {tests_root}")
    result: dict[str, Path] = {}
    for category in CATEGORIES:
        category_root = tests_root / category
        if not category_root.is_dir():
            raise TestTierManifestError(f"test category directory is unavailable: {category_root}")
        for path in sorted(category_root.rglob("test_*.py"), key=lambda item: item.as_posix()):
            if path.is_symlink() or not path.is_file():
                raise TestTierManifestError(
                    f"test module must be a regular non-symlink file: {path}"
                )
            relative_module_path = path.relative_to(project_root).with_suffix("")
            module_name = ".".join(relative_module_path.parts)
            if MODULE_NAME_PATTERN.fullmatch(module_name) is None:
                raise TestTierManifestError(f"invalid test module name: {module_name!r}")
            if module_name in result:
                raise TestTierManifestError(f"duplicate test module name: {module_name}")
            result[module_name] = path
    if not result:
        raise TestTierManifestError("no rooted test modules were found")
    return result


def load_test_inventory(module_names: Iterable[str]) -> TestInventory:
    _install_import_roots()
    module_suites: dict[str, unittest.TestSuite] = {}
    all_ids: list[str] = []
    seen_ids: set[str] = set()
    for module_name in sorted(module_names):
        loader = unittest.TestLoader()
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            raise TestTierManifestError(
                f"cannot import test module {module_name}: {type(exc).__name__}: {exc}"
            ) from exc
        suite = loader.loadTestsFromModule(module)
        if loader.errors:
            raise TestTierManifestError(
                f"unittest loader errors for {module_name}: {' | '.join(loader.errors)}"
            )
        module_ids = tuple(_test_ids(suite))
        if not module_ids:
            raise TestTierManifestError(f"test module {module_name} discovers no tests")
        for test_id in module_ids:
            if not test_id.startswith(f"{module_name}."):
                raise TestTierManifestError(
                    f"test {test_id!r} is not owned by expected rooted module {module_name!r}"
                )
            if test_id in seen_ids:
                raise TestTierManifestError(f"duplicate discovered test id: {test_id}")
            seen_ids.add(test_id)
            all_ids.append(test_id)
        module_suites[module_name] = suite
    return TestInventory(test_ids=tuple(all_ids), module_suites=module_suites)


def _class_chain_defines_test_method(
    body: Sequence[ast.stmt],
    class_parts: Sequence[str],
    method_name: str,
) -> bool:
    head, *tail = class_parts
    for node in body:
        if not isinstance(node, ast.ClassDef) or node.name != head:
            continue
        if tail:
            if _class_chain_defines_test_method(node.body, tail, method_name):
                return True
            continue
        if any(
            isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            and member.name == method_name
            for member in node.body
        ):
            return True
    return False


def validate_static_test_inventory(
    manifest: TestTierManifest,
    structure: TestTierStructure,
) -> None:
    """Validate test module ASTs, live_test_id, and first_stable_modules without runtime imports."""
    for module_name, path in sorted(structure.module_paths.items()):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeError) as exc:
            raise TestTierManifestError(
                f"cannot parse test module {module_name}: {type(exc).__name__}: {exc}"
            ) from exc
        has_test_def = any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
            for node in ast.walk(tree)
        )
        has_load_tests = any(
            isinstance(node, ast.FunctionDef) and node.name == "load_tests" for node in tree.body
        )
        has_derived_class = any(
            isinstance(node, ast.ClassDef) and bool(node.bases) for node in tree.body
        )
        if not (has_test_def or has_load_tests or has_derived_class):
            raise TestTierManifestError(f"test module {module_name} defines no test cases")

    live_module = _test_module_name(manifest.live_test_id, structure.assignments)
    live_path = structure.module_paths.get(live_module)
    if live_path is None:
        raise TestTierManifestError(f"live_test_id belongs to unknown test module {live_module!r}")
    remainder = manifest.live_test_id.removeprefix(f"{live_module}.")
    class_chain, separator, method_name = remainder.rpartition(".")
    if not separator or not class_chain or not method_name.startswith("test_"):
        raise TestTierManifestError("live_test_id must name a TestCase class and test_* method")
    live_tree = ast.parse(live_path.read_text(encoding="utf-8"), filename=str(live_path))
    found_live = _class_chain_defines_test_method(
        live_tree.body,
        class_chain.split("."),
        method_name,
    )
    if not found_live:
        raise TestTierManifestError("live_test_id is stale or not defined in its module")

    if manifest.first_stable_modules:
        focus = set(manifest.first_stable_modules)
        if tuple(sorted(focus)) != manifest.first_stable_modules:
            raise TestTierManifestError("first_stable_modules must be nonempty, sorted and unique")
        if any(structure.assignments.get(module) != "integration" for module in focus):
            raise TestTierManifestError(
                "first-stable focus requires registered integration modules"
            )


def validate_test_id_inventory(
    manifest: TestTierManifest,
    structure: TestTierStructure,
    test_ids: Sequence[str],
) -> dict[str, tuple[str, ...]]:
    if len(test_ids) != len(set(test_ids)):
        raise TestTierManifestError("discovered test IDs are not unique")
    sorted_ids = tuple(sorted(test_ids))
    if manifest.test_count is not None and len(sorted_ids) != manifest.test_count:
        raise TestTierManifestError(
            f"test_count mismatch: declared {manifest.test_count}, discovered {len(sorted_ids)}"
        )
    digest = test_id_digest(sorted_ids)
    if manifest.test_id_sha256 is not None and digest != manifest.test_id_sha256:
        raise TestTierManifestError(
            f"test_id_sha256 mismatch: declared {manifest.test_id_sha256}, discovered {digest}"
        )
    for test_id in sorted_ids:
        _test_module_name(test_id, structure.assignments)
    if manifest.live_test_id not in sorted_ids:
        raise TestTierManifestError("live_test_id is stale or not discovered")
    lanes = partition_test_ids(manifest, structure, sorted_ids)
    _validate_lane_partition(lanes=lanes, all_ids=frozenset(sorted_ids))
    if manifest.lanes:
        _validate_declared_lane_inventory(manifest=manifest, lanes=lanes)
    return lanes


def partition_test_ids(
    manifest: TestTierManifest, structure: TestTierStructure, test_ids: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    categories: dict[str, list[str]] = {category: [] for category in CATEGORIES}
    live: list[str] = []
    for test_id in sorted(test_ids):
        module_name = _test_module_name(test_id, structure.assignments)
        try:
            category = structure.assignments[module_name]
        except KeyError as exc:
            raise TestTierManifestError(f"test ID {test_id!r} has no module assignment") from exc
        if test_id == manifest.live_test_id:
            live.append(test_id)
            continue
        categories[category].append(test_id)
    fast = categories["unit"] + categories["contract"] + categories["architecture"]
    extended = tuple(sorted(categories["integration"] + categories["system"]))
    result = {
        "unit": tuple(categories["unit"]),
        "contract": tuple(categories["contract"]),
        "architecture": tuple(categories["architecture"]),
        "fast": tuple(sorted(fast)),
        "integration": tuple(categories["integration"]),
        "system": tuple(categories["system"]),
        "extended": extended,
        "live": tuple(live),
    }
    if manifest.schema_version == 4 or (
        manifest.schema_version == 5 and manifest.first_stable_modules
    ):
        result.update(_first_stable_partition(manifest, structure, extended))
    return result


def _first_stable_partition(
    manifest: TestTierManifest, structure: TestTierStructure, extended: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """Keep complete registered integration modules together, including class fixtures."""
    focus = set(manifest.first_stable_modules)
    if not focus or tuple(sorted(focus)) != manifest.first_stable_modules:
        raise TestTierManifestError("first_stable_modules must be nonempty, sorted and unique")
    if any(structure.assignments.get(module) != "integration" for module in focus):
        raise TestTierManifestError("first-stable focus requires registered integration modules")
    focused, remaining = [], []
    seen = set()
    for identifier in extended:
        module = _test_module_name(identifier, structure.assignments)
        if module in focus:
            focused.append(identifier)
            seen.add(module)
        else:
            remaining.append(identifier)
    if seen != focus:
        raise TestTierManifestError(
            f"first-stable modules have no non-live cases: {sorted(focus - seen)}"
        )
    return {"first-stable-focused": tuple(focused), "first-stable-remaining": tuple(remaining)}


def _test_module_name(test_id: str, module_names: Collection[str]) -> str:
    matches = []
    prefix, separator, _ = test_id.rpartition(".")
    while separator:
        if prefix in module_names:
            matches.append(prefix)
        prefix, separator, _ = prefix.rpartition(".")
    if len(matches) != 1:
        raise TestTierManifestError(
            f"test ID {test_id!r} must have exactly one rooted module owner; "
            f"found {sorted(matches)}"
        )
    return matches[0]


def test_id_digest(test_ids: Iterable[str]) -> str:
    payload = "".join(f"{test_id}\n" for test_id in sorted(test_ids)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def module_map_digest(assignments: dict[str, TestCategory]) -> str:
    payload = "".join(
        f"{module_name}\t{assignments[module_name]}\n" for module_name in sorted(assignments)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def run_validation(manifest_path: Path = DEFAULT_MANIFEST_PATH) -> None:
    manifest = load_test_tier_manifest(manifest_path)
    structure = validate_manifest_structure(PROJECT_ROOT, manifest)
    validate_static_test_inventory(manifest, structure)
    category_module_counts = Counter(structure.assignments.values())
    inventory = load_test_inventory(structure.assignments)
    lanes = validate_test_id_inventory(manifest, structure, inventory.test_ids)
    print(
        f"Validated {len(inventory.test_ids)} tests across "
        f"{len(structure.assignments)} explicit modules "
        f"(parallel_eligible={len(manifest.parallel_modules)})."
    )
    print(f"module_map sha256:{module_map_digest(structure.assignments)}")
    for category in CATEGORIES:
        print(
            f"{category}: {category_module_counts[category]} modules, "
            f"{len(lanes[category])} tests, sha256:{test_id_digest(lanes[category])}"
        )
    print(f"fast: {len(lanes['fast'])} tests, sha256:{test_id_digest(lanes['fast'])}")
    print(f"extended: {len(lanes['extended'])} tests, sha256:{test_id_digest(lanes['extended'])}")
    for name in FIRST_STABLE_LANES:
        if name in lanes:
            print(f"{name}: {len(lanes[name])} tests, sha256:{test_id_digest(lanes[name])}")
    print(f"live: {len(lanes['live'])} test, sha256:{test_id_digest(lanes['live'])}")
    print(f"all: {len(inventory.test_ids)} tests, sha256:{test_id_digest(inventory.test_ids)}")


def parse_shard_spec(raw: str) -> tuple[int, int]:
    _install_import_roots()
    from tools.release_gate_runner.nonlive_tests import parse_shard

    try:
        return parse_shard(raw)
    except ValueError as exc:
        raise TestTierManifestError(str(exc)) from exc


def _validate_shard_tuple(shard: tuple[int, int]) -> tuple[int, int]:
    _install_import_roots()
    from tools.release_gate_runner.nonlive_tests import validate_shard

    try:
        return validate_shard(shard)
    except ValueError as exc:
        raise TestTierManifestError(str(exc)) from exc


def partition_lane_shards(
    selected_ids: Sequence[str],
    module_names: Collection[str],
    *,
    eligible: Collection[str],
    shard_count: int,
) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    _install_import_roots()
    from tools.release_gate_runner.nonlive_tests import partition_shards

    by_module: dict[str, list[str]] = {}
    for test_id in sorted(selected_ids):
        by_module.setdefault(_test_module_name(test_id, module_names), []).append(test_id)
    try:
        return partition_shards(by_module, eligible=frozenset(eligible), shard_count=shard_count)
    except ValueError as exc:
        raise TestTierManifestError(str(exc)) from exc


def run_lane(
    lane: LaneName | FirstStableLane,
    *,
    verbosity: int,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    parallel: bool = False,
    shard: tuple[int, int] | None = None,
) -> bool:
    if shard is not None:
        shard_index, shard_count = _validate_shard_tuple(shard)
        if lane == "live":
            raise TestTierManifestError("sharded execution requires a non-live release lane")
    if parallel:
        if lane == "live":
            raise TestTierManifestError("parallel execution requires a non-live release lane")

        _install_import_roots()
        from tools.release_gate_runner.nonlive_tests import has_closed_environment

        if not has_closed_environment():
            raise TestTierManifestError(
                "parallel non-live tests require the closed test environment"
            )
    manifest = load_test_tier_manifest(manifest_path)
    structure = validate_manifest_structure(PROJECT_ROOT, manifest)
    if lane == "first-stable-focused" and not manifest.lanes:
        if manifest.schema_version != 5 or not manifest.first_stable_modules:
            raise TestTierManifestError("no first-stable selection in this manifest version")
        focus = manifest.first_stable_modules
        if tuple(sorted(set(focus))) != focus:
            raise TestTierManifestError("first_stable_modules must be nonempty, sorted and unique")
        if any(structure.assignments.get(module) != "integration" for module in focus):
            raise TestTierManifestError(
                "first-stable focus requires registered integration modules"
            )
        inventory = load_test_inventory(focus)
        _require_live_test_discovered_when_module_loaded(
            manifest=manifest, structure=structure, inventory=inventory
        )
        selected_ids = tuple(
            sorted(tid for tid in inventory.test_ids if tid != manifest.live_test_id)
        )
        seen_modules = {_test_module_name(tid, structure.assignments) for tid in selected_ids}
        if seen_modules != set(focus):
            raise TestTierManifestError(
                f"first-stable modules have no non-live cases: {sorted(set(focus) - seen_modules)}"
            )
        suites = inventory.module_suites
    else:
        base_lane = "extended" if lane in FIRST_STABLE_LANES else lane
        module_names = _module_names_for_lane(base_lane, structure, manifest)
        inventory = load_test_inventory(module_names)
        selected_ids = _selected_lane_ids(
            lane=base_lane, manifest=manifest, inventory=inventory, structure=structure
        )
        if manifest.lanes:
            _validate_declared_lane(
                lane=base_lane, test_ids=selected_ids, expectation=dict(manifest.lanes)[base_lane]
            )
        suites = inventory.module_suites
        if lane in FIRST_STABLE_LANES:
            if manifest.schema_version not in (4, 5) or not manifest.first_stable_modules:
                raise TestTierManifestError("no first-stable selection in this manifest version")
            parts = _first_stable_partition(manifest, structure, selected_ids)
            if manifest.lanes:
                for name, ids in parts.items():
                    _validate_declared_lane(
                        lane=name, test_ids=ids, expectation=dict(manifest.lanes)[name]
                    )
            selected_ids = parts[lane]
            focus = set(manifest.first_stable_modules)
            suites = {
                module: suite
                for module, suite in suites.items()
                if (module in focus) == (lane == "first-stable-focused")
            }
    if not selected_ids:
        raise TestTierManifestError(f"lane {lane!r} selects no tests")
    label = str(lane)
    if shard is not None:
        shards = partition_lane_shards(
            selected_ids,
            structure.assignments,
            eligible=manifest.parallel_modules,
            shard_count=shard_count,
        )
        shard_modules, selected_ids = shards[shard_index - 1]
        suites = {module: suites[module] for module in shard_modules}
        label = f"{lane} (shard {shard_index}/{shard_count})"
    print(
        f"Running {label}: {len(suites)} module(s), {len(selected_ids)} test(s), "
        f"sha256:{test_id_digest(selected_ids)}",
        flush=True,
    )
    if parallel:
        from tools.release_gate_runner.nonlive_tests import MAX_WORKERS, run_selection

        return run_selection(
            suites,
            selected_ids,
            verbosity,
            min(MAX_WORKERS, os.process_cpu_count() or 1),
            eligible=manifest.parallel_modules,
        )
    suite = _filtered_combined_suite(module_suites=suites, included_ids=frozenset(selected_ids))
    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    return result.wasSuccessful()


def _validate_scalar_fields(manifest: TestTierManifest) -> None:
    if type(manifest.schema_version) is not int or manifest.schema_version not in (3, 4, 5):
        raise TestTierManifestError("schema_version must be integer 3, 4, or 5")
    if manifest.schema_version == 3 and manifest.first_stable_modules:
        raise TestTierManifestError("first-stable modules require manifest version 4 or 5")
    if not isinstance(manifest.live_test_id, str) or not manifest.live_test_id.strip():
        raise TestTierManifestError("live_test_id must be a non-empty string")
    if manifest.schema_version == 5:
        if manifest.test_count is not None or manifest.test_id_sha256 is not None or manifest.lanes:
            raise TestTierManifestError(
                "schema_version 5 retires test_count, test_id_sha256, and lane hash locks"
            )
        if manifest.first_stable_modules and (
            tuple(sorted(set(manifest.first_stable_modules))) != manifest.first_stable_modules
        ):
            raise TestTierManifestError("first_stable_modules must be nonempty, sorted and unique")
        return
    if type(manifest.test_count) is not int or manifest.test_count <= 0:
        raise TestTierManifestError("test_count must be a positive integer")
    if (
        not isinstance(manifest.test_id_sha256, str)
        or SHA256_PATTERN.fullmatch(manifest.test_id_sha256) is None
    ):
        raise TestTierManifestError("test_id_sha256 must be 64 lowercase hexadecimal digits")
    lane_names = tuple(lane_name for lane_name, _expectation in manifest.lanes)
    all_lanes = (*LANES, *FIRST_STABLE_LANES) if manifest.schema_version == 4 else LANES
    if lane_names != all_lanes:
        raise TestTierManifestError(
            f"lane declarations must appear exactly in order {list(all_lanes)}; "
            f"found {list(lane_names)}"
        )
    for lane_name, expectation in manifest.lanes:
        if type(expectation.test_count) is not int or expectation.test_count <= 0:
            raise TestTierManifestError(f"lane {lane_name} test_count must be a positive integer")
        if (
            not isinstance(expectation.test_id_sha256, str)
            or SHA256_PATTERN.fullmatch(expectation.test_id_sha256) is None
        ):
            raise TestTierManifestError(
                f"lane {lane_name} test_id_sha256 must be 64 lowercase hexadecimal digits"
            )


def _validate_assignment_entries(
    entries: tuple[tuple[str, str], ...],
) -> dict[str, TestCategory]:
    if not entries:
        raise TestTierManifestError("modules must not be empty")
    keys = tuple(key for key, _value in entries)
    if keys != tuple(sorted(keys)):
        raise TestTierManifestError("module assignments must be lexicographically sorted")
    if len(keys) != len(set(keys)):
        raise TestTierManifestError("module assignments contain a duplicate key")
    result: dict[str, TestCategory] = {}
    for module_name, category in entries:
        if not isinstance(module_name, str) or MODULE_NAME_PATTERN.fullmatch(module_name) is None:
            raise TestTierManifestError(f"invalid test module assignment key: {module_name!r}")
        if not isinstance(category, str) or category not in CATEGORIES:
            raise TestTierManifestError(
                f"{module_name} category must be one of {list(CATEGORIES)}; found {category!r}"
            )
        path_category = module_name.split(".", 2)[1]
        if path_category != category:
            raise TestTierManifestError(
                f"{module_name} path category {path_category!r} does not match "
                f"declared category {category!r}"
            )
        result[module_name] = category
    return result


def _validate_support_entries(
    entries: tuple[tuple[str, str], ...],
) -> dict[str, TestCategory]:
    keys = tuple(key for key, _value in entries)
    if keys != tuple(sorted(keys)):
        raise TestTierManifestError("fast_support entries must be lexicographically sorted")
    if len(keys) != len(set(keys)):
        raise TestTierManifestError("fast_support contains a duplicate key")
    result: dict[str, TestCategory] = {}
    for module_name, category in entries:
        if (
            not isinstance(module_name, str)
            or SUPPORT_MODULE_PATTERN.fullmatch(module_name) is None
        ):
            raise TestTierManifestError(f"invalid fast support module: {module_name!r}")
        if category not in {"unit", "contract"}:
            raise TestTierManifestError(
                f"fast support {module_name} must be assigned to unit or contract"
            )
        result[module_name] = category
    return result


def _validate_support_module(*, project_root: Path, module_name: str) -> None:
    relative_parts = module_name.split(".")
    path = project_root.joinpath(*relative_parts).with_suffix(".py")
    if path.is_symlink() or not path.is_file():
        raise TestTierManifestError(
            f"declared fast support must be a regular non-symlink module: {module_name}"
        )


def _install_import_roots() -> None:
    path = str(PROJECT_ROOT)
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)


def _test_ids(suite: unittest.TestSuite) -> Iterator[str]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _test_ids(item)
        else:
            test_id = item.id()
            if not isinstance(test_id, str) or not test_id:
                raise TestTierManifestError("unittest returned an empty or non-string test ID")
            yield test_id


def _validate_lane_partition(*, lanes: dict[str, tuple[str, ...]], all_ids: frozenset[str]) -> None:
    operational = ("fast", "extended", "live")
    lane_sets = {lane: frozenset(lanes[lane]) for lane in operational}
    for index, left in enumerate(operational):
        for right in operational[index + 1 :]:
            overlap = lane_sets[left] & lane_sets[right]
            if overlap:
                raise TestTierManifestError(f"lanes {left} and {right} overlap: {sorted(overlap)}")
    union = frozenset().union(*(lane_sets[lane] for lane in operational))
    if union != all_ids:
        raise TestTierManifestError(
            f"operational lanes do not cover inventory; "
            f"missing={sorted(all_ids - union)}, extra={sorted(union - all_ids)}"
        )


def _validate_declared_lane_inventory(
    *, manifest: TestTierManifest, lanes: dict[str, tuple[str, ...]]
) -> None:
    expectations = dict(manifest.lanes)
    for lane in expectations:
        _validate_declared_lane(lane=lane, test_ids=lanes[lane], expectation=expectations[lane])


def _validate_declared_lane(
    *, lane: str, test_ids: Sequence[str], expectation: LaneExpectation
) -> None:
    if len(test_ids) != expectation.test_count:
        raise TestTierManifestError(
            f"lane {lane} test_count mismatch: declared {expectation.test_count}, "
            f"discovered {len(test_ids)}"
        )
    digest = test_id_digest(test_ids)
    if digest != expectation.test_id_sha256:
        raise TestTierManifestError(
            f"lane {lane} test_id_sha256 mismatch: declared "
            f"{expectation.test_id_sha256}, discovered {digest}"
        )


def _module_names_for_lane(
    lane: LaneName, structure: TestTierStructure, manifest: TestTierManifest
) -> tuple[str, ...]:
    if lane == "live":
        return (_test_module_name(manifest.live_test_id, structure.assignments),)
    if lane == "fast":
        categories = FAST_CATEGORIES
    elif lane == "extended":
        categories = EXTENDED_CATEGORIES
    else:
        categories = frozenset({lane})
    return tuple(
        module_name
        for module_name, category in sorted(structure.assignments.items())
        if category in categories
    )


def _require_live_test_discovered_when_module_loaded(
    *,
    manifest: TestTierManifest,
    inventory: TestInventory,
    structure: TestTierStructure | None = None,
) -> None:
    if structure is not None:
        live_module = _test_module_name(manifest.live_test_id, structure.assignments)
        live_loaded = live_module in inventory.module_suites
    else:
        live_loaded = any(
            manifest.live_test_id.startswith(f"{module_name}.")
            for module_name in inventory.module_suites
        )
    if live_loaded and manifest.live_test_id not in inventory.test_ids:
        raise TestTierManifestError("live_test_id is stale or not discovered")


def _selected_lane_ids(
    *,
    lane: LaneName,
    manifest: TestTierManifest,
    inventory: TestInventory,
    structure: TestTierStructure | None = None,
) -> tuple[str, ...]:
    if lane == "live":
        if manifest.live_test_id not in inventory.test_ids:
            raise TestTierManifestError("live_test_id is stale or not discovered")
        return (manifest.live_test_id,)
    _require_live_test_discovered_when_module_loaded(
        manifest=manifest, structure=structure, inventory=inventory
    )
    selected = tuple(
        sorted(test_id for test_id in inventory.test_ids if test_id != manifest.live_test_id)
    )
    if lane not in {"integration", "extended"} and len(selected) != len(inventory.test_ids):
        raise TestTierManifestError(f"live override leaked into unexpected lane {lane}")
    return selected


def _filtered_combined_suite(
    *, module_suites: dict[str, unittest.TestSuite], included_ids: frozenset[str]
) -> unittest.TestSuite:
    return unittest.TestSuite(
        _filter_suite(module_suites[module_name], included_ids=included_ids)
        for module_name in sorted(module_suites)
    )


def _filter_suite(
    suite: unittest.TestSuite,
    *,
    included_ids: frozenset[str],
) -> unittest.TestSuite:
    selected: list[unittest.TestSuite | unittest.TestCase] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            child = _filter_suite(item, included_ids=included_ids)
            if child.countTestCases():
                selected.append(child)
        elif item.id() in included_ids:
            selected.append(item)
    return unittest.TestSuite(selected)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate or run explicit unittest tiers. Full discovery remains unchanged."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="load all modules and validate the exact inventory")
    run_parser = subparsers.add_parser("run", help="run one explicit tier or lane")
    run_parser.add_argument("lane", choices=LANES)
    commands = [run_parser]
    for lane in FIRST_STABLE_LANES:
        command = subparsers.add_parser(lane, help=f"run the {lane} extended test selection")
        command.set_defaults(lane=lane)
        commands.append(command)
    for command in commands:
        command.add_argument("-v", "--verbose", action="count", default=0)
        command.add_argument(
            "--parallel", action="store_true", help="run reviewed non-live modules concurrently"
        )
        command.add_argument(
            "--isolated-env",
            action="store_true",
            help="re-invoke inside a sanitized closed worker environment for local R&D parallel runs",
        )
        command.add_argument(
            "--shard",
            default=None,
            metavar="K/N",
            help=f"run deterministic module shard K of N (1 <= K <= N <= {MAX_SHARDS})",
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    try:
        if args.command == "validate":
            run_validation()
            return 0
        shard = parse_shard_spec(args.shard) if args.shard is not None else None
        if shard is not None and args.lane == "live":
            raise TestTierManifestError("sharded execution requires a non-live release lane")
        if args.isolated_env:
            if args.lane == "live":
                raise TestTierManifestError("isolated environment requires a non-live lane")
            _install_import_roots()
            from tools.release_gate_runner.nonlive_tests import (
                has_closed_environment,
                worker_environment,
            )

            if not has_closed_environment():
                forwarded = [arg for arg in raw_argv if arg != "--isolated-env"]
                with tempfile.TemporaryDirectory(prefix="brane-tier-env-", dir="/tmp") as tmp:
                    env = worker_environment(Path(tmp).resolve() / "home")
                    completed = subprocess.run(
                        [sys.executable, "-B", str(Path(__file__).resolve()), *forwarded],
                        env=env,
                        cwd=PROJECT_ROOT,
                        stdin=subprocess.DEVNULL,
                        check=False,
                    )
                    return completed.returncode
        verbosity = 2 if args.verbose else 1
        return (
            0
            if run_lane(args.lane, verbosity=verbosity, parallel=args.parallel, shard=shard)
            else 1
        )
    except TestTierManifestError as exc:
        print(f"test tier error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
