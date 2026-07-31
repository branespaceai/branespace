from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass


class CapabilityDeclarationDirection(StrEnum):
    PROVIDES = "provides"
    REQUIRES = "requires"


@dataclass(frozen=True)
class CapabilityDeclaration:
    capability_name: str
    plugin_id: str
    direction: CapabilityDeclarationDirection
    risk_class: RiskClass | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        object.__setattr__(
            self,
            "plugin_id",
            require_non_empty("plugin_id", self.plugin_id),
        )
        object.__setattr__(self, "direction", validate_direction(self.direction))
        if self.direction is CapabilityDeclarationDirection.PROVIDES and self.risk_class is None:
            raise CapabilityCatalogError("provided capability declarations require risk_class.")
        if self.risk_class is not None and not isinstance(self.risk_class, RiskClass):
            raise CapabilityCatalogError("risk_class must be a RiskClass value.")


class CapabilityCatalogError(ValueError):
    """Raised when declared capability catalog data is invalid."""


class CapabilityCatalog:
    def __init__(self, declarations: Iterable[CapabilityDeclaration] = ()) -> None:
        self._declarations = tuple(declarations)

    @classmethod
    def from_manifests(cls, manifests: Iterable[PluginManifest]) -> CapabilityCatalog:
        declarations: list[CapabilityDeclaration] = []
        for manifest in manifests:
            for provided in manifest.capabilities.provides:
                declarations.append(
                    CapabilityDeclaration(
                        capability_name=provided.name,
                        plugin_id=manifest.id,
                        direction=CapabilityDeclarationDirection.PROVIDES,
                        risk_class=provided.risk_class,
                    )
                )
            for required in manifest.capabilities.requires:
                declarations.append(
                    CapabilityDeclaration(
                        capability_name=required,
                        plugin_id=manifest.id,
                        direction=CapabilityDeclarationDirection.REQUIRES,
                    )
                )
        return cls(declarations)

    def declarations(self) -> tuple[CapabilityDeclaration, ...]:
        return self._declarations

    def provided_declarations_for(
        self,
        capability_name: str,
    ) -> tuple[CapabilityDeclaration, ...]:
        return tuple(
            sorted(
                (
                    declaration
                    for declaration in self._declarations
                    if declaration.capability_name == capability_name
                    and declaration.direction is CapabilityDeclarationDirection.PROVIDES
                ),
                key=lambda declaration: declaration.plugin_id,
            )
        )

    def providers_for(self, capability_name: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    declaration.plugin_id
                    for declaration in self.provided_declarations_for(capability_name)
                }
            )
        )

    def required_by(self, capability_name: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    declaration.plugin_id
                    for declaration in self._declarations
                    if declaration.capability_name == capability_name
                    and declaration.direction is CapabilityDeclarationDirection.REQUIRES
                }
            )
        )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityCatalogError(f"{field_name} must not be empty or padded.")
    return value


def validate_direction(
    value: CapabilityDeclarationDirection | str,
) -> CapabilityDeclarationDirection:
    if isinstance(value, CapabilityDeclarationDirection):
        return value
    if isinstance(value, str):
        try:
            return CapabilityDeclarationDirection(value)
        except ValueError as exc:
            raise CapabilityCatalogError(
                "capability declaration direction is not supported."
            ) from exc
    raise CapabilityCatalogError("capability declaration direction must be a string.")
