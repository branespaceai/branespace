"""Closed display projections for an exact live function-tool grant review."""

from __future__ import annotations

from dataclasses import dataclass

from .function_tool_contracts import FunctionToolGrantKeyProjection


@dataclass(frozen=True, slots=True)
class FunctionToolGrantRequirementProjection:
    requirement_id: str
    role: str
    grant: FunctionToolGrantKeyProjection
    grant_status: str
    grant_revision: int | None
    tool_binding_id: str | None
    destination: str
    effect_class: str
    data_egress_class: str
    operation_approval_class: str | None
    revocation_scope: str
    authentication_class: str | None


@dataclass(frozen=True, slots=True)
class FunctionToolGrantReviewProjection:
    grant_requirements_snapshot_id: str
    preset_id: str
    preset_revision: str
    binding_digest: str
    requirements: tuple[FunctionToolGrantRequirementProjection, ...]
    expires_in_seconds: int
    presenter_session_id: str
    computer_selection_id: str
    computer_resource_reference: str
    computer_display_label: str
    computer_allowance: int
    delegation_lifetime_seconds: int
    predicate_count: int
    computer_approval_class: str


@dataclass(frozen=True, slots=True)
class FunctionToolAccessStatusProjection:
    preset_id: str
    preset_revision: str
    presenter_session_id: str
    computer_allowance: int
    delegation_lifetime_seconds: int
    pending_permissions: int


@dataclass(frozen=True, slots=True)
class FunctionToolGrantMutationProjection:
    preset_id: str
    preset_revision: str
    operation: str
    duplicate: bool
