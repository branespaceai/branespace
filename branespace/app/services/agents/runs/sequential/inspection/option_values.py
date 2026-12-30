"""Closed, safe values for the ADR-123 sequential composition projection."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any
from uuid import RFC_4122, UUID

from branespace.app.services.memory.operation_contracts.dtos import MemoryScopeProfile
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    ModelAdvice,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    revalidate_computer_selection_id,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID = "agent.run.sequential.composition_options.v2"
SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION = 2
SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS = MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES = 256
SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON = (
    "sequential agent Run composition options unavailable."
)

_IDENTIFIER_MAX_BYTES = 255


class SequentialRunCompositionOptionsState(StrEnum):
    READY = "ready"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class SequentialRunMemoryScopeCandidate:
    """One caller-known opaque scope paired with exact Memory provider ids."""

    memory_recall_provider_id: str
    memory_observe_provider_id: str
    memory_scope_id: str

    def __post_init__(self) -> None:
        for field_name in ("memory_recall_provider_id", "memory_observe_provider_id"):
            object.__setattr__(
                self,
                field_name,
                _identifier(object.__getattribute__(self, field_name)),
            )
        try:
            memory_scope_id = MemoryScopeProfile(self.memory_scope_id).memory_scope_id
        except Exception:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON) from None
        object.__setattr__(self, "memory_scope_id", memory_scope_id)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunModelCompositionOption:
    model_provider_id: str
    model_id: str
    model_provider_class: str
    model_data_egress_class: str
    supports_image_input: bool | None = None
    model_advice: ModelAdvice | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.supports_image_input is not None and type(self.supports_image_input) is not bool:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        if self.model_advice is not None:
            if (
                type(self.model_advice) is not ModelAdvice
                or self.model_provider_class != "local_runtime"
                or self.model_data_egress_class != "local_process"
            ):
                raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
            object.__setattr__(self, "model_advice", replace(self.model_advice))
        for field_name in (
            "model_provider_id",
            "model_id",
            "model_provider_class",
            "model_data_egress_class",
        ):
            object.__setattr__(
                self,
                field_name,
                _identifier(object.__getattribute__(self, field_name)),
            )

    @property
    def payload(self) -> Any:
        return freeze_json_like(
            {
                "model_provider_id": self.model_provider_id,
                "model_id": self.model_id,
                "model_provider_class": self.model_provider_class,
                "model_data_egress_class": self.model_data_egress_class,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunMemoryBoundCompositionOption:
    memory_recall_provider_id: str
    memory_observe_provider_id: str
    memory_plugin_id: str
    memory_scope_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "memory_recall_provider_id",
            "memory_observe_provider_id",
            "memory_plugin_id",
        ):
            object.__setattr__(
                self,
                field_name,
                _identifier(object.__getattribute__(self, field_name)),
            )
        try:
            memory_scope_id = MemoryScopeProfile(self.memory_scope_id).memory_scope_id
        except Exception:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON) from None
        object.__setattr__(self, "memory_scope_id", memory_scope_id)

    @property
    def payload(self) -> Any:
        return freeze_json_like(
            {
                "memory_recall_provider_id": self.memory_recall_provider_id,
                "memory_observe_provider_id": self.memory_observe_provider_id,
                "memory_plugin_id": self.memory_plugin_id,
                "memory_scope_id": self.memory_scope_id,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunComputerCompositionOption:
    computer_selection_id: ComputerSelectionId
    resource_reference: str
    descriptor: ComputerResourceDescriptor

    def __post_init__(self) -> None:
        try:
            selection_id = revalidate_computer_selection_id(self.computer_selection_id)
            reference = _canonical_uuid(self.resource_reference)
            descriptor = revalidate_computer_resource_descriptor(self.descriptor)
        except Exception:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON) from None
        if descriptor.resource_reference != reference:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        object.__setattr__(self, "computer_selection_id", selection_id)
        object.__setattr__(self, "resource_reference", reference)
        object.__setattr__(self, "descriptor", descriptor)

    @property
    def payload(self) -> Any:
        return freeze_json_like(
            {
                "computer_selection_id": self.computer_selection_id.value,
                "resource_reference": self.resource_reference,
                "descriptor": self.descriptor.payload,
            }
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunCompositionOptions:
    schema_id: str
    schema_version: int
    execution_profile: str
    host_generation_id: str
    agent_provider_id: str
    model_options: tuple[SequentialRunModelCompositionOption, ...]
    memory_disabled_available: bool
    memory_bound_options: tuple[SequentialRunMemoryBoundCompositionOption, ...]
    computer_options: tuple[SequentialRunComputerCompositionOption, ...]

    def __post_init__(self) -> None:
        if (
            self.schema_id != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION
            or self.execution_profile != AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
            or self.memory_disabled_available is not True
        ):
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        object.__setattr__(
            self,
            "host_generation_id",
            _canonical_uuid(self.host_generation_id),
        )
        object.__setattr__(
            self,
            "agent_provider_id",
            _identifier(self.agent_provider_id),
        )
        _validate_option_tuple(
            self.model_options,
            option_type=SequentialRunModelCompositionOption,
            maximum=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS,
            snapshot=lambda option: SequentialRunModelCompositionOption(
                model_provider_id=object.__getattribute__(option, "model_provider_id"),
                model_id=object.__getattribute__(option, "model_id"),
                model_provider_class=object.__getattribute__(option, "model_provider_class"),
                model_data_egress_class=object.__getattribute__(option, "model_data_egress_class"),
                supports_image_input=object.__getattribute__(option, "supports_image_input"),
                model_advice=object.__getattribute__(option, "model_advice"),
            ),
            identity=lambda option: (option.model_provider_id, option.model_id),
        )
        _validate_option_tuple(
            self.memory_bound_options,
            option_type=SequentialRunMemoryBoundCompositionOption,
            maximum=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES,
            snapshot=lambda option: SequentialRunMemoryBoundCompositionOption(
                memory_recall_provider_id=object.__getattribute__(
                    option, "memory_recall_provider_id"
                ),
                memory_observe_provider_id=object.__getattribute__(
                    option, "memory_observe_provider_id"
                ),
                memory_plugin_id=object.__getattribute__(option, "memory_plugin_id"),
                memory_scope_id=object.__getattribute__(option, "memory_scope_id"),
            ),
            identity=lambda option: (
                option.memory_recall_provider_id,
                option.memory_observe_provider_id,
                option.memory_scope_id,
            ),
        )
        _validate_option_tuple(
            self.computer_options,
            option_type=SequentialRunComputerCompositionOption,
            maximum=COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
            snapshot=lambda option: SequentialRunComputerCompositionOption(
                computer_selection_id=object.__getattribute__(
                    option,
                    "computer_selection_id",
                ),
                resource_reference=object.__getattribute__(option, "resource_reference"),
                descriptor=object.__getattribute__(option, "descriptor"),
            ),
            identity=lambda option: (option.computer_selection_id.value,),
        )

    @property
    def payload(self) -> Any:
        return freeze_json_like(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "execution_profile": self.execution_profile,
                "host_generation_id": self.host_generation_id,
                "agent_provider_id": self.agent_provider_id,
                "model_options": [option.payload for option in self.model_options],
                "memory_disabled_available": self.memory_disabled_available,
                "memory_bound_options": [option.payload for option in self.memory_bound_options],
                "computer_options": [option.payload for option in self.computer_options],
            }
        )

    def __repr__(self) -> str:
        return "<sequential Run composition options>"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunCompositionOptionsResult:
    state: SequentialRunCompositionOptionsState
    reason: str | None
    options: SequentialRunCompositionOptions | None

    def __post_init__(self) -> None:
        if type(self.state) is not SequentialRunCompositionOptionsState:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        if self.state is SequentialRunCompositionOptionsState.READY:
            if self.reason is not None or type(self.options) is not SequentialRunCompositionOptions:
                raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        elif (
            self.reason != SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON
            or self.options is not None
        ):
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return f"<sequential Run composition options result state={self.state.value}>"


def _memory_candidate_snapshot(
    value: object,
) -> tuple[SequentialRunMemoryScopeCandidate, ...]:
    if (
        type(value) is not tuple
        or len(value) > SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    candidates: list[SequentialRunMemoryScopeCandidate] = []
    identities: set[tuple[str, str, str]] = set()
    for candidate in value:
        if type(candidate) is not SequentialRunMemoryScopeCandidate:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        exact = SequentialRunMemoryScopeCandidate(
            memory_recall_provider_id=object.__getattribute__(
                candidate, "memory_recall_provider_id"
            ),
            memory_observe_provider_id=object.__getattribute__(
                candidate, "memory_observe_provider_id"
            ),
            memory_scope_id=object.__getattribute__(candidate, "memory_scope_id"),
        )
        if candidate != exact:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        identity = (
            exact.memory_recall_provider_id,
            exact.memory_observe_provider_id,
            exact.memory_scope_id,
        )
        if identity in identities:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        identities.add(identity)
        candidates.append(exact)
    return tuple(candidates)


def _validate_option_tuple(
    value: object,
    *,
    option_type: type,
    maximum: int,
    snapshot: Callable[[Any], Any],
    identity: Callable[[Any], tuple[str, ...]],
) -> None:
    if (
        type(value) is not tuple
        or len(value) > maximum
        or any(type(option) is not option_type for option in value)
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    snapshots = tuple(snapshot(option) for option in value)
    if any(
        snapshot_value != option for snapshot_value, option in zip(snapshots, value, strict=True)
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    identities = tuple(identity(option) for option in snapshots)
    if len(identities) != len(set(identities)) or tuple(sorted(identities)) != identities:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)


def _identifier(value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\x00" in value:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON) from None
    if not 1 <= len(encoded) <= _IDENTIFIER_MAX_BYTES:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return value


def _canonical_uuid(value: object) -> str:
    if type(value) is not str:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON) from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return value


def _unavailable_result() -> SequentialRunCompositionOptionsResult:
    return SequentialRunCompositionOptionsResult(
        state=SequentialRunCompositionOptionsState.UNAVAILABLE,
        reason=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
        options=None,
    )


__all__ = (
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON",
    "SequentialRunCompositionOptions",
    "SequentialRunCompositionOptionsResult",
    "SequentialRunCompositionOptionsState",
    "SequentialRunComputerCompositionOption",
    "SequentialRunMemoryBoundCompositionOption",
    "SequentialRunMemoryScopeCandidate",
    "SequentialRunModelCompositionOption",
)
