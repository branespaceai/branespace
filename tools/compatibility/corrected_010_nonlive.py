"""Read the independent blocking dispatch and preserve each selected case outcome."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from tools.compatibility.corrected_010 import (
    CORE,
    INSTALLED_FILES,
    LOCK,
    PLUGINS,
    SDIST,
    SHELL,
    WEB,
    WHEEL,
    G,
    canonical,
    json_value,
    read,
    require,
    sha,
)

EXTRA = {
    "tests.unit.relevance.test_oracle_native_space.OracleNativeSpaceTests.test_only_the_exact_configured_space_and_usable_index_are_ready",
    "tests.unit.relevance.test_oracle_native_space.OracleNativeSpaceTests.test_shared_payload_requires_generation_membership_and_current_eligible_source",
}
ROSTERS = {
    "original_fast": "f7cc17bbc516e603ad39eb4b66a6fc3c92766bf8941b666351beb7ed43cf7650",
    "fast": "0e5e844e2274d9dc914714919a7ea91ffcdaabe78ff865d5361534c48892b72a",
    "focused": "3e2d2dd36cc409565ae473665a668df430b8d2a45adeb8ced2b1d84acf2204bc",
}
PRIOR_SKIPS = {
    "fast": "4ee2589b8f5debe5d97cb2829444bd0548de8eb13dba6035f09a41ee5dff47e8",
    "focused": "4a57d748fd4364ff39ed11c7f1ff717df71ee08c2cefb1b3524440dd53877f7b",
}
COMMANDS = [
    ["validate"],
    ["run", "fast", "-v", "--parallel"],
    ["first-stable-focused", "-v", "--parallel"],
]
PHASES = ["inventory", "fast", "first-stable-focused"]
LIMITS = [900, 2700, 17100]
SKIP_LINE = re.compile(r"(?m)^test_\w+ \((tests\.[\w.]+)\) \.\.\. skipped (.+)$")


def roster(ids: set[str]) -> str:
    return sha("".join(name + "\n" for name in sorted(ids)).encode())


def check_lane(lane: str, outcomes: dict, prior_skips: dict) -> dict:
    require(sha(canonical(prior_skips)) == PRIOR_SKIPS[lane], f"{lane} skip control changed")
    names = set(outcomes)
    require(roster(names) == ROSTERS[lane], f"{lane} did not run the exact selected cases")
    if lane == "fast":
        require(
            names >= EXTRA and roster(names - EXTRA) == ROSTERS["original_fast"],
            "frozen fast roster changed",
        )
    skipped = 0
    for case, result in outcomes.items():
        if result == "passed":
            continue
        require(
            case in prior_skips and result == {"skipped": prior_skips[case]},
            f"unexpected result or new skip: {case}",
        )
        skipped += 1
    return {"run": len(names), "passed": len(names) - skipped, "skipped": skipped}


def validate_nonlive(data: dict) -> dict:
    require(data["verifier"] == G and data["core"] == CORE, "wrong combined subject")
    require(
        data["wheel_sha256"] == WHEEL and data["lock_sha256"] == LOCK,
        "wrong installed wheel or lock",
    )
    require(
        data["commands"] == COMMANDS
        and set(data["phase_seconds"]) == set(PHASES)
        and all(
            type(data["phase_seconds"][name]) in (int, float)
            and 0 < data["phase_seconds"][name] <= limit
            for name, limit in zip(PHASES, LIMITS, strict=True)
        ),
        "incomplete stock phase execution",
    )
    require(type(data["exit_code"]) is int and data["exit_code"] == 0, "blocking dispatcher failed")
    require(
        data["installed_before"] == data["installed_after"]
        and data["source_before"] == data["source_after"],
        "installed or checkout postcondition failed",
    )
    require(
        set(data["installed_before"])
        == {"files", "directories", "contentAndIdentitySha256", "ctimeAndFlagsSha256"}
        and data["installed_before"]["files"] == 7689
        and data["installed_before"]["directories"] == 1223
        and data["package_files_before"] == data["package_files_after"] == INSTALLED_FILES,
        "incomplete installed comparison",
    )
    require(set(data["source_before"]) == {"plugins", "verifier"}, "missing source comparison")
    for value in [
        data["installed_before"]["contentAndIdentitySha256"],
        data["installed_before"]["ctimeAndFlagsSha256"],
        *data["source_before"].values(),
        *data["originals"].values(),
    ]:
        require(
            isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None,
            "invalid observation digest",
        )
    require(
        set(data["originals"]) == set(COMPANIONS) | {"summary"},
        "missing blocking original evidence",
    )
    require(
        set(data["cases"]) == set(data["approved_skip_reasons"]) == {"fast", "focused"},
        "missing blocking lane",
    )
    return {
        name: check_lane(name, cases, data["approved_skip_reasons"][name])
        for name, cases in data["cases"].items()
    }


COMPANIONS = {
    "log": "stock.log",
    "outcome": "outcome.json",
    "before": "installed-before.json",
    "after": "installed-after.json",
    "phases": "phase-times.jsonl",
    "source_during": "independent-source-in-progress.json",
    "site_final": "independent-site-at-final-phase.json",
    "source_final": "independent-source-after.json",
    "aggregate": "aggregate.json",
    "fast": "fast-case-outcomes.json",
    "focused": "focused-case-outcomes.json",
}


def capture_nonlive(summary_path: Path, summary_digest: str, prior: Path) -> dict:
    """Verify the complete independently selected producer output, then drop private host paths."""
    summary = json_value(read(summary_path, summary_digest))
    require(
        [
            summary[k]
            for k in (
                "verifier",
                "frozen_product",
                "plugins",
                "wheel_sha256",
                "sdist_sha256",
                "lock_sha256",
                "frozen_web_pin",
            )
        ]
        == [G, CORE, PLUGINS, WHEEL, SDIST, LOCK, WEB]
        and summary["frozen_shell_archive_sha256"].removeprefix("sha256:") == SHELL,
        "combined execution used a different release",
    )
    d = summary_path.parent
    digests = {key: sha((d / name).read_bytes()) for key, name in COMPANIONS.items()}
    for key, field in (
        ("log", "stock_log_sha256"),
        ("outcome", "stock_outcome_sha256"),
        ("before", "stock_installed_before_sha256"),
        ("after", "stock_installed_after_sha256"),
        ("phases", "stock_phases_sha256"),
    ):
        require(
            digests[key] == summary[field],
            "blocking companion differs from selected terminal summary",
        )
    for key in ("source_during", "site_final", "source_final"):
        require(
            digests[key] == summary["source_and_installed_evidence"][COMPANIONS[key]],
            "independent observer differs",
        )
    for lane in ("fast", "focused"):
        require(digests[lane] == summary["groups"][lane]["outcomes_sha256"], "case ledger differs")

    def load(key: str) -> dict:
        return json_value(read(d / COMPANIONS[key], digests[key]))

    outcome, before, after = load("outcome"), load("before"), load("after")
    require(
        summary["aggregate"] == load("aggregate")
        and summary["aggregate"]["passed"] is True
        and summary["stock_dispatcher_exit"] == outcome["stock_dispatcher_exit"] == 0
        and outcome["physical_site_identical_at_exit"] is True
        and outcome["source_and_sibling_exact_after"] is True
        and outcome["normal_stock_temp_cleanup"] is True
        and outcome["fresh_installer_entries"] == 1,
        "combined command or stock integrity postcondition failed",
    )
    require(
        outcome["frozen_product"] == CORE and outcome["verifier"] == G, "wrong subprocess identity"
    )
    require(
        [row[2] for row in summary["phase_budgets_and_arguments"]] == LIMITS
        and summary["aggregate"]["timeout_seconds"] == 21600,
        "corrected stock watchdog bounds changed",
    )
    commands = [row[1] for row in summary["phase_budgets_and_arguments"]]
    require(
        [row[0] for row in summary["phase_budgets_and_arguments"]] == PHASES
        and commands == COMMANDS,
        "stock command roster changed",
    )
    require(
        outcome["selected_phases"] == summary["phase_budgets_and_arguments"],
        "subprocess command roster changed",
    )
    seen = []
    for line in read(d / COMPANIONS["phases"], digests["phases"]).splitlines():
        _, marker, *_ = json.loads(line)
        match = re.fullmatch(
            r"branespace-release-phase-v1 phase=(\S+) state=(start|passed)(?: timeout_seconds=\d+)?",
            marker,
        )
        if match:
            seen.append(match.groups())
    require(
        seen == [(p, state) for p in PHASES for state in ("start", "passed")],
        "registered phase order or result changed",
    )
    site = before["physical_site_before"]["sealed"]
    require(
        before["physical_site_before"] == after["physical_site_before"] and site["pyc"] == [],
        "installed baseline changed",
    )
    require(after["physical_site_identical_at_exit"] is True, "installation changed at exit")
    site_facts = {
        name: site[name]
        for name in ("files", "directories", "contentAndIdentitySha256", "ctimeAndFlagsSha256")
    }
    current = load("site_final")
    source_facts = []
    for key in ("source_during", "source_final"):
        obs = load(key)
        facts = {}
        for role, pin in (("verifier", G), ("plugins", PLUGINS)):
            item = obs[role + "_checkout"]
            require(
                item["git_commit"] == pin, "independent source observer saw a different checkout"
            )
            facts[role] = item["physical_sha256_over_names_modes_and_file_sha256"]
        source_facts.append(facts)
    cases = {lane: load(lane) for lane in ("fast", "focused")}
    skips = {}
    for lane in cases:
        previous = (prior / lane / "raw.log").read_text()
        skips[lane] = {
            case: ast.literal_eval(reason) for case, reason in SKIP_LINE.findall(previous)
        }
    data = {
        "verifier": G,
        "core": CORE,
        "wheel_sha256": WHEEL,
        "lock_sha256": LOCK,
        "commands": commands,
        "phase_seconds": summary["phase_seconds"],
        "exit_code": outcome["stock_dispatcher_exit"],
        "installed_before": site_facts,
        "installed_after": _observed_site(current, site_facts),
        "package_files_before": before["product_files_before"],
        "package_files_after": after["product_files_after"],
        "source_before": source_facts[0],
        "source_after": source_facts[1],
        "cases": cases,
        "approved_skip_reasons": skips,
        "originals": {"summary": summary_digest, **digests},
    }
    counts = validate_nonlive(data)
    for lane, result in counts.items():
        require(
            summary["groups"][lane]["outcomes"]
            == {"ok": result["passed"], "skip": result["skipped"]},
            "terminal summary disagrees with ledger",
        )
    return data


def _observed_site(observation: dict, expected: dict) -> dict:
    """Only an independently measured sealed site fingerprint can match the pre-run fingerprint."""
    require(
        observation["matches_pretest_immutable_site"] is True, "final-phase stock census failed"
    )
    measured = observation["fingerprint"]
    require(
        measured["pyc"] == [] and all(measured.get(k) == v for k, v in expected.items()),
        "independent final-phase site differs",
    )
    return {k: measured[k] for k in expected}
