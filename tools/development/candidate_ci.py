"""Run one CI test lane with the source-owned worker and show its checked totals."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TextIO

from tools.release_gate_runner.nonlive_tests import worker_environment
from tools.repository.repository_paths import REPOSITORY_ROOT

LANES = {
    "fast": ("run", "fast"),
    "first-stable-focused": ("first-stable-focused",),
    **{f"fast {i}/4": ("run", "fast", "--shard", f"{i}/4") for i in range(1, 5)},
}
_COVERAGE = re.compile(
    r"Verified non-live results: (\d+) test IDs, (sha256:[0-9a-f]{64}), "
    r"(\d+) run, (\d+) skip reports\."
)


def report_lane(lane: str, command: list[str], summary: TextIO) -> int:
    start = time.monotonic()
    coverage = None
    with tempfile.TemporaryDirectory(prefix="brane-ci-", dir="/tmp") as temporary:
        env = worker_environment(Path(temporary).resolve() / "home")
        with subprocess.Popen(
            command,
            env=env,
            cwd=REPOSITORY_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        ) as child:
            assert child.stdout is not None
            for line in child.stdout:
                print(line, end="", flush=True)
                match = _COVERAGE.fullmatch(line.rstrip("\n"))
                if match:
                    coverage = match.groups()
            status = child.wait()
    if coverage is None:
        print(
            f"- **{lane} failed** before reporting complete coverage (exit {status}).", file=summary
        )
        return status or 1
    selected, digest, ran, skips = coverage
    result = "passed" if status == 0 else "failed"
    print(
        f"- **{lane} {result}** · {selected} selected IDs · {ran} tests run · {skips} skip reports"
        f" · {time.monotonic() - start:.0f}s · `{digest}`.",
        file=summary,
    )
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", choices=LANES)
    lane = parser.parse_args().lane
    command = [
        sys.executable,
        "-B",
        str(REPOSITORY_ROOT / "tools/repository/test_tiers.py"),
        *LANES[lane],
        "-v",
        "--parallel",
    ]
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as summary:
            return report_lane(lane, command, summary)
    return report_lane(lane, command, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
