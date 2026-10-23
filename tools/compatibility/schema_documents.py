"""Load the closed local release-schema graph; never resolve network references."""

from __future__ import annotations

from pathlib import Path

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    parse_json_object,
    read_regular_file,
)

_REFERENCED_DOCUMENTS = frozenset(
    {
        "source-pins-v1.schema.json",
        "acceptance-four-role-evidence-v1.schema.json",
        "acceptance-audit-v1.schema.json",
    }
)


def load_release_schema(path: Path) -> dict[str, object]:
    """Normalize sibling document references into local definitions for the validator.

    The on-disk documents remain standard JSON Schema. Their closed sibling names
    are source inputs, not references obtained from a lock or an archive.
    """

    documents = {}
    pending = [path.name]
    definitions = {}

    def name_for(document, fragment):
        if fragment and not fragment.startswith("/$defs/"):
            raise CompatibilityLockError("release schema fragment is unsupported")
        name = fragment.removeprefix("/$defs/") if fragment else "root"
        if not name or "/" in name or "~" in name:
            raise CompatibilityLockError("release schema definition is invalid")
        return name if document == path.name and fragment else f"{document}::{name}"

    def rewrite(value, document):
        if isinstance(value, list):
            return [rewrite(child, document) for child in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, child in value.items():
            if key != "$ref":
                result[key] = rewrite(child, document)
                continue
            if type(child) is not str:
                raise CompatibilityLockError("release schema reference is invalid")
            target, separator, fragment = child.partition("#")
            target = target or document
            if target != path.name and target not in _REFERENCED_DOCUMENTS:
                raise CompatibilityLockError("release schema document is not admitted")
            if separator and not fragment:
                raise CompatibilityLockError("release schema reference is invalid")
            if target not in documents and target not in pending:
                pending.append(target)
            result[key] = "#/$defs/" + name_for(target, fragment)
        return result

    while pending:
        name = pending.pop(0)
        raw = parse_json_object(
            read_regular_file(path.parent / name, label="release schema"),
            label="release schema",
        )
        documents[name] = raw
        local_definitions = raw.get("$defs", {})
        if type(local_definitions) is not dict:
            raise CompatibilityLockError("release schema definitions are invalid")
        body = {key: value for key, value in raw.items() if key != "$defs"}
        definitions[name_for(name, "")] = rewrite(body, name)
        for key, value in local_definitions.items():
            if type(value) is not dict:
                raise CompatibilityLockError("release schema definition is invalid")
            definitions[name_for(name, "/$defs/" + key)] = rewrite(value, name)
    result = definitions.pop(name_for(path.name, ""))
    result["$defs"] = definitions
    return result
