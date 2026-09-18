"""Canonical SPDX 2.3 and notice documents for Web Shell dependencies."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from urllib.parse import quote

from tools.web_shell.legal.web_shell_legal_cache import integrity_bytes
from tools.web_shell.legal.web_shell_legal_redistribution import DIST_CONTENT_MODEL_LIMITATION
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    canonical_json_bytes,
    exact_keys,
    mapping,
    sequence,
)

_CHECKSUM = re.compile(r"[0-9a-f]{128}\Z")
_RELATIONSHIPS = frozenset({"BUILD_DEPENDENCY_OF", "DESCRIBES", "RUNTIME_DEPENDENCY_OF"})
SPDX_DOCUMENT_NAME = "branespace-web-shell-locked-dependencies"
SPDX_ROOT_ID = "SPDXRef-WebShell-Source"


def build_spdx(
    packages: Sequence[Mapping[str, object]],
    *,
    created: str,
    document_namespace: str,
    root_name: str,
    root_version: str,
    root_license: str,
    root_production_dependencies: Sequence[str],
    root_build_dependencies: Sequence[str],
) -> bytes:
    by_path = {package["lock_path"]: package for package in packages}
    spdx_packages: list[dict[str, object]] = [
        {
            "SPDXID": SPDX_ROOT_ID,
            "copyrightText": "NOASSERTION",
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": root_license,
            "licenseDeclared": root_license,
            "name": root_name,
            "supplier": "NOASSERTION",
            "versionInfo": root_version,
        }
    ]
    relationships: list[dict[str, str]] = [
        {
            "relatedSpdxElement": SPDX_ROOT_ID,
            "relationshipType": "DESCRIBES",
            "spdxElementId": "SPDXRef-DOCUMENT",
        }
    ]
    for package in packages:
        texts = [
            *package["license_texts"],
            *package["notice_texts"],
            *package["attribution_texts"],
        ]
        spdx_packages.append(
            {
                "SPDXID": package["spdx_id"],
                "checksums": [
                    {
                        "algorithm": "SHA512",
                        "checksumValue": integrity_bytes(package["integrity"]).hex(),
                    }
                ],
                "comment": (
                    f"Lock scope: {package['scope']}; browser redistributed: "
                    f"{str(package['redistributed']).lower()}"
                ),
                "copyrightText": "NOASSERTION",
                "downloadLocation": package["resolved"],
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceLocator": (
                            f"pkg:npm/{quote(package['name'], safe='/')}@"
                            f"{quote(package['version'], safe='')}"
                        ),
                        "referenceType": "purl",
                    }
                ],
                "filesAnalyzed": False,
                "licenseComments": (
                    "Included legal texts: " + ", ".join(texts)
                    if texts
                    else (
                        "No full text retained: authenticated build-only package with no "
                        "bounded dist redistribution evidence."
                    )
                ),
                "licenseConcluded": package["concluded_license"],
                "licenseDeclared": package["declared_license"],
                "name": package["name"],
                "sourceInfo": (
                    f"Authenticated npm tarball {package['tarball_sha256']}; "
                    f"decoded package tree {package['tarball_tree_sha256']}"
                ),
                "supplier": "NOASSERTION",
                "versionInfo": package["version"],
            }
        )
        relationship_types = {
            "build_only": ("BUILD_DEPENDENCY_OF",),
            "production": ("RUNTIME_DEPENDENCY_OF",),
            "production_and_build": ("BUILD_DEPENDENCY_OF", "RUNTIME_DEPENDENCY_OF"),
        }[package["scope"]]
        relationships.extend(
            {
                "relatedSpdxElement": package["spdx_id"],
                "relationshipType": relationship,
                "spdxElementId": by_path[dependency]["spdx_id"],
            }
            for dependency in package["dependencies"]
            for relationship in relationship_types
        )
    relationships.extend(
        {
            "relatedSpdxElement": SPDX_ROOT_ID,
            "relationshipType": "RUNTIME_DEPENDENCY_OF",
            "spdxElementId": by_path[path]["spdx_id"],
        }
        for path in root_production_dependencies
    )
    relationships.extend(
        {
            "relatedSpdxElement": SPDX_ROOT_ID,
            "relationshipType": "BUILD_DEPENDENCY_OF",
            "spdxElementId": by_path[path]["spdx_id"],
        }
        for path in root_build_dependencies
    )
    relationships.extend(
        {
            "relatedSpdxElement": SPDX_ROOT_ID,
            "relationshipType": "RUNTIME_DEPENDENCY_OF",
            "spdxElementId": package["spdx_id"],
        }
        for package in packages
        if package["scope"] == "build_only" and package["redistributed"] is True
    )
    relationships.sort(
        key=lambda item: (
            item["spdxElementId"],
            item["relationshipType"],
            item["relatedSpdxElement"],
        )
    )
    value = {
        "SPDXID": "SPDXRef-DOCUMENT",
        "creationInfo": {
            "created": created,
            "creators": ["Tool: branespace-web-shell-legal/1"],
        },
        "dataLicense": "CC0-1.0",
        "documentNamespace": document_namespace,
        "name": SPDX_DOCUMENT_NAME,
        "packages": spdx_packages,
        "relationships": relationships,
        "spdxVersion": "SPDX-2.3",
    }
    validate_spdx_value(value, expected_locked_packages=len(packages))
    return canonical_json_bytes(value)


def build_notices(
    packages: Sequence[Mapping[str, object]],
    *,
    created: str,
    full_lock_count: int,
    excluded_optional_count: int,
) -> bytes:
    lines = [
        "Branespace Web Shell Locked Dependency Notices",
        "================================================",
        "",
        f"Deterministic document time: {created}",
        "",
        f"Canonical lock coordinates: {full_lock_count}",
        f"Authenticated installed packages: {len(packages)}",
        f"Lock-only excluded optional coordinates: {excluded_optional_count}",
        "",
        "Production entries are conservatively treated as browser-distribution dependencies.",
        "Build-only entries are authenticated build custody and are represented as browser",
        "runtime material only when the bounded dist content model finds evidence.",
        "",
        "Bounded dist-content model limitation:",
        f"  {DIST_CONTENT_MODEL_LIMITATION}",
        "",
        "This dependency record does not cover Branespace Core/Python dependencies or a",
        "separately redistributed Node.js/npm runtime.",
        "",
    ]
    for package in packages:
        lines.extend(
            [
                f"{package['name']} {package['version']}",
                f"  Lock path: {package['lock_path']}",
                f"  Scope: {package['scope']}",
                f"  Browser redistributed: {str(package['redistributed']).lower()}",
                f"  Declared license: {package['declared_license']}",
                f"  Concluded license: {package['concluded_license']}",
                "  License texts:",
                *(
                    [f"    - {path}" for path in package["license_texts"]]
                    or ["    - none (authenticated build-only; no dist evidence)"]
                ),
            ]
        )
        if package["redistribution_evidence"]:
            lines.extend(
                [
                    "  Redistribution evidence:",
                    *[f"    - {item}" for item in package["redistribution_evidence"]],
                ]
            )
        for label, field in (
            ("Additional notices", "notice_texts"),
            ("Copyright/font attribution evidence", "attribution_texts"),
        ):
            if package[field]:
                lines.extend([f"  {label}:", *[f"    - {path}" for path in package[field]]])
        lines.append("")
    return ("\n".join(lines).rstrip() + "\n").encode("utf-8")


def validate_spdx_value(value: object, *, expected_locked_packages: int) -> None:
    document = mapping(value, role="SPDX document")
    exact_keys(
        document,
        {
            "SPDXID",
            "creationInfo",
            "dataLicense",
            "documentNamespace",
            "name",
            "packages",
            "relationships",
            "spdxVersion",
        },
        role="SPDX document",
    )
    if (
        document["SPDXID"] != "SPDXRef-DOCUMENT"
        or document["spdxVersion"] != "SPDX-2.3"
        or document["dataLicense"] != "CC0-1.0"
        or document["name"] != SPDX_DOCUMENT_NAME
    ):
        raise LegalInputError("SPDX document identity is invalid")
    creation = mapping(document["creationInfo"], role="SPDX creationInfo")
    exact_keys(creation, {"created", "creators"}, role="SPDX creationInfo")
    if type(creation["created"]) is not str or creation["creators"] != [
        "Tool: branespace-web-shell-legal/1"
    ]:
        raise LegalInputError("SPDX creationInfo is invalid")
    packages = sequence(document["packages"], role="SPDX packages")
    if len(packages) != expected_locked_packages + 1:
        raise LegalInputError("SPDX package inventory does not match the full lock")
    identifiers: set[str] = {"SPDXRef-DOCUMENT"}
    for index, raw in enumerate(packages):
        package = mapping(raw, role="SPDX package")
        identifier = package.get("SPDXID")
        if type(identifier) is not str or identifier in identifiers:
            raise LegalInputError("SPDX package identity is invalid or duplicated")
        identifiers.add(identifier)
        _validate_spdx_package(package, root=index == 0)
    relationships = sequence(document["relationships"], role="SPDX relationships")
    previous: tuple[str, str, str] | None = None
    seen: set[tuple[str, str, str]] = set()
    for raw in relationships:
        relationship = mapping(raw, role="SPDX relationship")
        exact_keys(
            relationship,
            {"relatedSpdxElement", "relationshipType", "spdxElementId"},
            role="SPDX relationship",
        )
        coordinate = (
            relationship["spdxElementId"],
            relationship["relationshipType"],
            relationship["relatedSpdxElement"],
        )
        if (
            any(type(item) is not str for item in coordinate)
            or coordinate[0] not in identifiers
            or coordinate[2] not in identifiers
            or coordinate[1] not in _RELATIONSHIPS
            or coordinate in seen
            or (previous is not None and coordinate < previous)
        ):
            raise LegalInputError("SPDX relationship graph is invalid or noncanonical")
        seen.add(coordinate)
        previous = coordinate


def _validate_spdx_package(package: Mapping[str, object], *, root: bool) -> None:
    root_keys = {
        "SPDXID",
        "copyrightText",
        "downloadLocation",
        "filesAnalyzed",
        "licenseConcluded",
        "licenseDeclared",
        "name",
        "supplier",
        "versionInfo",
    }
    dependency_keys = root_keys | {
        "checksums",
        "comment",
        "externalRefs",
        "licenseComments",
        "sourceInfo",
    }
    exact_keys(package, root_keys if root else dependency_keys, role="SPDX package")
    for field in (
        "SPDXID",
        "copyrightText",
        "downloadLocation",
        "licenseConcluded",
        "licenseDeclared",
        "name",
        "supplier",
        "versionInfo",
    ):
        if type(package[field]) is not str or not package[field]:
            raise LegalInputError("SPDX package string field is invalid")
    if package["filesAnalyzed"] is not False:
        raise LegalInputError("SPDX package filesAnalyzed policy differs")
    if root:
        if package["SPDXID"] != SPDX_ROOT_ID:
            raise LegalInputError("SPDX root package identity differs")
        return
    checksums = sequence(package["checksums"], role="SPDX checksums")
    if len(checksums) != 1:
        raise LegalInputError("SPDX package checksum inventory is invalid")
    checksum = mapping(checksums[0], role="SPDX checksum")
    exact_keys(checksum, {"algorithm", "checksumValue"}, role="SPDX checksum")
    if checksum["algorithm"] != "SHA512" or not _CHECKSUM.fullmatch(str(checksum["checksumValue"])):
        raise LegalInputError("SPDX package checksum is not lowercase SHA-512")
    external = sequence(package["externalRefs"], role="SPDX external references")
    if len(external) != 1:
        raise LegalInputError("SPDX package external reference inventory is invalid")
    reference = mapping(external[0], role="SPDX external reference")
    exact_keys(
        reference,
        {"referenceCategory", "referenceLocator", "referenceType"},
        role="SPDX external reference",
    )
    if (
        reference["referenceCategory"] != "PACKAGE-MANAGER"
        or reference["referenceType"] != "purl"
        or type(reference["referenceLocator"]) is not str
        or not reference["referenceLocator"].startswith("pkg:npm/")
    ):
        raise LegalInputError("SPDX package purl reference is invalid")
