from __future__ import annotations

from branespace.app.services.local_access.shell_authority_handoff import (
    ShellAuthorityHandoffResult,
)
from branespace.surfaces.http.features.local_access.contracts import (
    ShellAuthorityHandoffProjection,
)


class AppShellAuthorityHandoffCommand:
    def __init__(self, *, command: object) -> None:
        self._command = command

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        result = self._command.redeem(handoff_code=handoff_code)
        if not isinstance(result, ShellAuthorityHandoffResult):
            raise TypeError("shell authority handoff command returned an invalid result.")
        return shell_authority_handoff_projection_from_result(result)


def shell_authority_handoff_projection_from_result(
    result: ShellAuthorityHandoffResult,
) -> ShellAuthorityHandoffProjection:
    return ShellAuthorityHandoffProjection(
        result_state=result.result_state,
        result_reason=result.result_reason,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
    )
