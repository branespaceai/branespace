"""Exact runtime bridge for closed Memory caller evidence branches."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _ProfileScopedCallerEvidence,
    _revalidate_evidence_outer,
    _unavailable,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
)

__all__: tuple[str, ...] = ()


def _caller_activation_for_exact_mounted_runtime(
    *,
    evidence: _ProfileScopedCallerEvidence,
    mounted_runtime: MountedPluginRuntime,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> ActivatedPluginManifestDigest:
    _revalidate_evidence_outer(evidence)
    if evidence.profile == "memory_aware":
        from branespace.app.services.agent_runs.memory_aware.bindings import (
            _AgentRunMemoryAwareOuterPrebinding,
        )

        outer = evidence.outer_prebinding
        if type(outer) is not _AgentRunMemoryAwareOuterPrebinding:
            raise _unavailable()
        return outer._caller_activation_for_exact_mounted_runtime(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=source_roots,
        )
    from branespace.app.services.agent_runs.sequential.memory_outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
    )

    outer = evidence.outer_prebinding
    if type(outer) is not _AgentRunSequentialMemoryOuterPrebinding:
        raise _unavailable()
    return outer._caller_activation_for_exact_mounted_runtime(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=source_roots,
    )
