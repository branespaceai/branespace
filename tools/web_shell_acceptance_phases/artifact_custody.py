"""Exact offline A/B Web Shell build and selected-artifact custody phase."""

from __future__ import annotations

from collections.abc import Mapping

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.contracts import AcceptanceContext, phase_evidence


def run(context: AcceptanceContext) -> Mapping[str, object]:
    """Build twice offline, require byte equality, and retain dependency custody."""

    if context.installed_python is None:
        raise WebShellAcceptanceError("fresh installed Core custody is unavailable")
    workspace = context.artifact_workspace
    if workspace is None:
        raise WebShellAcceptanceError("Web Shell artifact workspace is unavailable")
    return phase_evidence("artifact_custody", workspace.qualify())


__all__ = ("run",)
