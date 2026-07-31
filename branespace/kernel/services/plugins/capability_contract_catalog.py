from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS = 4_096
SEMANTIC_PROFILE_COMPONENT_ROLE = "semantic_profile"
REQUEST_SCHEMA_COMPONENT_ROLE = "request_schema"
RESPONSE_SCHEMA_COMPONENT_ROLE = "response_schema"
CAPABILITY_SEMANTIC_PROFILE_IDENTITY_CONFLICT = "capability_semantic_profile_identity_conflict"
CAPABILITY_SCHEMA_IDENTITY_CONFLICT = "capability_schema_identity_conflict"
MISSING_CONTRACT = "missing_contract"
SEMANTIC_PROFILE_IDENTITY_CONFLICT = "semantic_profile_identity_conflict"
SCHEMA_IDENTITY_CONFLICT = "schema_identity_conflict"
CONTRACT_DIGEST_MISMATCH = "contract_digest_mismatch"
CAPABILITY_MISMATCH = "capability_mismatch"
REFERENCE_FAILURE_CODE_ORDER = (
    MISSING_CONTRACT,
    SEMANTIC_PROFILE_IDENTITY_CONFLICT,
    SCHEMA_IDENTITY_CONFLICT,
    CONTRACT_DIGEST_MISMATCH,
    CAPABILITY_MISMATCH,
)


@dataclass(frozen=True)
class DeclaredCapabilityContractPackage:
    source_root: str
    manifest_path: str
    declared_steward_plugin_id: str
    contract_id: str
    capability_name: str
    contract_digest: str
    profile_id: str
    media_type: str
    semantic_profile_document: str
    semantic_profile_digest: str
    request_schema_id: str
    request_schema_language: str
    request_schema: Mapping[str, Any]
    request_schema_digest: str
    response_schema_id: str
    response_schema_language: str
    response_schema: Mapping[str, Any]
    response_schema_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_schema", _freeze_json_object(self.request_schema))
        object.__setattr__(self, "response_schema", _freeze_json_object(self.response_schema))


@dataclass(frozen=True)
class DeclaredCapabilityContractReference:
    source_root: str
    manifest_path: str
    declaring_plugin_id: str
    direction: CapabilityContractReferenceDirection
    capability_name: str
    declared_steward_plugin_id: str
    contract_id: str
    declared_contract_digest: str
    available_contract_digest: str | None
    reference_resolved: bool
    failure_codes: tuple[str, ...]


@dataclass(frozen=True)
class CapabilityContractCatalogDiagnostic:
    code: str
    declared_steward_plugin_id: str
    component_role: str
    component_id: str
    affected_contract_ids: tuple[str, ...]
    detail: str


class CapabilityContractCatalogError(ValueError):
    """Raised when capability contract catalog input violates invariants."""


class CapabilityContractCatalogLimitError(CapabilityContractCatalogError):
    """Raised when catalog work would exceed its fixed record budget."""


class DeclaredCapabilityContractCatalog:
    def __init__(
        self,
        *,
        packages: Iterable[DeclaredCapabilityContractPackage] = (),
        references: Iterable[DeclaredCapabilityContractReference] = (),
        diagnostics: Iterable[CapabilityContractCatalogDiagnostic] = (),
    ) -> None:
        self._packages = tuple(sorted(packages, key=_package_sort_key))
        self._references = tuple(sorted(references, key=_reference_sort_key))
        self._diagnostics = tuple(sorted(diagnostics, key=_diagnostic_sort_key))

    @classmethod
    def from_source_records(
        cls,
        records: Iterable[SourcePluginRecord],
        *,
        maximum_records: int = MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS,
    ) -> DeclaredCapabilityContractCatalog:
        if not isinstance(maximum_records, int) or isinstance(maximum_records, bool):
            raise CapabilityContractCatalogLimitError(
                "capability contract catalog record limit must be an integer."
            )
        if maximum_records < 0 or maximum_records > MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS:
            raise CapabilityContractCatalogLimitError(
                "capability contract catalog record limit is outside the supported range."
            )
        source_records = tuple(records)
        plugin_ids = [record.manifest.id for record in source_records]
        if len(set(plugin_ids)) != len(plugin_ids):
            raise CapabilityContractCatalogError(
                "capability contract catalog requires conflict-free source plugin ids."
            )

        package_count = sum(
            len(record.manifest.capabilities.contracts) for record in source_records
        )
        reference_count = sum(_source_record_reference_count(record) for record in source_records)
        _require_record_budget(package_count + reference_count, maximum=maximum_records)

        packages = tuple(
            _package_record(source_record=record, package=package)
            for record in source_records
            for package in record.manifest.capabilities.contracts
        )
        package_index = {
            (package.declared_steward_plugin_id, package.contract_id): package
            for package in packages
        }
        if len(package_index) != len(packages):
            raise CapabilityContractCatalogError(
                "capability contract package identities must be unique per steward."
            )

        diagnostics, conflicted_component_keys = _component_identity_diagnostics(packages)
        _require_record_budget(
            package_count + reference_count + len(diagnostics),
            maximum=maximum_records,
        )
        references = tuple(
            _resolved_reference_record(
                source_record=record,
                direction=direction,
                capability_name=capability_name,
                reference=reference,
                package_index=package_index,
                conflicted_component_keys=conflicted_component_keys,
            )
            for record in source_records
            for direction, capability_name, reference in _source_record_references(record)
        )
        return cls(packages=packages, references=references, diagnostics=diagnostics)

    def packages(self) -> tuple[DeclaredCapabilityContractPackage, ...]:
        return self._packages

    def references(self) -> tuple[DeclaredCapabilityContractReference, ...]:
        return self._references

    def diagnostics(self) -> tuple[CapabilityContractCatalogDiagnostic, ...]:
        return self._diagnostics

    def package_count(self) -> int:
        return len(self._packages)

    def reference_count(self) -> int:
        return len(self._references)

    def diagnostic_count(self) -> int:
        return len(self._diagnostics)

    def structurally_valid(self) -> bool:
        return not self._diagnostics

    def all_references_resolved(self) -> bool:
        return all(reference.reference_resolved for reference in self._references)


