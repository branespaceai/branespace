from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from branespace.surfaces.http.contracts.services import HttpServices, LifespanStartupService
from branespace.surfaces.http.routes.activated_plugin_contracts import (
    router as activated_plugin_contracts_router,
)
from branespace.surfaces.http.routes.agent_runs import router as agent_runs_router
from branespace.surfaces.http.routes.branes import router as branes_router
from branespace.surfaces.http.routes.capabilities import router as capabilities_router
from branespace.surfaces.http.routes.capability_invocation_local_http_preflights import (
    router as capability_invocation_local_http_preflights_router,
)
from branespace.surfaces.http.routes.capability_invocation_preflights import (
    router as capability_invocation_preflights_router,
)
from branespace.surfaces.http.routes.capability_invocation_traces import (
    router as capability_invocation_traces_router,
)
from branespace.surfaces.http.routes.capability_invocations import (
    router as capability_invocations_router,
)
from branespace.surfaces.http.routes.connections import router as connections_router
from branespace.surfaces.http.routes.events import router as events_router
from branespace.surfaces.http.routes.memory_revectorizations import (
    router as memory_revectorizations_router,
)
from branespace.surfaces.http.routes.objects import router as objects_router
from branespace.surfaces.http.routes.permissions import router as permissions_router
from branespace.surfaces.http.routes.plugin_contracts import router as plugin_contracts_router
from branespace.surfaces.http.routes.plugin_settings import router as plugin_settings_router
from branespace.surfaces.http.routes.plugin_settings_schemas import (
    router as plugin_settings_schemas_router,
)
from branespace.surfaces.http.routes.plugins import router as plugins_router
from branespace.surfaces.http.routes.relations import router as relations_router
from branespace.surfaces.http.routes.runtime import router as runtime_router
from branespace.surfaces.http.routes.secrets import router as secrets_router
from branespace.surfaces.http.routes.settings import router as settings_router
from branespace.surfaces.http.routes.shell_authority_handoff import (
    router as shell_authority_handoff_router,
)
from branespace.surfaces.http.routes.status import router as status_router


def create_asgi_app(*, services: HttpServices) -> FastAPI:
    lifespan_startup_service = services.lifespan_startup_service
    app = FastAPI(
        title="branespace local node",
        version="0.0.0",
        lifespan=lambda _app: branespace_lifespan(lifespan_startup_service),
    )
    app.state.services = services
    app.include_router(activated_plugin_contracts_router)
    app.include_router(agent_runs_router)
    app.include_router(branes_router)
    app.include_router(capabilities_router)
    app.include_router(capability_invocations_router)
    app.include_router(capability_invocation_local_http_preflights_router)
    app.include_router(capability_invocation_preflights_router)
    app.include_router(capability_invocation_traces_router)
    app.include_router(secrets_router)
    app.include_router(connections_router)
    app.include_router(events_router)
    app.include_router(memory_revectorizations_router)
    app.include_router(objects_router)
    app.include_router(permissions_router)
    app.include_router(plugin_contracts_router)
    app.include_router(plugin_settings_router)
    app.include_router(plugin_settings_schemas_router)
    app.include_router(plugins_router)
    app.include_router(relations_router)
    app.include_router(runtime_router)
    app.include_router(settings_router)
    app.include_router(shell_authority_handoff_router)
    app.include_router(status_router)
    return app


@asynccontextmanager
async def branespace_lifespan(
    lifespan_startup_service: LifespanStartupService | None,
) -> AsyncIterator[None]:
    if lifespan_startup_service is None:
        yield
        return
    try:
        await lifespan_startup_service.start()
        yield
    finally:
        await lifespan_startup_service.stop()
