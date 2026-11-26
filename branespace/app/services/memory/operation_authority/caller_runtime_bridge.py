"""Exact runtime bridge for closed Memory caller evidence branches."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _ProfileScopedCallerEvidence,
    _require_evidence_outer,
    _unavailable,
)

__all__: tuple[str, ...] = ()


def _caller_activation_for_exact_mounted_runtime(
    *,
    evidence: _ProfileScopedCallerEvidence,
    mounted_runtime: MountedPluginRuntime,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime_observation=None,
) -> ActivatedPluginManifestDigest:
    # Dispatch only to an exact admitted owner; its bridge already performs
    # fresh currentness between the host/generation custody checks.
    outer = _require_evidence_outer(evidence)
    activation = outer._caller_activation_for_exact_mounted_runtime(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=source_roots,
        **(
            {"runtime_observation": runtime_observation} if evidence.profile == "sequential" else {}
        ),
    )
    if _require_evidence_outer(evidence) is not outer:
        raise _unavailable()
    return activation
