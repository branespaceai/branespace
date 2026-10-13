"""Profile-aware, metadata-only inspection dispatch for durable agent Runs.

The discriminator performs one fresh read of the requested Job before choosing
an inspector.  An exact sequential Job/profile pair routes to the sequential
inspector, which owns complete structural validation and its exact null-record
invalid envelope.  Legacy profiles retain their complete metadata validation.
Selection cannot mount a plugin, resolve a provider, or acquire a live owner.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.core.dtos import AgentRunInspectionResult
from branespace.app.services.agents.runs.core.inspection import inspect_agent_run
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SEQUENTIAL_INSPECTION_DEFAULT_PAGE_LIMIT,
    SEQUENTIAL_INSPECTION_MAX_PAGE_LIMIT,
    SequentialAgentRunInspection,
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    parse_agent_run_memory_aware_job_metadata_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_job_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.substrate.events import require_non_empty
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

__all__ = (
    "AgentRunInspectionDispatchReason",
    "AgentRunInspectionProfileKind",
    "ProfileAwareAgentRunInspectionResult",
    "inspect_agent_run_by_profile",
)

_SIGNED_64_MAX = (1 << 63) - 1
_MISSING_JOB_LEGACY_ERRORS = ("job row count must be exactly 1; found 0.",)
_LEGACY_EXECUTION_PROFILES = AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES | frozenset(
    {AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE}
)


class AgentRunInspectionProfileKind(StrEnum):
    """Closed dispatcher outcomes and inspector selections."""

    LEGACY = "legacy"
    SEQUENTIAL = "sequential"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


class AgentRunInspectionDispatchReason(StrEnum):
    """Closed, content-free reasons emitted before inspector selection."""

    DATABASE_MISSING = "database_missing"
    DATABASE_UNAVAILABLE = "database_unavailable"
    DATABASE_INCOMPATIBLE = "database_incompatible"
    JOB_NOT_FOUND = "job_not_found"
    PROFILE_INVALID = "agent_run_profile_invalid"


@dataclass(frozen=True, slots=True, repr=False)
class ProfileAwareAgentRunInspectionResult:
    """Closed union over the existing legacy and ADR-123 inspection DTOs."""

    app_home: Path
    job_id: str
    profile_kind: AgentRunInspectionProfileKind
    execution_profile: str | None
    legacy_inspection: AgentRunInspectionResult | None
    sequential_inspection: SequentialAgentRunInspection | None
    reason_code: AgentRunInspectionDispatchReason | None

    def __post_init__(self) -> None:
        if not isinstance(self.app_home, Path):
            raise TypeError("app_home must be a path.")
        normalized_job_id = require_non_empty("job_id", self.job_id)
        object.__setattr__(self, "job_id", normalized_job_id)
        if type(self.profile_kind) is not AgentRunInspectionProfileKind:
            raise TypeError("profile_kind is invalid.")

        if self.profile_kind is AgentRunInspectionProfileKind.LEGACY:
            legacy_profile_selected = self.execution_profile in _LEGACY_EXECUTION_PROFILES or (
                self.execution_profile is None
                and _is_exact_missing_job_legacy_inspection(self.legacy_inspection)
            )
            valid = (
                legacy_profile_selected
                and type(self.legacy_inspection) is AgentRunInspectionResult
                and self.sequential_inspection is None
                and self.reason_code is None
                and self.legacy_inspection.app_home == self.app_home
                and self.legacy_inspection.job_id == self.job_id
            )
        elif self.profile_kind is AgentRunInspectionProfileKind.SEQUENTIAL:
            sequential_record = (
                None
                if type(self.sequential_inspection) is not SequentialAgentRunInspection
                else self.sequential_inspection.record
            )
            valid = (
                self.execution_profile in AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
                and self.legacy_inspection is None
                and type(self.sequential_inspection) is SequentialAgentRunInspection
                and self.reason_code is None
                and (sequential_record is None or sequential_record.get("job_id") == self.job_id)
            )
        elif self.profile_kind is AgentRunInspectionProfileKind.INVALID:
            valid = (
                self.execution_profile is None
                and self.legacy_inspection is None
                and self.sequential_inspection is None
                and self.reason_code is AgentRunInspectionDispatchReason.PROFILE_INVALID
            )
        else:
            valid = (
                self.profile_kind is AgentRunInspectionProfileKind.UNAVAILABLE
                and self.execution_profile is None
                and self.legacy_inspection is None
                and self.sequential_inspection is None
                and self.reason_code
                in {
                    AgentRunInspectionDispatchReason.DATABASE_MISSING,
                    AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE,
                    AgentRunInspectionDispatchReason.DATABASE_INCOMPATIBLE,
                    AgentRunInspectionDispatchReason.JOB_NOT_FOUND,
                }
            )
        if not valid:
            raise ValueError("profile-aware agent Run inspection result is invalid.")


def inspect_agent_run_by_profile(
    home: Path | None,
    job_id: str,
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None = None,
    after_sequence: int = 0,
    page_limit: int = SEQUENTIAL_INSPECTION_DEFAULT_PAGE_LIMIT,
) -> ProfileAwareAgentRunInspectionResult:
    """Select one metadata-only inspector from one fresh Job discriminator."""

    if storage_provider is None:
        raise TypeError("Agent Run inspection requires selected storage.")
    normalized_job_id = require_non_empty("job_id", job_id)
    _require_paging_bounds(
        after_sequence=after_sequence,
        page_limit=page_limit,
    )
    app_home = resolve_home(home)
    profile, unavailable_reason, history = _read_validated_execution_profile(
        storage_provider=storage_provider,
        expected_history=expected_history,
        job_id=normalized_job_id,
    )
    if unavailable_reason is AgentRunInspectionDispatchReason.JOB_NOT_FOUND:
        legacy = inspect_agent_run(
            app_home,
            normalized_job_id,
            storage_provider=storage_provider,
            expected_history=history,
        )
        if not _is_exact_missing_job_legacy_inspection(legacy):
            # A second-read mismatch means the missing-Job premise changed or
            # became unreadable.  Never expose a newly appeared sequential root
            # through the legacy projection chosen from the earlier snapshot.
            return _dispatch_failure(
                app_home=app_home,
                job_id=normalized_job_id,
                reason=AgentRunInspectionDispatchReason.PROFILE_INVALID,
            )
        return ProfileAwareAgentRunInspectionResult(
            app_home=app_home,
            job_id=normalized_job_id,
            profile_kind=AgentRunInspectionProfileKind.LEGACY,
            execution_profile=None,
            legacy_inspection=legacy,
            sequential_inspection=None,
            reason_code=None,
        )
    if unavailable_reason is not None:
        return _dispatch_failure(
            app_home=app_home,
            job_id=normalized_job_id,
            reason=unavailable_reason,
        )
    if profile is None:
        return _dispatch_failure(
            app_home=app_home,
            job_id=normalized_job_id,
            reason=AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )
    if profile in _LEGACY_EXECUTION_PROFILES:
        return ProfileAwareAgentRunInspectionResult(
            app_home=app_home,
            job_id=normalized_job_id,
            profile_kind=AgentRunInspectionProfileKind.LEGACY,
            execution_profile=profile,
            legacy_inspection=inspect_agent_run(
                app_home,
                normalized_job_id,
                storage_provider=storage_provider,
                expected_history=history,
            ),
            sequential_inspection=None,
            reason_code=None,
        )
    if not _is_canonical_uuid(normalized_job_id):
        return _dispatch_failure(
            app_home=app_home,
            job_id=normalized_job_id,
            reason=AgentRunInspectionDispatchReason.PROFILE_INVALID,
        )

    sequential = SequentialAgentRunInspector(
        SelectedSequentialInspectionReader(
            storage_provider=storage_provider, expected_history=history
        )
    ).inspect(
        job_id=normalized_job_id,
        after_sequence=after_sequence,
        page_limit=page_limit,
    )
    return ProfileAwareAgentRunInspectionResult(
        app_home=app_home,
        job_id=normalized_job_id,
        profile_kind=AgentRunInspectionProfileKind.SEQUENTIAL,
        execution_profile=profile,
        legacy_inspection=None,
        sequential_inspection=sequential,
        reason_code=None,
    )


def _read_validated_execution_profile(
    *,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    job_id: str,
) -> tuple[str | None, AgentRunInspectionDispatchReason | None, CoreHistoryAdmission | None]:
    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(expected_history)
            job = storage.runtime.get_job(job_id)
            storage.history.require_current(history)
    except Exception:
        return None, AgentRunInspectionDispatchReason.DATABASE_UNAVAILABLE, None
    if job is None:
        return None, AgentRunInspectionDispatchReason.JOB_NOT_FOUND, history
    if job.job_type != AGENT_RUN_JOB_TYPE:
        return None, None, history

    profile = job.payload.get("execution_profile")
    if not isinstance(profile, str):
        return None, None, history
    if profile in AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES:
        # The exact Job/profile pair is the routing discriminator.  The
        # sequential inspector owns validation of every remaining root fact so
        # corruption becomes its exact invalid/structural_invalid null record.
        return profile, None, history

    try:
        if profile in AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES:
            parse_agent_run_job_metadata_payload(job.payload)
        elif profile == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE:
            parse_agent_run_memory_aware_job_metadata_payload(job.payload)
        else:
            return None, None, history
    except Exception:
        return None, None, history
    return profile, None, history


def _require_paging_bounds(*, after_sequence: int, page_limit: int) -> None:
    if type(after_sequence) is not int or after_sequence < 0 or after_sequence > _SIGNED_64_MAX:
        raise ValueError("after_sequence must be a nonnegative signed-64-bit integer.")
    if (
        type(page_limit) is not int
        or page_limit < 1
        or page_limit > SEQUENTIAL_INSPECTION_MAX_PAGE_LIMIT
    ):
        raise ValueError("page_limit must be between 1 and 256.")


def _is_canonical_uuid(value: str) -> bool:
    try:
        parsed = UUID(value)
    except AttributeError, ValueError:
        return False
    return str(parsed) == value and parsed.variant == RFC_4122


def _is_exact_missing_job_legacy_inspection(value: object) -> bool:
    if type(value) is not AgentRunInspectionResult:
        return False
    nullable_fields = (
        value.agent_run_invocation_id,
        value.run_id,
        value.move_id,
        value.child_model_invocation_id,
        value.job_state,
        value.run_state,
        value.move_state,
        value.relation_id,
        value.outer_trace_event_id,
        value.failure_closure_event_id,
    )
    return (
        value.inspection_state == "invalid"
        and value.inspection_reason == AGENT_RUN_LIFECYCLE_INVALID_REASON
        and value.errors == _MISSING_JOB_LEGACY_ERRORS
        and all(item is None for item in nullable_fields)
    )


def _dispatch_failure(
    *,
    app_home: Path,
    job_id: str,
    reason: AgentRunInspectionDispatchReason,
) -> ProfileAwareAgentRunInspectionResult:
    kind = (
        AgentRunInspectionProfileKind.INVALID
        if reason is AgentRunInspectionDispatchReason.PROFILE_INVALID
        else AgentRunInspectionProfileKind.UNAVAILABLE
    )
    return ProfileAwareAgentRunInspectionResult(
        app_home=app_home,
        job_id=job_id,
        profile_kind=kind,
        execution_profile=None,
        legacy_inspection=None,
        sequential_inspection=None,
        reason_code=reason,
    )
