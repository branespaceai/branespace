"""HTTP fixtures shared by the run, sequential and embedding preset routes."""

from typing import Any

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService


def preset_app(*, verifier, **endpoints):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=verifier,
            **endpoints,
        )
    )


class UnexpectedPresetEndpoint:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __getattr__(self, name: str):
        def record(**kwargs: Any) -> object:
            self.calls.append((name, kwargs))
            raise AssertionError("endpoint must not be reached")

        return record


def invalid_requests(client, path, headers):
    write = client.put(
        f"{path}/private%24sentinel", headers=headers, content="private-sentinel-not-json"
    )
    query = client.get(f"{path}?private-sentinel=raw", headers=headers)
    return write, query
