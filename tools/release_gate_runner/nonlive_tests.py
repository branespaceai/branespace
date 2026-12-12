"""Run reviewed independent test modules under the retained non-live phase process group."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from collections import Counter
from functools import partial
from pathlib import Path

MAX_WORKERS = 8
MAX_SHARDS = 16
SHARD_SPEC_PATTERN = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)\Z")
MODULE_POLICY = Path(__file__).with_name("nonlive_parallel_modules.toml")
ROOT = Path(__file__).resolve().parents[2]


def validate_shard(shard: object) -> tuple[int, int]:
    if (
        not isinstance(shard, tuple)
        or len(shard) != 2
        or type(shard[0]) is not int
        or type(shard[1]) is not int
        or not (1 <= shard[0] <= shard[1] <= MAX_SHARDS)
    ):
        raise ValueError(f"shard must satisfy 1 <= K <= N <= {MAX_SHARDS}; got {shard!r}")
    return shard[0], shard[1]


def parse_shard(raw: object) -> tuple[int, int]:
    if not isinstance(raw, str) or (match := SHARD_SPEC_PATTERN.fullmatch(raw)) is None:
        raise ValueError(
            f"invalid --shard {raw!r}: expected K/N with positive integers (1 <= K <= N <= {MAX_SHARDS})"
        )
    return validate_shard((int(match.group(1)), int(match.group(2))))


def partition_shards(
    by_module: dict[str, list[str]], *, eligible: set[str] | frozenset[str], shard_count: int
) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    validate_shard((1, shard_count))
    if len(by_module) < shard_count:
        raise ValueError(
            f"cannot split {len(by_module)} module(s) across {shard_count} non-empty shards"
        )
    buckets: list[list[str]] = [[] for _ in range(shard_count)]
    total_ids = [0] * shard_count
    serial_ids = [0] * shard_count
    for module in sorted(by_module.keys() & eligible, key=lambda m: (-len(by_module[m]), m)):
        idx = min(range(shard_count), key=lambda i: (total_ids[i], len(buckets[i]), i))
        buckets[idx].append(module)
        total_ids[idx] += len(by_module[module])
    for module in sorted(by_module.keys() - eligible, key=lambda m: (-len(by_module[m]), m)):
        idx = min(
            range(shard_count),
            key=lambda i: (0 if buckets[i] else -1, serial_ids[i], total_ids[i], i),
        )
        buckets[idx].append(module)
        count = len(by_module[module])
        serial_ids[idx] += count
        total_ids[idx] += count
    return tuple(
        (
            tuple(sorted(bucket)),
            tuple(sorted(tid for module in bucket for tid in by_module[module])),
        )
        for bucket in buckets
    )


def isolated_modules(known=None) -> frozenset[str]:
    groups = tomllib.loads(MODULE_POLICY.read_text(encoding="utf-8"))["modules"]
    names = [f"{namespace}.{module}" for namespace, modules in groups.items() for module in modules]
    if len(set(names)) != len(names):
        raise ValueError("duplicate independent test module")
    if known is not None and not set(names) <= set(known):
        raise ValueError("independent test policy includes an unknown module")
    return frozenset(names)


def partition(by_module, *, eligible, workers):
    if not 1 <= workers <= MAX_WORKERS:
        raise ValueError("invalid non-live worker count")
    # Keep module and class fixtures on one interpreter. Large modules go first.
    shards: list[list[str]] = [[] for _ in range(workers)]
    weights = [0] * workers
    for module in sorted(eligible & by_module.keys(), key=lambda key: (-len(by_module[key]), key)):
        index = min(range(workers), key=weights.__getitem__)
        shards[index].append(module)
        weights[index] += len(by_module[module])
    return [sorted(modules) for modules in shards if modules], sorted(by_module.keys() - eligible)


class WorkerOutput:
    """Keep unittest result lines intact when workers or tests also write diagnostics."""

    def __init__(self, stream):
        self.stream = stream
        self.partial = ""

    def write(self, text):
        complete, newline, self.partial = (self.partial + text).rpartition("\n")
        if newline:
            self.stream.write(complete + newline)
        if len(self.partial) > 4096:
            self.stream.write(self.partial)
            self.partial = ""

    def flush(self):
        # unittest explicitly flushes the partial description before executing its test.
        self.stream.flush()


class CoverageResult(unittest.TextTestResult):
    def __init__(self, expected, fixture_ids, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.expected = expected
        self.fixture_ids = fixture_ids
        self.started = set()
        self.completed = set()
        self.settled_fixtures = set()

    def _account_fixture(self, identifier: str, label: str) -> None:
        fixture = self.fixture_ids.get(identifier, ())
        if not fixture:
            return
        if self.started.intersection(fixture):
            raise ValueError(f"duplicate {label} non-live fixture {identifier}")
        if identifier not in self.settled_fixtures:
            if self.completed.intersection(fixture):
                raise ValueError(f"duplicate {label} non-live fixture {identifier}")
            self.settled_fixtures.add(identifier)
            self.completed.update(fixture)

    def startTest(self, test):
        identifier = test.id()
        if (
            identifier not in self.expected
            or identifier in self.started
            or identifier in self.completed
        ):
            raise ValueError(f"unexpected or duplicate non-live test {identifier}")
        self.started.add(identifier)
        super().startTest(test)

    def stopTest(self, test):
        identifier = test.id()
        self.started.remove(identifier)
        self.completed.add(identifier)
        super().stopTest(test)

    def addSkip(self, test, reason):
        # unittest reports setUpModule/setUpClass SkipTest via _ErrorHolder,
        # and may emit further skip/error outcomes on the same holder during cleanups.
        self._account_fixture(test.id(), "skipped")
        super().addSkip(test, reason)

    def addError(self, test, err):
        # unittest reports setUpModule/setUpClass exceptions via _ErrorHolder,
        # and may emit further error/skip outcomes on the same holder during cleanups.
        self._account_fixture(test.id(), "failed")
        super().addError(test, err)


def run_checked(suites, by_module, verbosity, *, stream=None):
    from tools.repository import test_tiers as tiers

    ids = tuple(identifier for module in by_module for identifier in by_module[module])
    expected = frozenset(ids)
    if not expected or len(expected) != len(ids):
        raise ValueError("non-live execution requires distinct test IDs")
    fixture_ids: dict[str, set[str]] = {}
    for module, identifiers in by_module.items():
        fixture_ids[f"setUpModule ({module})"] = set(identifiers)
        for identifier in identifiers:
            name = identifier.rsplit(".", 1)[0]
            fixture_ids.setdefault(f"setUpClass ({name})", set()).add(identifier)
    suite = tiers._filtered_combined_suite(module_suites=suites, included_ids=expected)
    if verbosity >= 2 and stream is None:
        stream = WorkerOutput(sys.stderr)
    result = unittest.TextTestRunner(
        stream=stream,
        verbosity=verbosity,
        descriptions=verbosity < 2,
        resultclass=partial(CoverageResult, expected, fixture_ids),
    ).run(suite)
    if result.started or result.completed != expected:
        missing = sorted(expected - result.completed)
        raise ValueError(
            f"non-live test results are incomplete ({len(missing)} missing): {missing[:3]}"
        )
    return {
        "count": len(result.completed),
        "sha256": tiers.test_id_digest(result.completed),
        "ran": result.testsRun,
        "skips": len(result.skipped),
        "passed": result.wasSuccessful(),
    }


def selected_modules(suites, selected_ids):
    from tools.repository import test_tiers as tiers

    selected = frozenset(selected_ids)
    by_module = {
        module: tuple(case for case in tiers._test_ids(suite) if case in selected)
        for module, suite in suites.items()
    }
    found = Counter(identifier for identifiers in by_module.values() for identifier in identifiers)
    if len(selected) != len(selected_ids) or found != Counter(selected):
        raise ValueError("overlapping or incomplete non-live test selection")
    return {module: ids for module, ids in by_module.items() if ids}


def run_worker(root: Path, verbosity: int) -> bool:
    from tools.repository import test_tiers as tiers

    plan = json.loads((root / "selection.json").read_bytes())
    modules = plan["modules"]
    eligible = isolated_modules()
    if not modules or modules != sorted(set(modules)) or not set(modules) <= eligible:
        raise ValueError("worker received an unreviewed module")
    inventory = tiers.load_test_inventory(modules)
    manifest = tiers.load_test_tier_manifest()
    live = manifest.live_test_id
    tiers._require_live_test_discovered_when_module_loaded(
        manifest=manifest,
        inventory=inventory,
    )
    ids = tuple(identifier for identifier in inventory.test_ids if identifier != live)
    if (len(ids), tiers.test_id_digest(ids)) != (plan["count"], plan["sha256"]):
        raise ValueError("worker discovery differs from the verified non-live inventory")
    result = run_checked(
        inventory.module_suites,
        selected_modules(inventory.module_suites, ids),
        verbosity,
        stream=WorkerOutput(sys.stderr),
    )
    with (root / "result.json").open("x", encoding="utf-8") as file:
        json.dump(result, file)
    return result["passed"]


def has_closed_environment():
    from tools.release_foundation.errors import ReleaseValidationError
    from tools.release_support.non_live import _test_child_environment

    if sys.platform == "darwin":
        # macOS initializes this preference in a new interpreter even with an empty
        # environment. No host preference belongs in the non-live fixture scope.
        os.environ.pop("__CF_USER_TEXT_ENCODING", None)
    try:
        return _test_child_environment(os.environ) == dict(os.environ)
    except ReleaseValidationError:
        return False


def worker_environment(home: Path):
    from tools.release_gate_runner.execution import sanitized_environment
    from tools.release_support.non_live import _test_child_environment

    home.mkdir(mode=0o700)
    for subdir in ("tmp", ".cache", ".config", ".local", ".local/share"):
        (home / subdir).mkdir(mode=0o700)
    return _test_child_environment(sanitized_environment(home))


def run_shards(shards, by_module, verbosity, work: Path):
    from tools.repository import test_tiers as tiers

    pending = {}
    results = []
    interrupted = 0

    def request_stop(signum, _frame):
        nonlocal interrupted
        # Do not raise between Popen returning and registering its process handle.
        interrupted = signum

    old_signals = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for index, modules in enumerate(shards):
            if interrupted:
                break
            home = work / str(index)
            environment = worker_environment(home)
            ids = [identifier for module in modules for identifier in by_module[module]]
            coverage = {"count": len(ids), "sha256": tiers.test_id_digest(ids)}
            (home / "selection.json").write_text(json.dumps({"modules": modules, **coverage}))
            # Inherit the retained phase group, bounded output and canonical interpreter
            # environment (in particular PYTHONHASHSEED). Do not start a new session.
            process = subprocess.Popen(
                [sys.executable, "-B", str(Path(__file__).resolve()), str(home), str(verbosity)],
                env=environment,
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
            pending[process] = (home, coverage)
        while pending and not interrupted:
            for process, (home, coverage) in tuple(pending.items()):
                returncode = process.poll()
                if returncode is None:
                    continue
                path = home / "result.json"
                if returncode not in (0, 1) or not path.is_file():
                    raise RuntimeError(
                        f"non-live worker {home.name} exited without complete results ({returncode})"
                    )
                with path.open("rb") as file:
                    record = file.read(513)
                if len(record) > 512:
                    raise ValueError("non-live worker result exceeds its bound")
                result = json.loads(record)
                if (
                    not isinstance(result, dict)
                    or set(result) != {"count", "sha256", "passed", "ran", "skips"}
                    or type(result["count"]) is not int
                    or result["count"] != coverage["count"]
                    or result["sha256"] != coverage["sha256"]
                    or result["passed"] is not (returncode == 0)
                    or type(result["ran"]) is not int
                    or not 0 <= result["ran"] <= result["count"]
                    or type(result["skips"]) is not int
                    or result["skips"] < 0
                ):
                    raise ValueError("non-live worker returned different coverage or outcome")
                results.append(result)
                del pending[process]
            if pending and not interrupted:
                time.sleep(0.05)
    finally:
        try:
            for process in pending:
                if process.poll() is None:
                    process.kill()
            for process in pending:
                process.wait()
        finally:
            for sig, old in old_signals.items():
                signal.signal(sig, old)
    if interrupted:
        raise InterruptedError(f"non-live test selection interrupted by signal {interrupted}")
    return results


def run_selection(suites, selected_ids, verbosity, workers, *, eligible):
    from tools.repository import test_tiers as tiers

    by_module = selected_modules(suites, selected_ids)
    shards, exclusive = partition(by_module, eligible=eligible, workers=workers)
    assignments = [module for modules in [*shards, exclusive] for module in modules]
    if Counter(assignments) != Counter(by_module.keys()):
        raise ValueError("worker partition changed non-live test ownership")
    print(
        f"Non-live execution: {len(shards)} independent workers; {len(exclusive)} serial modules.",
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="n") as tmp:
        results = run_shards(shards, by_module, verbosity, Path(tmp).resolve())
    if exclusive:
        results.append(
            run_checked(
                {key: suites[key] for key in exclusive},
                {key: by_module[key] for key in exclusive},
                verbosity,
            )
        )
    if sum(row["count"] for row in results) != len(selected_ids):
        raise ValueError("incomplete aggregated non-live execution")
    print(
        f"Verified non-live results: {len(selected_ids)} test IDs, sha256:{tiers.test_id_digest(selected_ids)}, "
        f"{sum(row['ran'] for row in results)} run, {sum(row['skips'] for row in results)} skip reports.",
        flush=True,
    )
    return all(row["passed"] for row in results)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("verbosity", type=int, choices=(1, 2))
    args = parser.parse_args()
    if not has_closed_environment():
        parser.error("non-live workers require the closed test environment")
    raise SystemExit(0 if run_worker(args.root, args.verbosity) else 1)
