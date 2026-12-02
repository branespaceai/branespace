"""Guarded process-local evidence issued by the sequential agent worker runtime."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Any, NoReturn

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.windows import WindowsAgentProcess

__all__: tuple[str, ...] = ()

_EVIDENCE_CREATION_GUARD = object()


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerCleanTerminationEvidence:
    exact_pid: int
    worker_generation_id: str
    launch_nonce: str
    provider_id: str
    provider_plugin_id: str
    run_id: str | None
    session_id: str | None
    exit_code: int = 0
    _creation_guard: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._creation_guard is not _EVIDENCE_CREATION_GUARD:
            raise TypeError("sequential agent worker termination evidence is guarded.")

    def __repr__(self) -> str:
        return "<sequential agent worker clean termination evidence>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker termination evidence is process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerTerminationEvidence:
    exact_pid: int
    worker_generation_id: str
    launch_nonce: str
    provider_id: str
    provider_plugin_id: str
    run_id: str | None
    session_id: str | None
    exit_status: int | None
    normal_exit: bool
    forced_termination: bool
    _creation_guard: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._creation_guard is not _EVIDENCE_CREATION_GUARD:
            raise TypeError("sequential agent worker termination evidence is guarded.")

    def __repr__(self) -> str:
        return "<sequential agent worker termination evidence>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker termination evidence is process-local.")


@dataclass(frozen=True, slots=True)
class _AgentRunSequentialWorkerProcessTermination:
    reaped: bool
    exit_status: int | None
    normal_exit: bool
    forced_termination: bool


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerLaunchCleanupEvidence:
    provider_id: str
    provider_plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    runtime_artifact_paths: tuple[str, ...]
    steward_plugin_id: str
    contract_id: str
    contract_digest: str
    execution_profile: str
    facet_id: str
    staged_module_name: str
    handler_name: str
    launch_nonce: str | None
    process_started: bool
    exact_pid: int | None
    cleanup_reaped: bool
    exit_status: int | None
    normal_exit: bool
    forced_termination: bool
    _creation_guard: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._creation_guard is not _EVIDENCE_CREATION_GUARD:
            raise TypeError("sequential agent worker launch cleanup evidence is guarded.")
        if self.process_started:
            if self.exact_pid is None or not self.cleanup_reaped:
                raise ValueError("sequential agent worker launch cleanup was not proven.")
        elif (
            self.exact_pid is not None
            or self.cleanup_reaped
            or self.exit_status is not None
            or self.normal_exit
            or self.forced_termination
        ):
            raise ValueError("sequential agent worker pre-spawn evidence is invalid.")

    def __repr__(self) -> str:
        return "<sequential agent worker launch cleanup evidence>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker launch evidence is process-local.")


def _launch_cleanup_evidence_for(
    *,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    launch_nonce: str | None,
    process: subprocess.Popen[bytes] | WindowsAgentProcess | None,
    termination: _AgentRunSequentialWorkerProcessTermination | None,
) -> _AgentRunSequentialWorkerLaunchCleanupEvidence:
    recipe_values = _launch_recipe_identity_values(recipe)
    if process is None:
        if termination is not None:
            raise ValueError("sequential agent worker pre-spawn cleanup is invalid.")
        return _AgentRunSequentialWorkerLaunchCleanupEvidence(
            **recipe_values,
            launch_nonce=launch_nonce,
            process_started=False,
            exact_pid=None,
            cleanup_reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=False,
            _creation_guard=_EVIDENCE_CREATION_GUARD,
        )
    if (
        type(termination) is not _AgentRunSequentialWorkerProcessTermination
        or not termination.reaped
    ):
        raise ValueError("sequential agent worker launch cleanup was not proven.")
    return _AgentRunSequentialWorkerLaunchCleanupEvidence(
        **recipe_values,
        launch_nonce=launch_nonce,
        process_started=True,
        exact_pid=process.pid,
        cleanup_reaped=True,
        exit_status=termination.exit_status,
        normal_exit=termination.normal_exit,
        forced_termination=termination.forced_termination,
        _creation_guard=_EVIDENCE_CREATION_GUARD,
    )


def _launch_recipe_identity_values(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> dict[str, Any]:
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise TypeError("sequential agent worker launch recipe is malformed.")
    steward_plugin_id, contract_id, contract_digest = recipe.contract_sidecar_identity
    return {
        "provider_id": recipe.provider_id,
        "provider_plugin_id": recipe.provider_plugin_id,
        "activated_manifest_digest": recipe.activated_manifest_digest,
        "runtime_artifact_revision": recipe.runtime_artifact_revision,
        "runtime_artifact_paths": recipe.runtime_artifact_paths,
        "steward_plugin_id": steward_plugin_id,
        "contract_id": contract_id,
        "contract_digest": contract_digest,
        "execution_profile": recipe.execution_profile,
        "facet_id": recipe.facet_id,
        "staged_module_name": recipe.staged_module_name,
        "handler_name": recipe.handler_name,
    }


def _require_launch_cleanup_evidence(
    value: Any,
) -> _AgentRunSequentialWorkerLaunchCleanupEvidence:
    if (
        type(value) is not _AgentRunSequentialWorkerLaunchCleanupEvidence
        or object.__getattribute__(value, "_creation_guard") is not _EVIDENCE_CREATION_GUARD
    ):
        raise TypeError("sequential agent worker launch cleanup evidence is invalid.")
    return value


def _require_agent_run_sequential_worker_launch_cleanup_evidence(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    value: Any,
) -> _AgentRunSequentialWorkerLaunchCleanupEvidence:
    """Return only guarded cleanup evidence bound to this exact launch recipe."""

    evidence = _require_launch_cleanup_evidence(value)
    expected = _launch_recipe_identity_values(recipe)
    if any(
        getattr(evidence, field_name) != expected_value
        for field_name, expected_value in expected.items()
    ):
        raise ValueError("sequential agent worker launch cleanup evidence is invalid.")
    return evidence
