"""Run the unchanged final clean-source assertion after all other corrected-rule evidence exists."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from tools.compatibility.corrected_010 import CORE, LOCK, PLUGINS, canonical, read, require, sha
from tools.release_foundation.repository import verify_exact_pinned_worktree

OWNER_FLAGS = {
    "ollama_provider": "ollama-provider",
    "openai_provider": "openai-provider",
    "public_text_link_filter": "public-text-link-filter",
    "spatial_local_lexical": "spatial-local-lexical",
    "agentic_engine": "agentic-engine",
    "memory": "memory",
    "macos_computer_resource": "macos-computer",
}


def run_clean(original: bytes, lock_file: Path, core: Path, plugins: Path) -> dict:
    lock = json.loads(read(lock_file, LOCK))
    core = core.resolve(strict=True)
    plugins = plugins.resolve(strict=True)
    verify_exact_pinned_worktree(core, CORE, "frozen Core")
    verify_exact_pinned_worktree(plugins, PLUGINS, "frozen Plugins")
    command = [
        sys.executable,
        "-I",
        "-S",
        "-B",
        "tools/core_release/release.py",
        "verify-clean-pins",
        "--runtime-pin",
        CORE,
        "--compatibility-lock",
        str(lock_file.resolve(strict=True)),
    ]
    for role, flag in OWNER_FLAGS.items():
        pin = lock["source_pins"][role]
        require(pin["commit"] == PLUGINS, "wrong final source pin")
        command.extend(["--" + flag + "-repository", str(plugins / pin["source_subpath"])])
    started = datetime.now(UTC)
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run(
            command,
            cwd=core,
            capture_output=True,
            timeout=900,
            check=False,
            env={"HOME": home, "PATH": os.defpath, "LC_ALL": "C", "TMPDIR": home},
        )
    require(result.returncode == 0, "unchanged R verify-clean-pins failed")
    return {
        "command": "verify-clean-pins",
        "core": CORE,
        "plugins": PLUGINS,
        "prerequisite_report_sha256": sha(original),
        "exit_code": 0,
        "started_at_utc": started.isoformat(),
        "completed_at_utc": datetime.now(UTC).isoformat(),
        "stdout_sha256": sha(result.stdout),
        "stderr_sha256": sha(result.stderr),
    }


def validate_clean(report: dict, unverified: list[str]) -> None:
    final = report["final_clean"]
    require(
        unverified == ["pre_closeout_clean_source_worktrees"],
        "final observation requires the other 47",
    )
    require(
        set(final)
        == {
            "command",
            "core",
            "plugins",
            "prerequisite_report_sha256",
            "exit_code",
            "started_at_utc",
            "completed_at_utc",
            "stdout_sha256",
            "stderr_sha256",
        },
        "incorrect final observation shape",
    )
    previous = {**report, "final_clean": None}
    require(
        final["command"] == "verify-clean-pins"
        and final["core"] == CORE
        and final["plugins"] == PLUGINS
        and type(final["exit_code"]) is int
        and final["exit_code"] == 0
        and final["prerequisite_report_sha256"] == sha(canonical(previous)),
        "final observation does not bind the preceding 47 dispositions",
    )
    start, end = [datetime.fromisoformat(final[k]) for k in ("started_at_utc", "completed_at_utc")]
    require(
        start.tzinfo == end.tzinfo == UTC and start <= end, "invalid final observation interval"
    )
    for name in ("stdout_sha256", "stderr_sha256"):
        require(
            len(final[name]) == 64 and all(n in "0123456789abcdef" for n in final[name]),
            "invalid final stream digest",
        )
