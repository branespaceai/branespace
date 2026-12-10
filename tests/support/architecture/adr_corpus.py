from __future__ import annotations

import re
from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

ADR_DIRECTORY = PROJECT_ROOT / "docs" / "adr"
ADR_FILENAME_PATTERN = re.compile(r"ADR-(?P<number>\d{3})-[a-z0-9-]+\.md\Z")
ADR_TITLE_PATTERN = re.compile(r"^# ADR-(?P<number>\d{3}): .+$", re.MULTILINE)
ADR_REFERENCE_PATTERN = re.compile(r"\bADR-(?P<number>\d{3})\b")
ADR_ALLOWED_STATUSES = frozenset(("Proposed", "Accepted", "Superseded", "Rejected"))
GATE1_CONSOLIDATED_ADR_NUMBERS = frozenset(f"{number:03d}" for number in range(1, 21))
PROPOSED_DECISION_PATTERN = re.compile(
    r"^- (?:\[ADR-(?P<linked>\d{3})\]\([^)]+\)|`?ADR-(?P<plain>\d{3})\b`?)",
    re.MULTILINE,
)
# Former IDs assigned to each domain by the approved Gate 1 consolidation.
GATE1_FORMER_ADR_IDS_BY_OWNER = {
    "001": ("001", "002", "175"),
    "002": ("004", "016", "064", "097", "117", "139"),
    "003": ("167", "168", "169"),
    "004": ("010", "023", "028", "034", "079", "124", "141", "173"),
    "005": ("003", "074", "160"),
    "006": ("007", "008", "012", "013", "118", "129", "130", "165", "176"),
    "007": ("065", "132", "136", "144", "145"),
    "008": ("150", "151", "152", "154", "158"),
    "009": ("071", "081", "115", "128", "131"),
    "010": ("088", "095", "103", "105", "134", "137", "138", "143"),
    "011": ("120", "121", "149"),
    "012": ("140", "155", "156", "157", "161", "166"),
    "013": ("116", "123", "127", "135", "147"),
    "014": ("148", "159"),
    "015": ("122", "163"),
    "016": ("005", "040", "170", "174"),
    "017": ("006", "042", "126", "162"),
    "018": ("133", "142", "146", "164"),
    "019": ("153",),
    "020": ("125", "171", "172"),
}
EXPECTED_PRE_CONSOLIDATION_ADR_IDS = frozenset(
    former_id for former_ids in GATE1_FORMER_ADR_IDS_BY_OWNER.values() for former_id in former_ids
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


def adr_status(contents: str) -> str:
    status_section = markdown_section(contents, "Status")
    for line in status_section.splitlines():
        if line.strip():
            return line.strip()
    raise AssertionError("ADR Status section is empty.")


def markdown_section(contents: str, heading: str) -> str:
    marker = f"## {heading}\n"
    if contents.count(marker) != 1:
        raise AssertionError(f"Markdown section must occur exactly once: {heading}")
    section = contents.split(marker, 1)[1]
    return section.split("\n## ", 1)[0]


def proposed_decision_numbers(register_contents: str) -> tuple[str, ...]:
    proposals = markdown_section(register_contents, "Proposed Decisions")
    return tuple(
        match.group("linked") or match.group("plain")
        for match in PROPOSED_DECISION_PATTERN.finditer(proposals)
    )


def spine_former_id_rows(register_contents: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    spine = markdown_section(register_contents, "Current Decision Spine")
    rows: list[tuple[str, tuple[str, ...]]] = []
    for line in spine.splitlines():
        stripped = line.strip()
        if not stripped.startswith("| [ADR-"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 4:
            raise AssertionError(f"Expected 4-column Current Decision Spine row: {line}")
        anchor_match = ADR_REFERENCE_PATTERN.search(cells[0])
        if anchor_match is None:
            raise AssertionError(f"Missing ADR anchor in spine row: {line}")
        former_ids = tuple(re.findall(r"(?<!ADR-)\b(\d{3})\b", cells[3]))
        rows.append((anchor_match.group("number"), former_ids))
    return tuple(rows)
