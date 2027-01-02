from __future__ import annotations

import re
from collections.abc import Sequence

from branespace.app.services.extensions.management.skills.catalog import InstalledSkill

_TOKEN = r"(?:[a-z][a-z0-9_.]*:)?[a-z0-9]+(?:-[a-z0-9]+)*"


def explicit_skill_references(text: str) -> tuple[str, ...]:
    # A marker in an example is not a request. Mask code and Markdown quotations.
    lines = []
    fence = ""
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^[ \t]*(`{3,}|~{3,})(.*)$", line)
        if fence:
            if (
                marker
                and marker[1][0] == fence[0]
                and len(marker[1]) >= len(fence)
                and not marker[2].strip()
            ):
                fence = ""
            lines.append("\n")
        elif marker:
            fence = marker[1]
            lines.append("\n")
        else:
            lines.append(line)
    text = "".join(lines)
    text = re.sub(r"(?m)^\s*>.*$", "", text)
    text = re.sub(r"(`+).*?\1", "", text, flags=re.S)
    result = [
        match.group(1)
        for match in re.finditer(r"(?<![\w\\$/])\$(" + _TOKEN + r")(?![\w:/-])", text)
    ]
    slash = re.match(r"^\s*/(" + _TOKEN + r")(?=\s|$)", text)
    # Reserve compact dollar amounts for prose. Qualified and slash references
    # still select skills whose names look like an amount.
    result = [item for item in result if not re.fullmatch(r"[0-9]+(?:[kmbt]|[mbt]n)?", item)]
    if slash:
        result.insert(0, slash.group(1))
    return tuple(dict.fromkeys(result))


def resolve_explicit_skills(text: str, skills: Sequence[InstalledSkill]) -> tuple[str, ...]:
    result = []
    for reference in explicit_skill_references(text):
        matches = [skill.id for skill in skills if reference in (skill.id, skill.declaration.name)]
        if not matches:
            raise ValueError(
                f"Skill '{reference}' is unavailable. Enable its plugin or remove the reference."
            )
        if len(matches) != 1:
            raise ValueError(
                f"Skill '{reference}' is ambiguous. Use its plugin.id:skill-name reference."
            )
        if matches[0] not in result:
            result.append(matches[0])
    if len(result) > 16:
        raise ValueError("Select at most 16 skills in a single turn.")
    return tuple(result)
