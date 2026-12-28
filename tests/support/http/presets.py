"""HTTP fixtures shared by the run, sequential and embedding preset routes."""

from contextlib import closing
from typing import Any

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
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


def preset_requests(case, client, headers):
    def request(method, path, *, status=200, **kwargs):
        response = client.request(method, path, headers=headers, **kwargs)
        case.assertEqual(response.status_code, status, response.text)
        case.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    return request


def set_default_and_reject_stale(request, path, preset, update):
    preset_id = preset["preset_id"]
    defaulted = request(
        "PUT",
        f"{path}/default",
        json={"preset_id": preset_id, "expected_revision": preset["revision"]},
    )
    request(
        "PUT",
        f"{path}/{preset_id}",
        status=409,
        json={**update, "expected_revision": "rev_00000000000000000000000000000000"},
    )
    return defaulted["default"]


def assert_preset_events(case, home, matches):
    with closing(connect_database(database_path(home))) as connection:
        events = tuple(e for e in SQLiteEventStore(connection).list_events() if matches(e))
        case.assertEqual(
            connection.execute("SELECT count(*) FROM command_idempotency").fetchone()[0], 0
        )
    case.assertEqual({event.actor_id for event in events}, {"local.node.operator"})
    case.assertEqual({event.payload["command_origin"] for event in events}, {"local.http"})
    return events


def assert_preset_removal(case, request, path, *, preset_id, revision, default):
    cleared = request(
        "DELETE",
        f"{path}/default",
        json={
            "expected_preset_id": default["preset_id"],
            "expected_preset_revision": default["preset_revision"],
        },
    )
    case.assertIsNone(cleared["default"])
    preset_path = f"{path}/{preset_id}"
    deleted = request("DELETE", preset_path, json={"expected_revision": revision})
    case.assertEqual(deleted["preset"]["status"], "deleted")
    case.assertEqual(request("GET", preset_path)["status"], "deleted")
    case.assertEqual(request("GET", path)["presets"], [])
