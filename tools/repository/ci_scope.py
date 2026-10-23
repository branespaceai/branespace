"""Avoid native and Shell rehearsals for proven documentation-only CI changes."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DOCUMENTS = frozenset({"README.md", "AGENTS.md", "LICENSING.md", ".github/SECURITY.md"})


@dataclass(frozen=True)
class Scope:
    runtime_checks: bool
    reason: str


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


def determine_scope(repository: Path, event_name: str, event: object, head: str) -> Scope:
    """Unknown inputs require runtime checks; this never grants release readiness."""
    if event_name not in {"push", "pull_request"}:
        return Scope(True, "Explicit or unknown event: runtime checks remain selected.")
    if not isinstance(event, dict) or not _commit(head):
        return Scope(True, "No exact event and checkout comparison is available.")
    if event_name == "push":
        if event.get("after") != head or event.get("deleted") is True:
            return Scope(True, "Push does not identify the checked-out revision.")
        base = event.get("before")
    else:
        pull_request = event.get("pull_request")
        base_record = pull_request.get("base") if isinstance(pull_request, dict) else None
        base = base_record.get("sha") if isinstance(base_record, dict) else None
    if not _commit(base):
        return Scope(True, "No exact prior revision: runtime checks remain selected.")
    try:
        if _git(repository, "rev-parse", "HEAD").strip().decode("ascii") != head:
            return Scope(True, "Checkout differs from the event revision.")
        changed = _git(
            repository,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--name-only",
            "-z",
            base,
            head,
            "--",
        )
        # NUL separation preserves filenames containing whitespace/newlines. Disabling
        # rename detection keeps a removed source file visible beside its new name.
        names = changed.decode("utf-8").split("\0")
    except OSError, subprocess.SubprocessError, UnicodeError:
        return Scope(True, "Git comparison unavailable: runtime checks remain selected.")
    if not changed or names[-1] != "" or any(not _documentation(p) for p in names[:-1]):
        return Scope(True, "The change is not exclusively documentation.")
    return Scope(False, "Only documentation changed; source-policy checks still run.")


def main() -> None:
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    except KeyError, OSError, ValueError:
        event = None
    scope = determine_scope(
        Path.cwd(),
        os.environ.get("GITHUB_EVENT_NAME", ""),
        event,
        os.environ.get("GITHUB_SHA", ""),
    )
    result = f"runtime_checks={str(scope.runtime_checks).lower()}\n"
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(result)
    print(scope.reason)
    print(result, end="")


if __name__ == "__main__":
    main()
