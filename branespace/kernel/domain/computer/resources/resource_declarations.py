from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import (
    PurePosixPath,
    PureWindowsPath,
)
from typing import Any

from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    _limits_value,
    _require_limits_platform,
    _snapshot_limits,
    parse_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    _AFFORDANCE_FIELDS,
    _DECLARATION_FIELDS,
    _SHELL_PROFILE_FIELDS,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES,
    COMPUTER_RESOURCE_MAX_SHELL_PROFILES,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    ComputerResourceBindingValidationError,
    _closed_object,
    _require_absolute_executable,
    _require_array,
    _require_array_maximum,
    _require_bounded_text,
    _require_executable_text,
    _require_identifier,
    _require_literal,
    _require_opaque_revision,
    _require_platform_family,
    _require_platform_field,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceShellProfile:
    shell_profile_id: str
    executable: str
    executable_revision: str
    dialect_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "shell_profile_id",
            _require_identifier("shell_profile_id", self.shell_profile_id),
        )
        object.__setattr__(
            self,
            "executable",
            _require_executable_text(self.executable),
        )
        if not (
            PurePosixPath(self.executable).is_absolute()
            or PureWindowsPath(self.executable).is_absolute()
        ):
            raise ComputerResourceBindingValidationError(
                "shell profile executable must be an absolute POSIX or Windows path."
            )
        object.__setattr__(
            self,
            "executable_revision",
            _require_opaque_revision("executable_revision", self.executable_revision),
        )
        object.__setattr__(
            self,
            "dialect_id",
            _require_identifier("dialect_id", self.dialect_id),
        )

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        platform_family: str,
    ) -> ComputerResourceShellProfile:
        return parse_computer_resource_shell_profile(
            value,
            platform_family=platform_family,
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_shell_profile_value(self))

    def __repr__(self) -> str:
        return "<Computer resource shell profile>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceAffordances:
    filesystem: str
    network: str
    persistence: str
    stdin: str
    pty: str
    streaming: str
    background: str
    descendant_lifetime: str

    def __post_init__(self) -> None:
        expected = (
            ("filesystem", self.filesystem, "ambient"),
            ("network", self.network, "ambient"),
            ("persistence", self.persistence, "ambient"),
            ("stdin", self.stdin, "eof"),
            ("pty", self.pty, "unsupported"),
            ("streaming", self.streaming, "buffered"),
            ("background", self.background, "unsupported"),
            ("descendant_lifetime", self.descendant_lifetime, "unmanaged"),
        )
        for field_name, value, literal in expected:
            _require_literal(field_name, value, literal)

    @classmethod
    def from_payload(cls, value: Any) -> ComputerResourceAffordances:
        return parse_computer_resource_affordances(value)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_affordances_value(self))

    def __repr__(self) -> str:
        return "<Computer resource affordances>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceDescriptorDeclaration:
    """Provider-authored declaration for one logical selectable resource.

    ``provider_resource_id`` is private provider identity, not display data or
    authority. A conforming provider must return the same value for the same
    logical selectable resource across resolver calls, mounted generations,
    process restarts, and provider artifact upgrades, and must use a different
    value when that logical identity changes. ``provider_principal_revision``
    remains a separate generation-local drift sentinel.
    """

    schema_id: str
    provider_resource_id: str
    provider_principal_revision: str
    display_label: str
    target_kind: str
    platform_family: str
    platform_release: str
    platform_build: str
    architecture: str
    shell_profiles: tuple[ComputerResourceShellProfile, ...]
    principal_class: str
    trust_class: str
    containment: str
    affordances: ComputerResourceAffordances
    limits: ComputerExecutionLimits

    def __post_init__(self) -> None:
        _validate_declaration_scalars(self)
        object.__setattr__(
            self,
            "shell_profiles",
            _snapshot_shell_profiles(self.shell_profiles, platform_family=self.platform_family),
        )
        object.__setattr__(self, "affordances", _snapshot_affordances(self.affordances))
        object.__setattr__(
            self,
            "limits",
            _snapshot_limits(self.limits, platform_family=self.platform_family),
        )

    @classmethod
    def from_payload(cls, value: Any) -> ComputerResourceDescriptorDeclaration:
        return parse_computer_resource_descriptor_declaration(value)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_declaration_value(self))

    def __repr__(self) -> str:
        return "<Computer resource descriptor declaration>"


