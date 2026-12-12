"""Avoid native and Shell rehearsals for proven documentation-only CI changes."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DOCUMENTS = frozenset({"README.md", "AGENTS.md", ".github/SECURITY.md"})
_SHADOW_JOBS = (
    "core-fast",
    "core-golden-smoke",
    "shell-web",
    "windows-native",
    "macos-packages",
    "linux-packages",
    "application-updates",
)


@dataclass(frozen=True)
class Scope:
    runtime_checks: bool
    reason: str


@dataclass(frozen=True)
class ChangeInspection:
    scope: Scope
    base: str | None
    head: str | None
    changed_paths: tuple[str, ...] | None


def _commit(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA.fullmatch(value)) and value != "0" * 40


def _documentation(path: str) -> bool:
    return path in _DOCUMENTS or (path.startswith("docs/") and path.endswith(".md"))


def _git(repository: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", *arguments],
        cwd=repository,
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout


def _inspect_change(
    repository: Path, event_name: str, event: object, head: str
) -> ChangeInspection:
    checked_head = head if _commit(head) else None
    if event_name not in {"push", "pull_request"}:
        return ChangeInspection(
            Scope(True, "Explicit or unknown event: runtime checks remain selected."),
            None,
            checked_head,
            None,
        )
    if not isinstance(event, dict) or checked_head is None:
        return ChangeInspection(
            Scope(True, "No exact event and checkout comparison is available."),
            None,
            checked_head,
            None,
        )
    if event_name == "push":
        if event.get("after") != checked_head or event.get("deleted") is True:
            return ChangeInspection(
                Scope(True, "Push does not identify the checked-out revision."),
                None,
                checked_head,
                None,
            )
        raw_base = event.get("before")
    else:
        pull_request = event.get("pull_request")
        base_record = pull_request.get("base") if isinstance(pull_request, dict) else None
        raw_base = base_record.get("sha") if isinstance(base_record, dict) else None
    if not _commit(raw_base):
        return ChangeInspection(
            Scope(True, "No exact prior revision: runtime checks remain selected."),
            None,
            checked_head,
            None,
        )
    base = str(raw_base)
    try:
        if _git(repository, "rev-parse", "HEAD").strip().decode("ascii") != checked_head:
            return ChangeInspection(
                Scope(True, "Checkout differs from the event revision."),
                base,
                checked_head,
                None,
            )
        changed = _git(
            repository,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--name-only",
            "-z",
            base,
            checked_head,
            "--",
        )
        # NUL separation preserves filenames containing whitespace/newlines. Disabling
        # rename detection keeps a removed source file visible beside its new name.
        names = changed.decode("utf-8").split("\0")
    except OSError, subprocess.SubprocessError, UnicodeError:
        return ChangeInspection(
            Scope(True, "Git comparison unavailable: runtime checks remain selected."),
            base,
            checked_head,
            None,
        )
    if not changed or names[-1] != "":
        return ChangeInspection(
            Scope(True, "The change is not exclusively documentation."),
            base,
            checked_head,
            None,
        )
    paths = tuple(names[:-1])
    if any(not _documentation(p) for p in paths):
        return ChangeInspection(
            Scope(True, "The change is not exclusively documentation."),
            base,
            checked_head,
            paths,
        )
    return ChangeInspection(
        Scope(False, "Only documentation changed; source-policy checks still run."),
        base,
        checked_head,
        paths,
    )


def determine_scope(repository: Path, event_name: str, event: object, head: str) -> Scope:
    """Unknown inputs require runtime checks; this never grants release readiness."""
    return _inspect_change(repository, event_name, event, head).scope


def _jobs_for_path(path: str) -> frozenset[str]:
    always = frozenset({"core-fast", "core-golden-smoke"})
    all_runtime = frozenset(_SHADOW_JOBS)
    if _documentation(path):
        return always
    if (
        path in {"LICENSE", "LICENSING.md", "pyproject.toml", ".python-version"}
        or path.startswith(("docs/legal/", "docs/release/", ".github/workflows/"))
        or path == "tools/repository/ci_scope.py"
    ):
        return all_runtime
    selected = set(always)
    known = False
    if (
        path.startswith("shell/web/")
        or path == "branespace/release_identity/__init__.py"
        or path.startswith(("tests/fixtures/workspace_apps/", "tests/fixtures/governance/"))
    ):
        selected.add("shell-web")
        known = True
    if path.startswith("shell/web/"):
        selected.update({"windows-native", "macos-packages", "linux-packages"})
    if path.startswith(("branespace/", "plugins/", "tests/support/")):
        selected.update(
            {"windows-native", "macos-packages", "linux-packages", "application-updates"}
        )
        known = True
    if path.startswith("tests/system/package_managers/") or path.startswith(
        (
            "tools/development/linux",
            "tools/development/rehearse_dnf4.py",
            "tools/web_shell/package_apt/",
        )
    ):
        selected.add("linux-packages")
        known = True
    if path.startswith("tests/system/package_lifecycle/") or path.startswith(
        "tools/web_shell/homebrew/"
    ):
        selected.update({"macos-packages", "application-updates"})
        known = True
    if path.startswith(
        (
            "tools/web_shell/linux/",
            "tools/web_shell/package_linux/",
            "tools/web_shell/package_retirement/",
        )
    ):
        selected.update({"linux-packages", "macos-packages", "application-updates"})
        known = True
    if path.startswith("tools/web_shell/windows/") or path.startswith(
        (
            "tests/unit/release/web_shell_delivery/windows",
            "tests/unit/substrate/storage/",
            "tests/integration/substrate/restore/",
        )
    ):
        selected.update({"windows-native", "application-updates"})
        known = True
    if path.startswith(
        (
            "tools/web_shell/delivery/",
            "tools/web_shell/distribution/",
            "tools/web_shell/legal/",
            "tools/web_shell/native/",
            "tools/web_shell/artifact/",
            "tools/compatibility/",
            "tools/release_",
        )
    ):
        selected.update(
            {"windows-native", "macos-packages", "linux-packages", "application-updates"}
        )
        known = True
    if path.startswith(
        (
            "tests/unit/app/desktop/",
            "tests/unit/app/inspection/",
            "tests/unit/connections/",
            "tests/unit/release/web_shell_delivery/posix/",
            "tests/unit/release/web_shell_delivery/linux/",
            "tests/unit/release/web_shell_distribution/",
            "tests/unit/release/linux_runtime/",
        )
    ):
        selected.update({"windows-native", "macos-packages", "application-updates"})
        known = True
    if not known and path.startswith(
        (
            "tests/unit/",
            "tests/contract/",
            "tests/architecture/",
            "tests/integration/",
            "tests/system/",
            "tests/fixtures/",
            "tools/repository/",
            "tools/development/",
        )
    ):
        known = True
    return frozenset(selected) if known else all_runtime


def predict_shadow_jobs(changed_paths: tuple[str, ...] | None) -> dict[str, bool]:
    """Predict informational Step 2E-B candidate job selections across a full diff range."""
    if changed_paths is None or not changed_paths:
        return {job: True for job in _SHADOW_JOBS}
    union: set[str] = {"core-fast", "core-golden-smoke"}
    for path in changed_paths:
        union.update(_jobs_for_path(path))
    return {job: (job in union) for job in _SHADOW_JOBS}


def render_shadow_scope_summary(
    event_name: str,
    inspection: ChangeInspection,
    *,
    run_attempt: str = "1",
) -> str:
    """Render non-suppressing Step 2E-A telemetry and shadow job predictions."""
    changed_paths = inspection.changed_paths
    scope = inspection.scope
    buckets = (
        (
            "core_python",
            lambda p: p.startswith("branespace/") or p in {"pyproject.toml", ".python-version"},
        ),
        (
            "shell_web_and_fixtures",
            lambda p: (
                p.startswith("shell/web/")
                or p == "branespace/release_identity/__init__.py"
                or p.startswith(("tests/fixtures/workspace_apps/", "tests/fixtures/governance/"))
            ),
        ),
        (
            "legal_and_locks",
            lambda p: (
                p in {"LICENSE", "LICENSING.md"}
                or p.startswith(("docs/legal/", "docs/release/locks/"))
            ),
        ),
        ("tools", lambda p: p.startswith("tools/")),
        ("plugins", lambda p: p.startswith("plugins/")),
        ("tests", lambda p: p.startswith("tests/")),
        ("workflows", lambda p: p.startswith(".github/workflows/")),
        ("documentation", _documentation),
    )
    count_label = (
        "unavailable (fallback full)" if changed_paths is None else str(len(changed_paths))
    )
    predicted = predict_shadow_jobs(changed_paths)
    lines = [
        "### Change-Scope Telemetry (Shadow Mode — Step 2E-A)",
        "",
        "> Informational shadow telemetry only (Step 2E-A): zero runtime jobs are suppressed by path category.",
        "",
        f"- **Event:** `{event_name or 'unknown'}` · **Attempt:** `{run_attempt or '1'}`",
        f"- **Range:** `{inspection.base or 'unavailable'}` -> `{inspection.head or 'unavailable'}`",
        f"- **Authoritative `runtime_checks`:** `{str(scope.runtime_checks).lower()}` ({scope.reason})",
        f"- **Compared changed paths:** `{count_label}`",
        "",
        "| Shadow Candidate Job Family | Proposed Selection |",
        "| :--- | :--- |",
    ]
    for job in _SHADOW_JOBS:
        lines.append(f"| `{job}` | `{'true' if predicted[job] else 'false'}` |")
    lines.extend(["", "| Path Category | Changed Paths |", "| :--- | ---: |"])
    if changed_paths is None:
        for label, _predicate in buckets:
            lines.append(f"| `{label}` | n/a |")
    else:
        matched: set[str] = set()
        for label, predicate in buckets:
            hits = [p for p in changed_paths if predicate(p)]
            matched.update(hits)
            lines.append(f"| `{label}` | {len(hits)} |")
        lines.append(f"| `other` | {sum(1 for p in changed_paths if p not in matched)} |")
    lines.append("")
    return "\n".join(lines)


def _read_event() -> object:
    try:
        return json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    except KeyError, OSError, ValueError:
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--shadow-summary",
        action="store_true",
        help="emit non-blocking shadow job telemetry without writing GITHUB_OUTPUT",
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    head = os.environ.get("GITHUB_SHA", "")
    if args.shadow_summary:
        try:
            inspection = _inspect_change(Path.cwd(), event_name, _read_event(), head)
            rendered = render_shadow_scope_summary(
                event_name,
                inspection,
                run_attempt=os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
            )
            if summary_target := os.environ.get("GITHUB_STEP_SUMMARY", "").strip():
                with Path(summary_target).open("a", encoding="utf-8") as summary:
                    summary.write(rendered)
            else:
                print(rendered, end="")
        except Exception as exc:
            print(f"shadow scope telemetry skipped: {type(exc).__name__}", file=sys.stderr)
        return 0

    scope = determine_scope(Path.cwd(), event_name, _read_event(), head)
    result = f"runtime_checks={str(scope.runtime_checks).lower()}\n"
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(result)
    print(scope.reason)
    print(result, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