def _package_record(
    *,
    source_record: SourcePluginRecord,
    package: CapabilityContractPackage,
) -> DeclaredCapabilityContractPackage:
    steward_plugin_id = source_record.manifest.id
    semantic_digest = capability_semantic_profile_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        profile=package.semantic_profile,
    )
    request_digest = capability_contract_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        schema_role=CapabilityContractSchemaRole.REQUEST,
        schema=package.request_schema,
    )
    response_digest = capability_contract_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=package.capability_name,
        schema_role=CapabilityContractSchemaRole.RESPONSE,
        schema=package.response_schema,
    )
    return DeclaredCapabilityContractPackage(
        source_root=source_record.source_root,
        manifest_path=source_record.manifest_path,
        declared_steward_plugin_id=steward_plugin_id,
        contract_id=package.contract_id,
        capability_name=package.capability_name,
        contract_digest=capability_contract_digest(
            steward_plugin_id=steward_plugin_id,
            package=package,
        ),
        profile_id=package.semantic_profile.profile_id,
        media_type=package.semantic_profile.media_type,
        semantic_profile_document=package.semantic_profile.document,
        semantic_profile_digest=semantic_digest,
        request_schema_id=package.request_schema.schema_id,
        request_schema_language=package.request_schema.schema_language,
        request_schema=package.request_schema.schema,
        request_schema_digest=request_digest,
        response_schema_id=package.response_schema.schema_id,
        response_schema_language=package.response_schema.schema_language,
        response_schema=package.response_schema.schema,
        response_schema_digest=response_digest,
    )


def _component_identity_diagnostics(
    packages: tuple[DeclaredCapabilityContractPackage, ...],
) -> tuple[
    tuple[CapabilityContractCatalogDiagnostic, ...],
    frozenset[tuple[str, str, str]],
]:
    uses: dict[
        tuple[str, str, str],
        dict[str, set[str]],
    ] = defaultdict(lambda: defaultdict(set))
    for package in packages:
        uses[
            (
                package.declared_steward_plugin_id,
                package.profile_id,
                SEMANTIC_PROFILE_COMPONENT_ROLE,
            )
        ][package.semantic_profile_digest].add(package.contract_id)
        uses[
            (
                package.declared_steward_plugin_id,
                package.request_schema_id,
                REQUEST_SCHEMA_COMPONENT_ROLE,
            )
        ][package.request_schema_digest].add(package.contract_id)
        uses[
            (
                package.declared_steward_plugin_id,
                package.response_schema_id,
                RESPONSE_SCHEMA_COMPONENT_ROLE,
            )
        ][package.response_schema_digest].add(package.contract_id)

    diagnostics: list[CapabilityContractCatalogDiagnostic] = []
    conflicted: set[tuple[str, str, str]] = set()
    for (steward_plugin_id, component_id, component_role), digest_uses in sorted(
        uses.items(), key=lambda item: item[0]
    ):
        if len(digest_uses) <= 1:
            continue
        conflicted.add((steward_plugin_id, component_id, component_role))
        contract_ids = tuple(
            sorted(
                contract_id
                for contracts_for_digest in digest_uses.values()
                for contract_id in contracts_for_digest
            )
        )
        diagnostics.append(
            CapabilityContractCatalogDiagnostic(
                code=(
                    CAPABILITY_SEMANTIC_PROFILE_IDENTITY_CONFLICT
                    if component_role == SEMANTIC_PROFILE_COMPONENT_ROLE
                    else CAPABILITY_SCHEMA_IDENTITY_CONFLICT
                ),
                declared_steward_plugin_id=steward_plugin_id,
                component_role=component_role,
                component_id=component_id,
                affected_contract_ids=contract_ids,
                detail=(
                    f"{component_role} identity has conflicting declarations: "
                    f"{steward_plugin_id}:{component_id}."
                ),
            )
        )
    return tuple(diagnostics), frozenset(conflicted)


