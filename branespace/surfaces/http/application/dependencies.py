from __future__ import annotations

from fastapi import Request

from branespace.surfaces.http.application.services import HttpServices


def get_http_services(request: Request) -> HttpServices:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, HttpServices):
        raise RuntimeError("HTTP services were not configured.")
    return services
