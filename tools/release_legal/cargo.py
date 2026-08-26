"""pydantic-core CycloneDX and optional frozen Cargo legal-corpus binding."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from tools.release_legal.licenses import (
    legal_text,
    select_license,
    selected_license_ids,
)
from tools.release_legal.model import (
    CapturedFile,
    CargoComponent,
    CargoInventory,
    CargoLegalCorpus,
    CargoLegalRecord,
    LegalText,
    ReleaseLegalError,
)

_DIGEST = re.compile(r"[0-9a-f]{64}")
_UUID_URN = re.compile(
    r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
_COMPONENT_KEYS = frozenset(
    {
        "author",
        "bom-ref",
        "description",
        "externalReferences",
        "hashes",
        "licenses",
        "name",
        "purl",
        "scope",
        "type",
        "version",
    }
)


def inspect_pydantic_core_sbom(contents: bytes, *, expected_version: str) -> CargoInventory:
    """Bind every SBOM-declared required Cargo component to exact pydantic-core bytes."""

    value = strict_json(contents, label="pydantic-core embedded CycloneDX SBOM")
    if type(value) is not dict or set(value) != {
        "bomFormat",
        "components",
        "dependencies",
        "metadata",
        "serialNumber",
        "specVersion",
        "version",
    }:
        raise ReleaseLegalError("pydantic-core CycloneDX root is invalid")
    if (
        value["bomFormat"] != "CycloneDX"
        or value["specVersion"] != "1.5"
        or value["version"] != 1
        or type(value["serialNumber"]) is not str
        or _UUID_URN.fullmatch(value["serialNumber"]) is None
    ):
        raise ReleaseLegalError("pydantic-core CycloneDX coordinates are invalid")
    root_ref = _validate_metadata(value["metadata"], expected_version=expected_version)
    components = value["components"]
    if type(components) is not list or not components:
        raise ReleaseLegalError("pydantic-core CycloneDX component inventory is empty")
    required: list[CargoComponent] = []
    refs: set[str] = set()
    digests: set[str] = set()
    excluded_count = 0
    for raw in components:
        component, scope = _component(raw)
        if component.bom_ref in refs or component.package_sha256 in digests:
            raise ReleaseLegalError("pydantic-core CycloneDX components alias")
        refs.add(component.bom_ref)
        digests.add(component.package_sha256)
        if scope == "required":
            required.append(component)
        else:
            excluded_count += 1
    if not required or not excluded_count:
        raise ReleaseLegalError("pydantic-core CycloneDX static/excluded scope is incomplete")
    _validate_dependency_graph(value["dependencies"], root_ref=root_ref, component_refs=refs)
    return CargoInventory(
        exact_sbom=contents,
        exact_sbom_sha256=hashlib.sha256(contents).hexdigest(),
        required=tuple(
            sorted(required, key=lambda item: (item.name, item.version, item.package_sha256))
        ),
        excluded_count=excluded_count,
    )


def inspect_cargo_legal_corpus(
    files: tuple[CapturedFile, ...],
    *,
    inventory: CargoInventory,
    root: Path,
) -> CargoLegalCorpus:
    """Validate one complete checksum-keyed crate legal-text corpus."""

    manifest_path = root / "manifest.json"
    manifests = [item for item in files if item.path == manifest_path]
    if len(manifests) != 1 or any(not item.path.is_relative_to(root) for item in files):
        raise ReleaseLegalError("Cargo legal corpus must contain one root manifest")
    manifest_file = manifests[0]
    relatives = {item.path.relative_to(root).as_posix(): item for item in files}
    if "manifest.json" not in relatives:
        raise ReleaseLegalError("Cargo legal corpus manifest must be at its root")
    value = strict_json(manifest_file.contents, label="Cargo legal corpus manifest")
    if (
        type(value) is not dict
        or set(value) != {"components", "schema_id", "schema_version"}
        or value["schema_id"] != "branespace.cargo-legal-corpus"
        or value["schema_version"] != 1
        or type(value["components"]) is not list
    ):
        raise ReleaseLegalError("Cargo legal corpus manifest root is invalid")
    expected = {item.package_sha256: item for item in inventory.required}
    records: dict[str, CargoLegalRecord] = {}
    used_texts: set[str] = set()
    output_texts: dict[str, LegalText] = {}
    for raw in value["components"]:
        record, referenced, texts = _corpus_component(raw, expected=expected, files=relatives)
        if record.package_sha256 in records:
            raise ReleaseLegalError("Cargo legal corpus contains duplicate components")
        records[record.package_sha256] = record
        used_texts.update(referenced)
        for digest, text in texts.items():
            prior = output_texts.get(digest)
            if prior is None:
                output_texts[digest] = text
            elif prior.contents != text.contents:
                raise ReleaseLegalError("Cargo legal corpus text digest collides")
            else:
                output_texts[digest] = LegalText(
                    contents=text.contents,
                    sha256=text.sha256,
                    kinds=tuple(sorted(set(prior.kinds) | set(text.kinds))),
                    source_path=min(prior.source_path, text.source_path),
                )
    if set(records) != set(expected):
        raise ReleaseLegalError("Cargo legal corpus does not cover every static component")
    expected_paths = {"manifest.json", *(f"texts/{digest}.txt" for digest in used_texts)}
    if set(relatives) != expected_paths:
        raise ReleaseLegalError("Cargo legal corpus contains missing or unreferenced files")
    return CargoLegalCorpus(
        manifest_sha256=manifest_file.sha256,
        records=tuple(records[digest] for digest in sorted(records)),
        texts=tuple(output_texts[digest] for digest in sorted(output_texts)),
    )


def strict_json(contents: bytes, *, label: str) -> object:
    """Decode bounded UTF-8 JSON while rejecting duplicate keys and constants."""

    if type(contents) is not bytes or not contents or len(contents) > 32 * 1024 * 1024:
        raise ReleaseLegalError(f"{label} bytes are invalid")

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in items:
            if type(key) is not str or key in result:
                raise ReleaseLegalError(f"{label} contains duplicate or invalid keys")
            result[key] = value
        return result

    try:
        return json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=lambda _value: (_ for _ in ()).throw(
                ReleaseLegalError(f"{label} contains a non-finite number")
            ),
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseLegalError(f"{label} is not strict UTF-8 JSON") from exc


def _validate_metadata(value: object, *, expected_version: str) -> str:
    if type(value) is not dict or set(value) != {"component", "properties", "timestamp", "tools"}:
        raise ReleaseLegalError("pydantic-core CycloneDX metadata is invalid")
    component = value["component"]
    if (
        type(component) is not dict
        or component.get("name") != "pydantic-core"
        or component.get("version") != expected_version
        or component.get("scope") != "required"
        or type(component.get("bom-ref")) is not str
        or not component["bom-ref"]
    ):
        raise ReleaseLegalError("pydantic-core CycloneDX root component is invalid")
    licenses = component.get("licenses")
    if licenses != [{"expression": "MIT"}]:
        raise ReleaseLegalError("pydantic-core CycloneDX root license is invalid")
    properties = value["properties"]
    if properties != [{"name": "cdx:rustc:sbom:target:all_targets", "value": "true"}]:
        raise ReleaseLegalError("pydantic-core CycloneDX target scope is invalid")
    tools = value["tools"]
    if (
        type(tools) is not list
        or len(tools) != 1
        or type(tools[0]) is not dict
        or tools[0].get("name") != "cargo-cyclonedx"
        or type(tools[0].get("version")) is not str
        or not tools[0]["version"]
    ):
        raise ReleaseLegalError("pydantic-core CycloneDX producer is invalid")
    return component["bom-ref"]


def _component(value: object) -> tuple[CargoComponent, str]:
    if type(value) is not dict or not set(value) <= _COMPONENT_KEYS:
        raise ReleaseLegalError("pydantic-core CycloneDX component is invalid")
    required = {"bom-ref", "hashes", "licenses", "name", "purl", "scope", "type", "version"}
    if (
        not required <= set(value)
        or value["type"] != "library"
        or value["scope"]
        not in {
            "required",
            "excluded",
        }
    ):
        raise ReleaseLegalError("pydantic-core CycloneDX component coordinates are invalid")
    strings = (value["bom-ref"], value["name"], value["version"], value["purl"])
    if any(type(item) is not str or not item or len(item) > 2048 for item in strings):
        raise ReleaseLegalError("pydantic-core CycloneDX component strings are invalid")
    if not value["purl"].startswith("pkg:cargo/") or "@" not in value["purl"]:
        raise ReleaseLegalError("pydantic-core CycloneDX component purl is invalid")
    hashes = value["hashes"]
    licenses = value["licenses"]
    if (
        type(hashes) is not list
        or len(hashes) != 1
        or type(hashes[0]) is not dict
        or hashes[0].get("alg") != "SHA-256"
        or type(hashes[0].get("content")) is not str
        or _DIGEST.fullmatch(hashes[0]["content"]) is None
        or type(licenses) is not list
        or len(licenses) != 1
        or type(licenses[0]) is not dict
        or set(licenses[0]) != {"expression"}
        or type(licenses[0]["expression"]) is not str
    ):
        raise ReleaseLegalError("pydantic-core CycloneDX component hash/license is invalid")
    if value["purl"] != f"pkg:cargo/{value['name']}@{value['version']}":
        raise ReleaseLegalError("pydantic-core CycloneDX component purl does not bind name/version")
    declared = licenses[0]["expression"]
    selected = select_license(declared)
    return (
        CargoComponent(
            name=value["name"],
            version=value["version"],
            package_sha256=hashes[0]["content"],
            purl=value["purl"],
            bom_ref=value["bom-ref"],
            declared_license=declared,
            selected_license=selected,
        ),
        value["scope"],
    )


def _validate_dependency_graph(
    value: object,
    *,
    root_ref: str,
    component_refs: set[str],
) -> None:
    if type(value) is not list or len(value) != len(component_refs) + 1:
        raise ReleaseLegalError("pydantic-core CycloneDX dependency graph is incomplete")
    expected = component_refs | {root_ref}
    graph: dict[str, tuple[str, ...]] = {}
    for raw in value:
        if type(raw) is not dict or not set(raw) <= {"ref", "dependsOn"} or "ref" not in raw:
            raise ReleaseLegalError("pydantic-core CycloneDX dependency entry is invalid")
        ref = raw["ref"]
        dependencies = raw.get("dependsOn", [])
        if (
            type(ref) is not str
            or ref not in expected
            or ref in graph
            or type(dependencies) is not list
            or any(type(item) is not str or item not in component_refs for item in dependencies)
            or len(dependencies) != len(set(dependencies))
            or ref in dependencies
        ):
            raise ReleaseLegalError("pydantic-core CycloneDX dependency graph aliases or escapes")
        graph[ref] = tuple(dependencies)
    if set(graph) != expected:
        raise ReleaseLegalError("pydantic-core CycloneDX dependency graph is incomplete")
    reachable: set[str] = set()
    pending = [root_ref]
    while pending:
        ref = pending.pop()
        if ref in reachable:
            continue
        reachable.add(ref)
        pending.extend(graph[ref])
    if reachable != expected:
        raise ReleaseLegalError(
            "pydantic-core CycloneDX dependency graph has unreachable components"
        )


def _corpus_component(
    value: object,
    *,
    expected: dict[str, CargoComponent],
    files: dict[str, CapturedFile],
) -> tuple[CargoLegalRecord, set[str], dict[str, LegalText]]:
    if type(value) is not dict or set(value) != {
        "files",
        "name",
        "package_sha256",
        "selected_license",
        "version",
    }:
        raise ReleaseLegalError("Cargo legal corpus component entry is invalid")
    digest = value["package_sha256"]
    component = expected.get(digest) if type(digest) is str else None
    if (
        component is None
        or value["name"] != component.name
        or value["version"] != component.version
        or value["selected_license"] != component.selected_license
        or type(value["files"]) is not list
        or not value["files"]
    ):
        raise ReleaseLegalError("Cargo legal corpus component coordinate does not match the SBOM")
    required_ids = selected_license_ids(component.selected_license)
    covered_ids: set[str] = set()
    referenced: set[str] = set()
    output_texts: dict[str, LegalText] = {}
    has_attribution = False
    for raw in value["files"]:
        if type(raw) is not dict or set(raw) != {"kinds", "license_ids", "sha256"}:
            raise ReleaseLegalError("Cargo legal corpus file record is invalid")
        text_digest = raw["sha256"]
        kinds = raw["kinds"]
        license_ids = raw["license_ids"]
        path = f"texts/{text_digest}.txt"
        captured = files.get(path) if type(text_digest) is str else None
        if (
            captured is None
            or _DIGEST.fullmatch(text_digest) is None
            or captured.sha256 != text_digest
            or text_digest in referenced
            or type(kinds) is not list
            or not kinds
            or len(kinds) != len(set(kinds))
            or any(item not in {"copyright", "license", "notice"} for item in kinds)
            or type(license_ids) is not list
            or len(license_ids) != len(set(license_ids))
            or any(item not in required_ids for item in license_ids)
            or ("license" in kinds) != bool(license_ids)
        ):
            raise ReleaseLegalError("Cargo legal corpus file does not bind exact obligations")
        referenced.add(text_digest)
        covered_ids.update(license_ids)
        has_attribution |= bool({"copyright", "notice"} & set(kinds))
        if "copyright" in kinds and b"copyright" not in captured.contents.lower():
            raise ReleaseLegalError("Cargo copyright text lacks an explicit copyright statement")
        text = legal_text(
            captured.contents,
            source_path=path,
            declared_kinds=tuple(sorted(kinds)),
        )
        output_texts[text_digest] = text
    if covered_ids != set(required_ids) or not has_attribution:
        raise ReleaseLegalError("Cargo legal corpus component obligations are incomplete")
    return (
        CargoLegalRecord(
            package_sha256=digest,
            selected_license=component.selected_license,
            text_sha256s=tuple(sorted(referenced)),
        ),
        referenced,
        output_texts,
    )


__all__ = (
    "inspect_cargo_legal_corpus",
    "inspect_pydantic_core_sbom",
    "strict_json",
)