def _resolved_reference_record(
    *,
    source_record: SourcePluginRecord,
    direction: CapabilityContractReferenceDirection,
    capability_name: str,
    reference: CapabilityContractReference,
    package_index: Mapping[tuple[str, str], DeclaredCapabilityContractPackage],
    conflicted_component_keys: frozenset[tuple[str, str, str]],
) -> DeclaredCapabilityContractReference:
    package = package_index.get((reference.steward_plugin_id, reference.contract_id))
    failures: set[str] = set()
    if package is None:
        failures.add(MISSING_CONTRACT)
    else:
        if (
            package.declared_steward_plugin_id,
            package.profile_id,
            SEMANTIC_PROFILE_COMPONENT_ROLE,
        ) in conflicted_component_keys:
            failures.add(SEMANTIC_PROFILE_IDENTITY_CONFLICT)
        if (
            package.declared_steward_plugin_id,
            package.request_schema_id,
            REQUEST_SCHEMA_COMPONENT_ROLE,
        ) in conflicted_component_keys or (
            package.declared_steward_plugin_id,
            package.response_schema_id,
            RESPONSE_SCHEMA_COMPONENT_ROLE,
        ) in conflicted_component_keys:
            failures.add(SCHEMA_IDENTITY_CONFLICT)
        if package.contract_digest != reference.contract_digest:
            failures.add(CONTRACT_DIGEST_MISMATCH)
        if package.capability_name != capability_name:
            failures.add(CAPABILITY_MISMATCH)
    ordered_failures = tuple(code for code in REFERENCE_FAILURE_CODE_ORDER if code in failures)
    return DeclaredCapabilityContractReference(
        source_root=source_record.source_root,
        manifest_path=source_record.manifest_path,
        declaring_plugin_id=source_record.manifest.id,
        direction=direction,
        capability_name=capability_name,
        declared_steward_plugin_id=reference.steward_plugin_id,
        contract_id=reference.contract_id,
        declared_contract_digest=reference.contract_digest,
        available_contract_digest=None if package is None else package.contract_digest,
        reference_resolved=not ordered_failures,
        failure_codes=ordered_failures,
    )


def _source_record_reference_count(record: SourcePluginRecord) -> int:
    return sum(
        len(provided.contract_references) for provided in record.manifest.capabilities.provides
    ) + sum(
        len(requirement.accepts)
        for requirement in record.manifest.capabilities.contract_requirements
    )


def _source_record_references(
    record: SourcePluginRecord,
) -> tuple[
    tuple[
        CapabilityContractReferenceDirection,
        str,
        CapabilityContractReference,
    ],
    ...,
]:
    references: list[
        tuple[
            CapabilityContractReferenceDirection,
            str,
            CapabilityContractReference,
        ]
    ] = []
    for provided in record.manifest.capabilities.provides:
        references.extend(
            (
                CapabilityContractReferenceDirection.PROVIDES,
                provided.name,
                reference,
            )
            for reference in provided.contract_references
        )
    for requirement in record.manifest.capabilities.contract_requirements:
        references.extend(
            (
                CapabilityContractReferenceDirection.REQUIRES,
                requirement.name,
                reference,
            )
            for reference in requirement.accepts
        )
    return tuple(references)


def _package_sort_key(
    package: DeclaredCapabilityContractPackage,
) -> tuple[str, str, str]:
    return (
        package.declared_steward_plugin_id,
        package.contract_id,
        package.contract_digest,
    )


def _reference_sort_key(
    reference: DeclaredCapabilityContractReference,
) -> tuple[str, str, str, str, str, str]:
    return (
        reference.declaring_plugin_id,
        reference.direction.value,
        reference.capability_name,
        reference.declared_steward_plugin_id,
        reference.contract_id,
        reference.declared_contract_digest,
    )


def _diagnostic_sort_key(
    diagnostic: CapabilityContractCatalogDiagnostic,
) -> tuple[str, str, str, str, tuple[str, ...]]:
    return (
        diagnostic.code,
        diagnostic.declared_steward_plugin_id,
        diagnostic.component_role,
        diagnostic.component_id,
        diagnostic.affected_contract_ids,
    )


def _require_record_budget(record_count: int, *, maximum: int) -> None:
    if record_count > maximum:
        raise CapabilityContractCatalogLimitError(
            "capability contract catalog exceeds its record limit."
        )


def _freeze_json_object(value: Mapping[str, Any]) -> Mapping[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, Mapping):
        raise CapabilityContractCatalogError("capability contract schema must be an object.")
    return freeze_json_like(compatible)
