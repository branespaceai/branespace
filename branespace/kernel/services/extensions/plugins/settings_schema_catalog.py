from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginSettingsAction,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemorySettingsActionHostCommandName,
)
from branespace.kernel.domain.substrate.json_values import (
    freeze_json_like,
    to_json_compatible,
)

PLUGIN_SETTINGS_ACTION_SCHEMA_ID = "plugin.settings.action.v1"

_MEMORY_REVECTORIZE_CONTRACT_IDENTITY = (
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
)


@dataclass(frozen=True)
class DeclaredPluginSettingsSchema:
    plugin_id: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.plugin_id, str)
            or self.plugin_id != self.plugin_id.strip()
            or not self.plugin_id
        ):
            raise DeclaredPluginSettingsSchemaCatalogError("plugin_id must not be empty or padded.")
        compatible_schema = to_json_compatible(self.schema)
        if not isinstance(compatible_schema, Mapping):
            raise DeclaredPluginSettingsSchemaCatalogError("settings schema must be a JSON object.")
        object.__setattr__(self, "schema", freeze_json_like(compatible_schema))


class DeclaredPluginSettingsSchemaCatalogError(ValueError):
    """Raised when declared plugin settings schema catalog data is invalid."""


@dataclass(frozen=True)
class DeclaredPluginSettingsAction:
    plugin_id: str
    id: str
    label: str
    description: str
    placement: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str
    _host_command: MemorySettingsActionHostCommandName | None
    schema_id: str = field(init=False, default=PLUGIN_SETTINGS_ACTION_SCHEMA_ID)

    def __post_init__(self) -> None:
        if self._host_command is not None and not isinstance(
            self._host_command, MemorySettingsActionHostCommandName
        ):
            raise DeclaredPluginSettingsSchemaCatalogError(
                "settings action host command must be a recognized host-owned command."
            )
        if (
            self._host_command is not None
            and (
                self.steward_plugin_id,
                self.contract_id,
                self.contract_digest,
            )
            != _MEMORY_REVECTORIZE_CONTRACT_IDENTITY
        ):
            raise DeclaredPluginSettingsSchemaCatalogError(
                "settings action host command does not match its recognized contract."
            )

    @property
    def host_command_name(self) -> str | None:
        if self._host_command is None:
            return None
        return self._host_command.value


class DeclaredPluginSettingsSchemaCatalog:
    def __init__(
        self,
        schemas: Iterable[DeclaredPluginSettingsSchema] = (),
        actions: Iterable[DeclaredPluginSettingsAction] = (),
    ) -> None:
        self._schemas = tuple(sorted(schemas, key=lambda schema: schema.plugin_id))
        self._actions = tuple(sorted(actions, key=lambda action: (action.plugin_id, action.id)))

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginSettingsSchemaCatalog:
        manifest_snapshot = tuple(manifests)
        available_contract_identities = frozenset(
            (
                manifest.id,
                package.contract_id,
                capability_contract_digest(
                    steward_plugin_id=manifest.id,
                    package=package,
                ),
            )
            for manifest in manifest_snapshot
            for package in manifest.capabilities.contracts
        )
        return cls(
            schemas=(
                DeclaredPluginSettingsSchema(
                    plugin_id=manifest.id,
                    schema=manifest.settings_schema,
                )
                for manifest in manifest_snapshot
                if manifest.settings_schema
            ),
            actions=(
                _declared_settings_action(
                    plugin_id=manifest.id,
                    action=action,
                    available_contract_identities=available_contract_identities,
                )
                for manifest in manifest_snapshot
                for action in manifest.settings_actions
            ),
        )

    def schemas(self) -> tuple[DeclaredPluginSettingsSchema, ...]:
        return self._schemas

    def count(self) -> int:
        return len(self._schemas)

    def actions(self) -> tuple[DeclaredPluginSettingsAction, ...]:
        return self._actions

    def action_count(self) -> int:
        return len(self._actions)


def _declared_settings_action(
    *,
    plugin_id: str,
    action: PluginSettingsAction,
    available_contract_identities: frozenset[tuple[str, str, str]],
) -> DeclaredPluginSettingsAction:
    reference = action.operation_contract_reference
    contract_identity = (
        reference.steward_plugin_id,
        reference.contract_id,
        reference.contract_digest,
    )
    host_command = None
    if (
        contract_identity == _MEMORY_REVECTORIZE_CONTRACT_IDENTITY
        and contract_identity in available_contract_identities
    ):
        host_command = MemorySettingsActionHostCommandName.START_REVECTORIZATION

    return DeclaredPluginSettingsAction(
        plugin_id=plugin_id,
        id=action.id,
        label=action.label,
        description=action.description,
        placement=action.placement,
        steward_plugin_id=reference.steward_plugin_id,
        contract_id=reference.contract_id,
        contract_digest=reference.contract_digest,
        _host_command=host_command,
    )
