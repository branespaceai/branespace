from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.app.runtime.status import local_status_service

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
SERVER_EXTRA_INSTALL_HINT = 'Install with: python -m pip install -e ".[server]"'


class ServerDependencyError(RuntimeError):
    pass


def create_server_app(*, app_home: Path) -> Any:
    try:
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.contracts.services import HttpServices
    except ImportError as exc:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        ) from exc

    services = HttpServices(status_service=local_status_service(app_home))
    return create_asgi_app(services=services)


def run_server(
    *,
    app_home: Path,
    host: str = DEFAULT_SERVER_HOST,
    port: int = DEFAULT_SERVER_PORT,
) -> int:
    try:
        import uvicorn
    except ImportError as exc:
        raise ServerDependencyError(
            f"HTTP server dependencies are not installed. {SERVER_EXTRA_INSTALL_HINT}"
        ) from exc

    app = create_server_app(app_home=app_home)
    uvicorn.run(app, host=host, port=port)
    return 0
