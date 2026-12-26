from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)


class LocalHttpTestCase(unittest.TestCase):
    def new_root(self) -> Path:
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def client(self, app: FastAPI, *, raise_server_exceptions: bool = True) -> TestClient:
        # Cleanup runs in reverse order. Stop mounted storage after closing the
        # client, without starting background services in these route tests.
        lifespan = app.state.services.lifespan_startup_service
        if lifespan is not None:
            self.addCleanup(lambda: asyncio.run(lifespan.stop()))
        return self.enterContext(
            closing(TestClient(app, raise_server_exceptions=raise_server_exceptions))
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


def create_permission_inspection_app(*, app_home, plugin_source_roots=(), storage_provider=None):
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
    if storage_provider is None:
        storage_provider = sqlite_storage_provider(app_home)
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            permission_grant_reader=AppPermissionGrantReader(app_home=app_home),
            permission_grant_audit_reader=AppPermissionGrantAuditReader(app_home=app_home),
            permission_decision_reader=AppPermissionDecisionReader(**runtime_inputs),
            permission_promptability_reader=AppPermissionPromptabilityReader(**runtime_inputs),
            capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
                **runtime_inputs, storage_provider=storage_provider
            ),
            local_http_capability_invocation_preflight_reader=(
                AppLocalHttpCapabilityInvocationPreflightReader(
                    **runtime_inputs, storage_provider=storage_provider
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
