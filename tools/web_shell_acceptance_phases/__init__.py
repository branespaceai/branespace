"""Fixed repository-owned Web Shell acceptance phase catalog."""

from tools.web_shell_acceptance_phases.contracts import (
    AcceptanceContext,
    PhaseExecutor,
    PhaseImplementation,
    QualificationOutcome,
    WebShellAcceptanceSpec,
)


def __getattr__(name: str) -> tuple[tuple[str, PhaseImplementation], ...]:
    """Load the executable catalog only when the runner explicitly requests it."""

    if name != "PHASE_IMPLEMENTATIONS":
        raise AttributeError(name)
    from tools.web_shell.acceptance.web_shell_acceptance_contract import (
        ROW_IDS,
        WebShellAcceptanceError,
    )
    from tools.web_shell_acceptance_phases.accessibility import run as accessibility_run
    from tools.web_shell_acceptance_phases.artifact_custody import run as artifact_custody_run
    from tools.web_shell_acceptance_phases.compatibility_closeout import (
        run as compatibility_closeout_run,
    )
    from tools.web_shell_acceptance_phases.durable_sessions import run as durable_sessions_run
    from tools.web_shell_acceptance_phases.history_and_attachments import (
        run as history_and_attachments_run,
    )
    from tools.web_shell_acceptance_phases.initial_authority import run as initial_authority_run
    from tools.web_shell_acceptance_phases.live_activity import run as live_activity_run
    from tools.web_shell_acceptance_phases.onboarding import run as onboarding_run
    from tools.web_shell_acceptance_phases.privacy_and_recovery import (
        run as privacy_and_recovery_run,
    )
    from tools.web_shell_acceptance_phases.reattachment import run as reattachment_run
    from tools.web_shell_acceptance_phases.spatial_semantics import run as spatial_semantics_run
    from tools.web_shell_acceptance_phases.static_server_and_proxy import (
        run as static_server_and_proxy_run,
    )
    from tools.web_shell_acceptance_phases.system import run as system_run

    implementations: tuple[tuple[str, PhaseImplementation], ...] = (
        ("artifact_custody", artifact_custody_run),
        ("static_server_and_proxy", static_server_and_proxy_run),
        ("initial_authority", initial_authority_run),
        ("reattachment", reattachment_run),
        ("onboarding", onboarding_run),
        ("system", system_run),
        ("durable_sessions", durable_sessions_run),
        ("history_and_attachments", history_and_attachments_run),
        ("live_activity", live_activity_run),
        ("spatial_semantics", spatial_semantics_run),
        ("accessibility", accessibility_run),
        ("privacy_and_recovery", privacy_and_recovery_run),
        ("compatibility_closeout", compatibility_closeout_run),
    )
    if tuple(phase_id for phase_id, _implementation in implementations) != ROW_IDS:
        raise WebShellAcceptanceError("fixed Web Shell phase inventory changed")
    globals()[name] = implementations
    return implementations


__all__ = (
    "AcceptanceContext",
    "PHASE_IMPLEMENTATIONS",
    "PhaseExecutor",
    "QualificationOutcome",
    "WebShellAcceptanceSpec",
)
