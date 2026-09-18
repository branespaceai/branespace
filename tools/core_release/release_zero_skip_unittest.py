#!/usr/bin/env python3
"""Run an exact release unittest selection against installed Core only."""

from __future__ import annotations

import argparse
import importlib
import importlib.machinery
import os
import stat
import sys
import types
import unittest
from pathlib import Path

_MAX_EXACT_TESTS = 10_000


class ReleaseZeroSkipError(RuntimeError):
    """The exact release test boundary is invalid."""


def main(argv: list[str] | None = None) -> int:
    """Validate the artifact boundary and run the exact selected tests."""

    parser = argparse.ArgumentParser(
        description="Run exact Core release tests with skips forbidden."
    )
    parser.add_argument("--expected-tests", required=True, type=int)
    parser.add_argument("test_names", nargs="+")
    arguments = parser.parse_args(argv)
    try:
        core_runtime = _canonical_core_runtime()
        expected_tests = _expected_test_count(arguments.expected_tests)
        test_names = _exact_test_names(arguments.test_names)
        _require_installed_core(core_runtime)
        _synthesize_package("tests", core_runtime / "tests")
        _synthesize_package("tools", core_runtime / "tools")
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromNames(test_names)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    except (OSError, ReleaseZeroSkipError) as exc:
        print(f"release zero-skip error: {exc}", file=sys.stderr)
        return 2
    accepted = (
        result.wasSuccessful()
        and result.testsRun == expected_tests
        and not result.skipped
        and not result.expectedFailures
        and not result.unexpectedSuccesses
    )
    if not accepted:
        print(
            "release zero-skip result rejected: "
            f"tests_run={result.testsRun}, expected_tests={expected_tests}, "
            f"failures={len(result.failures)}, errors={len(result.errors)}, "
            f"skips={len(result.skipped)}, "
            f"expected_failures={len(result.expectedFailures)}, "
            f"unexpected_successes={len(result.unexpectedSuccesses)}",
            file=sys.stderr,
        )
    return int(not accepted)


def _canonical_core_runtime() -> Path:
    runner = _canonical_regular_file(
        Path(__file__).absolute(),
        label="release zero-skip runner",
    )
    core_runtime = _canonical_directory(runner.parents[2], label="Core runtime")
    expected_runner = core_runtime / "tools" / "core_release" / runner.name
    if runner != expected_runner:
        raise ReleaseZeroSkipError("runner does not belong to the pinned Core runtime")
    return core_runtime


def _expected_test_count(value: int) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_EXACT_TESTS:
        raise ReleaseZeroSkipError("expected test count is invalid")
    return value


def _exact_test_names(values: list[str]) -> tuple[str, ...]:
    names = tuple(values)
    if (
        not names
        or len(names) > _MAX_EXACT_TESTS
        or len(names) != len(set(names))
        or any(not name.startswith("tests.") or not _valid_test_name(name) for name in names)
    ):
        raise ReleaseZeroSkipError("exact test selection is invalid")
    return names


def _valid_test_name(value: str) -> bool:
    return bool(value) and all(part.isidentifier() for part in value.split("."))


def _require_installed_core(core_runtime: Path) -> None:
    if "branespace" in sys.modules:
        raise ReleaseZeroSkipError("Core was imported before artifact validation")
    environment = _canonical_directory(
        Path(sys.prefix),
        label="authenticated Python environment",
    )
    try:
        module = importlib.import_module("branespace")
    except (ImportError, OSError) as exc:
        raise ReleaseZeroSkipError("installed Core is unavailable") from exc
    module_file = getattr(module, "__file__", None)
    if type(module_file) is not str:
        raise ReleaseZeroSkipError("installed Core has no exact module origin")
    origin = _canonical_regular_file(Path(module_file), label="installed Core module")
    if _is_within(origin, core_runtime):
        raise ReleaseZeroSkipError("Core resolved from the pinned source checkout")
    if not _is_within(origin, environment):
        raise ReleaseZeroSkipError("Core resolved outside the authenticated Python environment")
    package_paths = getattr(module, "__path__", None)
    if package_paths is None:
        raise ReleaseZeroSkipError("installed Core is not a package")
    resolved_paths = tuple(
        _canonical_directory(Path(value), label="installed Core package") for value in package_paths
    )
    if not resolved_paths or any(_is_within(path, core_runtime) for path in resolved_paths):
        raise ReleaseZeroSkipError("Core package path entered the pinned source checkout")
    if any(not _is_within(path, environment) for path in resolved_paths):
        raise ReleaseZeroSkipError("Core package path left the authenticated Python environment")


def _synthesize_package(name: str, root: Path) -> None:
    if name in sys.modules:
        raise ReleaseZeroSkipError(f"{name} package was imported before runner custody")
    package_root = _canonical_directory(root, label=f"{name} package")
    package = types.ModuleType(name)
    package.__package__ = name
    package.__path__ = [str(package_root)]
    specification = importlib.machinery.ModuleSpec(name, loader=None, is_package=True)
    specification.submodule_search_locations = package.__path__
    package.__spec__ = specification
    sys.modules[name] = package


def _canonical_regular_file(path: Path, *, label: str) -> Path:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
        resolved_status = resolved.stat()
    except OSError as exc:
        raise ReleaseZeroSkipError(f"{label} is unavailable") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISREG(status.st_mode)
        or not stat.S_ISREG(resolved_status.st_mode)
        or path != resolved
    ):
        raise ReleaseZeroSkipError(f"{label} is not a canonical regular file")
    return resolved


def _canonical_directory(path: Path, *, label: str) -> Path:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
        resolved_status = resolved.stat()
    except OSError as exc:
        raise ReleaseZeroSkipError(f"{label} is unavailable") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISDIR(status.st_mode)
        or not stat.S_ISDIR(resolved_status.st_mode)
        or path != resolved
    ):
        raise ReleaseZeroSkipError(f"{label} is not a canonical directory")
    return resolved


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