def parse_computer_resource_shell_profile(
    value: Any,
    *,
    platform_family: str,
) -> ComputerResourceShellProfile:
    platform = _require_platform_family(platform_family)
    payload = _closed_object(value, _SHELL_PROFILE_FIELDS, "shell profile")
    profile = ComputerResourceShellProfile(
        shell_profile_id=payload["shell_profile_id"],
        executable=payload["executable"],
        executable_revision=payload["executable_revision"],
        dialect_id=payload["dialect_id"],
    )
    _require_absolute_executable(profile.executable, platform_family=platform)
    return profile


def parse_computer_resource_affordances(value: Any) -> ComputerResourceAffordances:
    payload = _closed_object(value, _AFFORDANCE_FIELDS, "computer resource affordances")
    return ComputerResourceAffordances(
        filesystem=payload["filesystem"],
        network=payload["network"],
        persistence=payload["persistence"],
        stdin=payload["stdin"],
        pty=payload["pty"],
        streaming=payload["streaming"],
        background=payload["background"],
        descendant_lifetime=payload["descendant_lifetime"],
    )


def parse_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    payload = _closed_object(value, _DECLARATION_FIELDS, "resource declaration")
    platform_family = _require_platform_family(payload["platform_family"])
    shell_values = _require_array(payload["shell_profiles"], "shell_profiles")
    _require_array_maximum(
        shell_values,
        "shell_profiles",
        maximum=COMPUTER_RESOURCE_MAX_SHELL_PROFILES,
    )
    return ComputerResourceDescriptorDeclaration(
        schema_id=payload["schema_id"],
        provider_resource_id=payload["provider_resource_id"],
        provider_principal_revision=payload["provider_principal_revision"],
        display_label=payload["display_label"],
        target_kind=payload["target_kind"],
        platform_family=platform_family,
        platform_release=payload["platform_release"],
        platform_build=payload["platform_build"],
        architecture=payload["architecture"],
        shell_profiles=tuple(
            parse_computer_resource_shell_profile(item, platform_family=platform_family)
            for item in shell_values
        ),
        principal_class=payload["principal_class"],
        trust_class=payload["trust_class"],
        containment=payload["containment"],
        affordances=parse_computer_resource_affordances(payload["affordances"]),
        limits=parse_computer_execution_limits(
            payload["limits"],
            platform_family=platform_family,
        ),
    )


