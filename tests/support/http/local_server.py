from __future__ import annotations

from dataclasses import replace
from typing import Any

from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)


def create_server_app_with_local_secret(**kwargs: Any) -> Any:
    app = create_server_app(**kwargs)
    app.state.services = replace(
        app.state.services,
        local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope=f"app_home:{kwargs['app_home']}",
        ),
    )
    return app


def create_permission_inspection_app(*, app_home, plugin_source_roots=()):
    """Exercise real read surfaces even when normal Core startup is unavailable."""
    from branespace.app.server.features.governance.capabilities.composition import (
        AppCapabilityInvocationPreflightReader,
        AppLocalHttpCapabilityInvocationPreflightReader,
    )
    from branespace.app.server.features.governance.permissions.composition import (
        AppPermissionDecisionReader,
        AppPermissionGrantAuditReader,
        AppPermissionGrantReader,
        AppPermissionPromptabilityReader,
    )
    from branespace.kernel.domain.substrate.status import KernelStatus
    from branespace.surfaces.http.application.asgi import create_asgi_app
    from branespace.surfaces.http.application.services import HttpServices
    from tests.support.http.fakes import StaticStatusService
    from tests.support.substrate.home import sqlite_storage_provider

    runtime_inputs = dict(app_home=app_home, plugin_source_roots=plugin_source_roots)
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            permission_grant_reader=AppPermissionGrantReader(app_home=app_home),
            permission_grant_audit_reader=AppPermissionGrantAuditReader(app_home=app_home),
            permission_decision_reader=AppPermissionDecisionReader(**runtime_inputs),
            permission_promptability_reader=AppPermissionPromptabilityReader(**runtime_inputs),
            capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
                **runtime_inputs, storage_provider=sqlite_storage_provider(app_home)
            ),
            local_http_capability_invocation_preflight_reader=(
                AppLocalHttpCapabilityInvocationPreflightReader(
                    **runtime_inputs, storage_provider=sqlite_storage_provider(app_home)
                )
            ),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret",
                authority_scope=f"app_home:{app_home}",
            ),
        )
    )


def create_permission_recovery_app(*, app_home, plugin_source_roots=()):
    """Exercise the fixed recovery surface when normal Core cannot be mounted."""
    from branespace.app.server.features.governance.permissions.composition import (
        AppPermissionRecoveryCommand,
    )

    app = create_permission_inspection_app(
        app_home=app_home, plugin_source_roots=plugin_source_roots
    )
    app.state.services = replace(
        app.state.services,
        permission_recovery_command=AppPermissionRecoveryCommand(
            app_home=app_home, plugin_source_roots=plugin_source_roots
        ),
    )
    return app
