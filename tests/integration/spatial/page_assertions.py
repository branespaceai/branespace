"""HTTP checks common to the message and record spatial page endpoints."""

from __future__ import annotations

import unittest
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Never
from unittest.mock import Mock

from fastapi.testclient import TestClient

from tests.support.http.local_server import LocalHttpTestCase

_SESSION = str(uuid.UUID(int=1))
_CURSOR = "sp2.opaque.cursor"


@dataclass(frozen=True)
class PageRoute:
    path: str
    headers: dict[str, str]
    app: Callable[..., Any]

    def assert_pages(
        self,
        case: LocalHttpTestCase,
        client: TestClient,
        endpoint: Any,
        *,
        turn: str | None,
        caller: str,
        forbidden: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        focus = {"focus_session_id": _SESSION}
        if turn is not None:
            focus["focus_turn_id"] = turn
        initial = client.post(self.path, headers=self.headers, json={**focus, "page_size": 24})
        continuation = client.post(
            self.path, headers=self.headers, json={**focus, "cursor": _CURSOR}
        )
        pages = []
        for response, rank in ((initial, 1), (continuation, 256)):
            case.assertEqual(response.status_code, 200, response.text)
            case.assertEqual(response.headers["cache-control"], "no-store")
            body = response.json()
            case.assertFalse(body["candidate_snapshot_truncated"])
            case.assertEqual(body["edges"][0]["rank"], rank)
            encoded = response.content.decode("utf-8")
            for key in ("provider_snapshot_id", "snapshot_generation", *forbidden):
                case.assertNotIn(key, encoded)
            pages.append(body)

        expected = {
            "focus_session_id": _SESSION,
            "focus_turn_id": turn,
            "caller_coordinate": caller,
        }
        case.assertEqual(
            endpoint.calls,
            [
                {**expected, "page_size": 24, "cursor": None},
                {**expected, "page_size": None, "cursor": "sp2.opaque.cursor"},
            ],
        )
        return pages

    def assert_scopes(self, case: LocalHttpTestCase, endpoint: Any) -> None:
        for scope in ("local-node:first", "local-node:second"):
            client = case.client(self.app(endpoint, authority_scope=scope))
            response = client.post(
                self.path,
                headers=self.headers,
                json={"focus_session_id": _SESSION, "page_size": 12},
            )
            case.assertEqual(response.status_code, 200, response.text)
        case.assertEqual(
            [call["caller_coordinate"] for call in endpoint.calls],
            ["local-node:first", "local-node:second"],
        )

    def assert_rejections(
        self, case: LocalHttpTestCase, endpoint: Any, *, forbidden_key: str
    ) -> None:
        client = case.client(self.app(endpoint))
        for fields in (
            {},
            {"page_size": 12, "cursor": "opaque"},
            {"cursor": "opaque", "page_size": None},
            {"cursor": None},
            {"focus_turn_id": None, "page_size": 12},
            {"page_size": 25},
            {"page_size": 12, forbidden_key: "private-sentinel"},
        ):
            payload = {"focus_session_id": _SESSION, **fields}
            with case.subTest(payload=payload):
                response = client.post(self.path, headers=self.headers, json=payload)
                case.assertEqual(response.status_code, 422, response.text)
                case.assertEqual(response.headers["cache-control"], "no-store")
                case.assertNotIn("private-sentinel", response.text)

        for status, content in (
            (413, "{" + " " * 2_000),
            (400, '{"focus_session_id":"' + _SESSION + '","page_size":12,"page_size":13}'),
        ):
            response = client.post(self.path, headers=self.headers, content=content)
            case.assertEqual(response.status_code, status, response.text)
            case.assertEqual(response.headers["cache-control"], "no-store")

        denied = case.client(self.app(endpoint, allowed=False)).post(
            self.path, headers=self.headers, content='{"private-sentinel":"raw"}'
        )
        case.assertEqual(denied.status_code, 401, denied.text)
        case.assertEqual(denied.headers["cache-control"], "no-store")
        case.assertNotIn("private-sentinel", denied.text)
        case.assertEqual(endpoint.calls, [])

    def assert_errors(
        self,
        case: LocalHttpTestCase,
        endpoint_type: type,
        *,
        subject: str,
        not_found: type[Exception],
        conflict: type[Exception],
        denied: type[Exception],
        unavailable: type[Exception],
        expired: type[Exception],
        stale: type[Exception],
    ) -> None:
        endpoint = Mock(spec_set=endpoint_type)
        client = case.client(self.app(endpoint))
        for exception_type, status, detail in (
            (not_found, 404, "Spatial focus session or completed turn was not found."),
            (conflict, 422, f"{subject} query was rejected."),
            (denied, 403, f"{subject} authority was denied."),
            (unavailable, 503, f"{subject} provider is unavailable."),
            (expired, 409, f"{subject} cursor has expired."),
            (stale, 409, f"{subject} cursor is stale."),
        ):
            with case.subTest(exception_type=exception_type):
                endpoint.paged_query.reset_mock()
                endpoint.paged_query.side_effect = exception_type("private-sentinel")
                response = client.post(
                    self.path,
                    headers=self.headers,
                    json={"focus_session_id": _SESSION, "page_size": 12},
                )
                endpoint.paged_query.assert_called_once()
                case.assertEqual(response.status_code, status, response.text)
                case.assertEqual(response.headers["cache-control"], "no-store")
                case.assertEqual(response.json(), {"detail": detail})


class _FailingV2Service:
    def __init__(self, exception_type: type[Exception]) -> None:
        self._exception_type = exception_type

    def paged_query(self, query: object) -> Never:
        raise self._exception_type("private-sentinel")


def assert_cursor_errors(
    case: unittest.TestCase,
    endpoint: Any,
    pairs: tuple[tuple[type[Exception], type[Exception]], ...],
) -> None:
    for service_exception, endpoint_exception in pairs:
        with case.subTest(service_exception=service_exception):
            endpoint._v2_service = _FailingV2Service(service_exception)
            with case.assertRaises(endpoint_exception):
                endpoint.paged_query(
                    focus_session_id=_SESSION,
                    focus_turn_id=None,
                    page_size=None,
                    cursor=_CURSOR,
                    caller_coordinate="local-node:cursor-test",
                )