def revalidate_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    if type(value) is not ComputerResourceDescriptorDeclaration:
        raise ComputerResourceBindingValidationError(
            "resource declaration must be a ComputerResourceDescriptorDeclaration."
        )
    snapshot = parse_computer_resource_descriptor_declaration(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("resource declaration is invalid.")
    return value


def _snapshot_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    if type(value) is not ComputerResourceDescriptorDeclaration:
        raise ComputerResourceBindingValidationError(
            "resource declaration must be a ComputerResourceDescriptorDeclaration."
        )
    try:
        return parse_computer_resource_descriptor_declaration(value.payload)
    except ComputerResourceBindingValidationError:
        raise
    except Exception:
        raise ComputerResourceBindingValidationError(
            "resource declaration could not be snapshotted."
        ) from None


def _validate_declaration_scalars(
    declaration: ComputerResourceDescriptorDeclaration,
) -> None:
    _require_literal(
        "schema_id",
        declaration.schema_id,
        COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    )
    _require_identifier("provider_resource_id", declaration.provider_resource_id)
    _require_opaque_revision(
        "provider_principal_revision",
        declaration.provider_principal_revision,
    )
    _require_bounded_text(
        "display_label",
        declaration.display_label,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES,
        empty=False,
    )
    _require_literal(
        "target_kind",
        declaration.target_kind,
        COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    )
    platform = _require_platform_family(declaration.platform_family)
    _require_platform_field("platform_release", declaration.platform_release, empty=False)
    _require_platform_field("platform_build", declaration.platform_build, empty=True)
    _require_platform_field("architecture", declaration.architecture, empty=False)
    _require_literal(
        "principal_class",
        declaration.principal_class,
        COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    )
    _require_literal(
        "trust_class",
        declaration.trust_class,
        COMPUTER_RESOURCE_TRUSTED_HOST,
    )
    _require_literal(
        "containment",
        declaration.containment,
        COMPUTER_RESOURCE_CONTAINMENT_NONE,
    )
    if type(declaration.shell_profiles) is not tuple:
        raise ComputerResourceBindingValidationError("shell_profiles must be an immutable tuple.")
    if type(declaration.affordances) is not ComputerResourceAffordances:
        raise ComputerResourceBindingValidationError(
            "affordances must be ComputerResourceAffordances."
        )
    if type(declaration.limits) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    _require_limits_platform(declaration.limits, platform)


def _snapshot_shell_profiles(
    value: Any,
    *,
    platform_family: str,
) -> tuple[ComputerResourceShellProfile, ...]:
    if type(value) is not tuple:
        raise ComputerResourceBindingValidationError("shell_profiles must be an immutable tuple.")
    if len(value) > COMPUTER_RESOURCE_MAX_SHELL_PROFILES:
        raise ComputerResourceBindingValidationError(
            f"shell_profiles must contain at most {COMPUTER_RESOURCE_MAX_SHELL_PROFILES} items."
        )
    profiles: list[ComputerResourceShellProfile] = []
    profile_ids: set[str] = set()
    for item in value:
        if type(item) is not ComputerResourceShellProfile:
            raise ComputerResourceBindingValidationError(
                "shell_profiles must contain ComputerResourceShellProfile values."
            )
        profile = parse_computer_resource_shell_profile(
            item.payload,
            platform_family=platform_family,
        )
        if profile.shell_profile_id in profile_ids:
            raise ComputerResourceBindingValidationError(
                "shell_profiles must not repeat shell_profile_id."
            )
        profile_ids.add(profile.shell_profile_id)
        profiles.append(profile)
    return tuple(profiles)


def _snapshot_affordances(value: Any) -> ComputerResourceAffordances:
    if type(value) is not ComputerResourceAffordances:
        raise ComputerResourceBindingValidationError(
            "affordances must be ComputerResourceAffordances."
        )
    return parse_computer_resource_affordances(value.payload)


def _shell_profile_value(profile: ComputerResourceShellProfile) -> dict[str, Any]:
    return {
        "shell_profile_id": profile.shell_profile_id,
        "executable": profile.executable,
        "executable_revision": profile.executable_revision,
        "dialect_id": profile.dialect_id,
    }


def _affordances_value(affordances: ComputerResourceAffordances) -> dict[str, Any]:
    return {
        "filesystem": affordances.filesystem,
        "network": affordances.network,
        "persistence": affordances.persistence,
        "stdin": affordances.stdin,
        "pty": affordances.pty,
        "streaming": affordances.streaming,
        "background": affordances.background,
        "descendant_lifetime": affordances.descendant_lifetime,
    }


def _declaration_value(
    declaration: ComputerResourceDescriptorDeclaration,
) -> dict[str, Any]:
    return {
        "schema_id": declaration.schema_id,
        "provider_resource_id": declaration.provider_resource_id,
        "provider_principal_revision": declaration.provider_principal_revision,
        "display_label": declaration.display_label,
        "target_kind": declaration.target_kind,
        "platform_family": declaration.platform_family,
        "platform_release": declaration.platform_release,
        "platform_build": declaration.platform_build,
        "architecture": declaration.architecture,
        "shell_profiles": [_shell_profile_value(profile) for profile in declaration.shell_profiles],
        "principal_class": declaration.principal_class,
        "trust_class": declaration.trust_class,
        "containment": declaration.containment,
        "affordances": _affordances_value(declaration.affordances),
        "limits": _limits_value(declaration.limits),
    }
