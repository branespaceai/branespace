from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

ADR_DIRECTORY = PROJECT_ROOT / "docs" / "adr"
ADR_LEGACY_MAP = ADR_DIRECTORY / "LEGACY-MAP.md"
ADR_COMPANION_DIRECTORY = ADR_DIRECTORY / "companions"
ADR_FILENAME_PATTERN = re.compile(r"ADR-(?P<number>\d{3})-.+\.md\Z")
ADR_TITLE_PATTERN = re.compile(r"^# ADR-(?P<number>\d{3}): .+$", re.MULTILINE)
ADR_REFERENCE_PATTERN = re.compile(r"\bADR-(?P<number>\d{3})\b")
ADR_AMENDMENT_DECLARATION_PATTERN = re.compile(
    r"^Amends: (?P<targets>ADR-\d{3}(?:, ADR-\d{3})*)$",
    re.MULTILINE,
)
ADR_COMPANION_DECLARATION_PATTERN = re.compile(
    r"^Normative companion: "
    r"(?P<path>docs/adr/companions/[a-z0-9][a-z0-9._-]*\.md)$",
    re.MULTILINE,
)
COMPANION_STATUS_PATTERN = re.compile(
    r"^Status: (?P<status>Accepted) "
    r"normative companion to ADR-(?P<number>\d{3})$",
    re.MULTILINE,
)
COMPANION_CLAIM_PATTERN = re.compile(
    r"normative companion to ADR-(?P<number>\d{3})",
    re.IGNORECASE,
)
ADR_ALLOWED_STATUSES = frozenset(("Proposed", "Accepted", "Superseded", "Rejected"))
CURRENT_ADR_NUMBERS = frozenset(
    (
        "001",
        "002",
        "003",
        "004",
        "005",
        "006",
        "007",
        "008",
        "010",
        "012",
        "013",
        "016",
        "023",
        "028",
        "034",
        "040",
        "042",
        "064",
        "065",
        "071",
        "074",
        "079",
        "081",
        "088",
        "095",
        "097",
        "103",
        "105",
        "115",
        "116",
        "117",
        "118",
        "120",
        "121",
        "122",
        "123",
        "124",
        "125",
        "126",
        "127",
        "128",
        "129",
        "130",
        "131",
        "132",
        "133",
        "134",
        "135",
        "136",
        "137",
        "138",
        "139",
        "140",
        "141",
        "142",
        "143",
        "144",
        "145",
        "146",
        "147",
        "148",
        "149",
        "150",
        "151",
        "152",
        "153",
        "154",
        "155",
        "156",
        "157",
        "158",
        "159",
        "160",
        "161",
        "162",
        "163",
        "164",
        "165",
        "166",
        "167",
        "168",
        "169",
        "170",
        "171",
        "172",
        "173",
        "174",
        "175",
        "176",
    )
)
ADR_BASELINE_TAG = "adr-baseline-2026-07-12"
ADR_BASELINE_COMMIT = "86a44c6432199c0c9d1a909e9f02d132ace6ff60"
LEGACY_ROW_PATTERN = re.compile(
    r"^\| ADR-(?P<number>\d{3}) \| (?P<title>[^|]+) \| "
    r"(?P<disposition>Absorbed|Evidence|Rejected) \| "
    r"(?P<anchors>ADR-\d{3}(?: and ADR-\d{3})?|None) \|$",
    re.MULTILINE,
)


def adr_records() -> tuple[tuple[str, Path, str], ...]:
    records: list[tuple[str, Path, str]] = []
    for path in sorted(ADR_DIRECTORY.rglob("ADR-*.md"), key=lambda path: path.name):
        filename_match = ADR_FILENAME_PATTERN.fullmatch(path.name)
        if filename_match is None:
            raise AssertionError(f"ADR filename is invalid: {path}")
        records.append(
            (
                filename_match.group("number"),
                path,
                path.read_text(encoding="utf-8"),
            )
        )
    return tuple(records)


def legacy_records() -> tuple[tuple[str, str, str, str], ...]:
    contents = ADR_LEGACY_MAP.read_text(encoding="utf-8")
    return tuple(
        (
            match.group("number"),
            match.group("title").strip(),
            match.group("disposition"),
            match.group("anchors"),
        )
        for match in LEGACY_ROW_PATTERN.finditer(contents)
    )


def git_output(*arguments: str) -> str:
    completed = subprocess.run(
        ("git", *arguments),
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def adr_status(contents: str) -> str:
    status_section = markdown_section(contents, "Status")
    for line in status_section.splitlines():
        if line.strip():
            return line.strip()
    raise AssertionError("ADR Status section is empty.")


def adr_declared_amendment_targets(contents: str) -> set[str]:
    status_section = markdown_section(contents, "Status")
    return {
        reference.group("number")
        for clause in ADR_AMENDMENT_DECLARATION_PATTERN.finditer(status_section)
        for reference in ADR_REFERENCE_PATTERN.finditer(clause.group("targets"))
    }


def markdown_section(contents: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if contents.count(marker) != 1:
        raise AssertionError(f"Markdown section must occur exactly once: {heading}")
    section = contents.split(marker, 1)[1]
    return section.split("\n## ", 1)[0]
