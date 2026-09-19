"""Bounded process-local handoff for generated conversation artifacts."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import NoReturn
from uuid import UUID

from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)

_MAX_PENDING_HANDOFFS = 64


@dataclass(slots=True, repr=False)
class _PendingGeneratedArtifacts:
    state: str = "expected"
    job_id: str | None = None
    run_id: str | None = None
    artifacts: AgentRunNativeImageArtifactDrafts = field(
        default_factory=AgentRunNativeImageArtifactDrafts,
        repr=False,
    )
    operation_workspace: AgentSessionOperationWorkspace | None = field(
        default=None,
        repr=False,
    )


class SequentialGeneratedArtifactHandoff:
    """One-use rendezvous between strict Run readback and conversation publication."""

    __slots__ = ("_lock", "_pending")

    def __init__(self) -> None:
        self._lock = Lock()
        self._pending: dict[str, _PendingGeneratedArtifacts] = {}

    def expect(
        self,
        *,
        invocation_id: str,
        operation_workspace: AgentSessionOperationWorkspace | None = None,
    ) -> None:
        exact_invocation_id = _canonical_uuid("invocation_id", invocation_id)
        if (
            operation_workspace is not None
            and type(operation_workspace) is not AgentSessionOperationWorkspace
        ):
            raise TypeError("generated artifact handoff workspace is invalid.")
        with self._lock:
            if exact_invocation_id in self._pending or len(self._pending) >= _MAX_PENDING_HANDOFFS:
                raise RuntimeError("generated artifact handoff is unavailable.")
            self._pending[exact_invocation_id] = _PendingGeneratedArtifacts(
                operation_workspace=operation_workspace,
            )

    def expected_operation_workspace(
        self,
        *,
        invocation_id: str,
    ) -> AgentSessionOperationWorkspace | None:
        """Return exact conversation workspace custody without consuming the handoff."""

        exact_invocation_id = _canonical_uuid("invocation_id", invocation_id)
        with self._lock:
            pending = self._pending.get(exact_invocation_id)
            if pending is None or pending.state != "expected":
                return None
            return pending.operation_workspace

    def publish_proven_success(
        self,
        *,
        invocation_id: str,
        job_id: str,
        run_id: str,
        artifacts: AgentRunNativeImageArtifactDrafts,
    ) -> bool:
        """Deposit bytes only for a registered conversation Run."""

        exact_invocation_id = _canonical_uuid("invocation_id", invocation_id)
        exact_job_id = _canonical_uuid("job_id", job_id)
        exact_run_id = _canonical_uuid("run_id", run_id)
        with self._lock:
            pending = self._pending.get(exact_invocation_id)
            if pending is None:
                return False
            if pending.state != "expected":
                self._pending.pop(exact_invocation_id, None)
                raise RuntimeError("generated artifact handoff is unavailable.")
            try:
                if type(artifacts) is not AgentRunNativeImageArtifactDrafts:
                    raise TypeError("generated artifact handoff provenance is invalid.")
                validated = AgentRunNativeImageArtifactDrafts(artifacts)
            except Exception:
                self._pending.pop(exact_invocation_id, None)
                raise
            pending.state = "published"
            pending.job_id = exact_job_id
            pending.run_id = exact_run_id
            pending.artifacts = validated
            return True

    def claim_proven_success(
        self,
        *,
        invocation_id: str,
        job_id: str,
        run_id: str,
    ) -> AgentRunNativeImageArtifactDrafts:
        exact_invocation_id = _canonical_uuid("invocation_id", invocation_id)
        exact_job_id = _canonical_uuid("job_id", job_id)
        exact_run_id = _canonical_uuid("run_id", run_id)
        with self._lock:
            pending = self._pending.pop(exact_invocation_id, None)
            if (
                pending is None
                or pending.state != "published"
                or pending.job_id != exact_job_id
                or pending.run_id != exact_run_id
            ):
                raise RuntimeError("generated artifact handoff is unavailable.")
            artifacts = pending.artifacts
            pending.artifacts = AgentRunNativeImageArtifactDrafts()
            pending.operation_workspace = None
            return artifacts

    def abandon(self, *, invocation_id: str) -> None:
        exact_invocation_id = _canonical_uuid("invocation_id", invocation_id)
        with self._lock:
            pending = self._pending.pop(exact_invocation_id, None)
            if pending is not None:
                pending.artifacts = AgentRunNativeImageArtifactDrafts()
                pending.operation_workspace = None

    def __repr__(self) -> str:
        return "<SequentialGeneratedArtifactHandoff content=redacted>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("generated artifact handoffs are nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("generated artifact handoffs are nonserializable.")


def _canonical_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is invalid.")
    try:
        parsed = UUID(value)
    except ValueError, AttributeError, TypeError:
        raise ValueError(f"{field_name} is invalid.") from None
    canonical = str(parsed)
    if value != canonical:
        raise ValueError(f"{field_name} is invalid.")
    return canonical


__all__ = ("SequentialGeneratedArtifactHandoff",)
