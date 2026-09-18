from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.extensions.plugins import PluginManifest


class PluginContractKind(StrEnum):
    BRANE_TYPE = "brane_type"
    RELATION_TYPE = "relation_type"
    EVENT_TYPE = "event_type"
    PROJECTION = "projection"
    STREAM = "stream"


@dataclass(frozen=True)
class DeclaredPluginContract:
    kind: PluginContractKind
    contract_name: str
    plugin_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", validate_contract_kind(self.kind))
        object.__setattr__(
            self,
            "contract_name",
            require_non_empty("contract_name", self.contract_name),
        )
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))


class DeclaredPluginContractCatalogError(ValueError):
    """Raised when declared plugin contract catalog data is invalid."""


class DeclaredPluginContractCatalog:
    def __init__(self, declarations: Iterable[DeclaredPluginContract] = ()) -> None:
        self._declarations = tuple(declarations)

    @classmethod
    def from_manifests(cls, manifests: Iterable[PluginManifest]) -> DeclaredPluginContractCatalog:
        declarations: list[DeclaredPluginContract] = []
        for manifest in manifests:
            declarations.extend(
                declared_contracts_for(
                    plugin_id=manifest.id,
                    kind=PluginContractKind.BRANE_TYPE,
                    contract_names=manifest.brane_types,
                )
            )
            declarations.extend(
                declared_contracts_for(
                    plugin_id=manifest.id,
                    kind=PluginContractKind.RELATION_TYPE,
                    contract_names=manifest.relation_types,
                )
            )
            declarations.extend(
                declared_contracts_for(
                    plugin_id=manifest.id,
                    kind=PluginContractKind.EVENT_TYPE,
                    contract_names=manifest.event_types,
                )
            )
            declarations.extend(
                declared_contracts_for(
                    plugin_id=manifest.id,
                    kind=PluginContractKind.PROJECTION,
                    contract_names=manifest.projections,
                )
            )
            declarations.extend(
                declared_contracts_for(
                    plugin_id=manifest.id,
                    kind=PluginContractKind.STREAM,
                    contract_names=manifest.streams,
                )
            )
        return cls(declarations)

    def declarations(self) -> tuple[DeclaredPluginContract, ...]:
        return self._declarations

    def declarations_for_kind(
        self,
        kind: PluginContractKind | str,
    ) -> tuple[DeclaredPluginContract, ...]:
        normalized_kind = validate_contract_kind(kind)
        return tuple(
            sorted(
                (
                    declaration
                    for declaration in self._declarations
                    if declaration.kind is normalized_kind
                ),
                key=lambda declaration: (declaration.contract_name, declaration.plugin_id),
            )
        )

    def count_for_kind(self, kind: PluginContractKind | str) -> int:
        return len(self.declarations_for_kind(kind))


def declared_contracts_for(
    *,
    plugin_id: str,
    kind: PluginContractKind,
    contract_names: Iterable[str],
) -> tuple[DeclaredPluginContract, ...]:
    return tuple(
        DeclaredPluginContract(
            kind=kind,
            contract_name=contract_name,
            plugin_id=plugin_id,
        )
        for contract_name in contract_names
    )


def validate_contract_kind(value: PluginContractKind | str) -> PluginContractKind:
    if isinstance(value, PluginContractKind):
        return value
    if isinstance(value, str):
        try:
            return PluginContractKind(value)
        except ValueError as exc:
            raise DeclaredPluginContractCatalogError(
                "plugin contract kind is not supported."
            ) from exc
    raise DeclaredPluginContractCatalogError("plugin contract kind must be a string.")


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise DeclaredPluginContractCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise DeclaredPluginContractCatalogError(f"{field_name} must not be empty or padded.")
    return value
