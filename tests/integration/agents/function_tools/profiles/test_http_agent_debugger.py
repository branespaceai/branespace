"""Real HTTP boundary checks with an inert diagnostic endpoint, no provider effects."""

import unittest
from copy import deepcopy
from dataclasses import replace

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_debugger.contracts import (
    AgentDebuggerNotFound,
    AgentDebuggerRejected,
    AgentDebuggerStale,
    AgentDebuggerUnavailable,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

ID = "preset_" + "1" * 32
REV = "rev_" + "2" * 32
MOVE = "00000000-0000-4000-8000-000000000001"
BASE = "/api/v1/agent-debugger/profiles/" + ID
DATE = "2026-09-30T10:00:00+00:00"
HEADERS = {
    "Authorization": "Bearer fixture",
    "Origin": "http://127.0.0.1:5173",
    "Branespace-Presenter-Session-Id": MOVE,
}


def node(identity="request"):
    return dict(
        id=identity,
        label="Prepared input",
        kind="model_request",
        owner_plugin_id=None,
        source_revision=None,
        content_state="captured",
        content="private fixture text",
        content_format="text",
        details=[],
    )


def capture():
    return dict(
        enabled=False,
        enabled_until=None,
        ttl_seconds=900,
        max_snapshot_bytes=1_048_576,
        max_total_bytes=16_777_216,
        max_snapshots=64,
        captured_requests=1,
    )


class _Endpoint:
    def __init__(self):
        self.calls = []
        self.error = None
        self.request = dict(
            schema_version=1,
            preset_id=ID,
            profile_revision=REV,
            run_id=MOVE,
            job_id=MOVE,
            session_id=None,
            turn_id=None,
            move_id=MOVE,
            ordinal=1,
            prepared_at=DATE,
            expires_at=DATE,
            capture_state="captured",
            reason=None,
            graph=dict(nodes=[node()], edges=[]),
        )
        self.overview = dict(
            schema_version=1,
            profile=dict(
                preset_id=ID, revision=REV, display_name="Fixture", execution_profile="v3"
            ),
            capture=capture(),
            configured_graph=dict(nodes=[], edges=[]),
            history_limit=20,
            runs=[],
        )

    def _call(self, operation, values, result):
        self.calls.append((operation, values))
        if self.error is not None:
            raise self.error
        return deepcopy(result)

    def inspect_profile(self, **values):
        return self._call("profile", values, self.overview)

    def inspect_request(self, **values):
        return self._call("request", values, self.request)

    def set_capture(self, **values):
        result = capture() | {
            "enabled": values["enabled"],
            "enabled_until": DATE if values["enabled"] else None,
        }
        return self._call(
            "capture",
            values,
            dict(
                schema_version=1,
                preset_id=ID,
                profile_revision=REV,
                capture=result,
            ),
        )

    def clear_capture(self, **values):
        return self._call(
            "clear",
            values,
            dict(
                schema_version=1,
                preset_id=ID,
                profile_revision=REV,
                capture=capture(),
            ),
        )


class AgentDebuggerHttpTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = _Endpoint()
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="fixture", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            agent_debugger_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def assert_response(self, response, status):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def request(self):
        return self.client.get(
            BASE + "/requests/" + MOVE, params={"expected_revision": REV}, headers=HEADERS
        )

    def test_all_operations_forward_only_exact_selectors_and_surface_authority(self):
        responses = [
            self.client.get(BASE, params={"expected_revision": REV}, headers=HEADERS),
            self.request(),
            self.client.put(
                BASE + "/capture", json={"expected_revision": REV, "enabled": True}, headers=HEADERS
            ),
            self.client.post(BASE + "/clear", json={"expected_revision": REV}, headers=HEADERS),
        ]
        for response in responses:
            self.assert_response(response, 200)
        self.assertEqual(
            [op for op, _ in self.endpoint.calls], ["profile", "request", "capture", "clear"]
        )
        for op, values in self.endpoint.calls:
            self.assertEqual(values["preset_id"], ID)
            self.assertEqual(values["expected_revision"], REV)
            self.assertEqual(values["authority_scope"], "local-node:test")
            self.assertEqual(values["shell_origin"], HEADERS["Origin"])
            self.assertEqual(values["presenter_session_id"], MOVE)
            self.assertEqual(len(values), 6 if op in {"request", "capture"} else 5)

    def test_authentication_precedes_reads_and_missing_or_duplicate_presenter_rejects(self):
        headers = [
            ({}, 401),
            ({"Authorization": "Bearer fixture"}, 422),
            (HEADERS | {"Branespace-Presenter-Session-Id": "invalid"}, 422),
            ([*HEADERS.items(), ("Authorization", "Bearer duplicate")], 401),
            ([*HEADERS.items(), ("Branespace-Presenter-Session-Id", MOVE)], 422),
            (HEADERS | {"Origin": "https://other.example:443"}, 401),
        ]
        for value, status in headers:
            with self.subTest(headers=value):
                self.assert_response(
                    self.client.get(BASE, params={"expected_revision": REV}, headers=value), status
                )
        no_origin = {key: value for key, value in HEADERS.items() if key != "Origin"}
        self.assert_response(
            self.client.put(
                BASE + "/capture",
                json={"expected_revision": REV, "enabled": True},
                headers=no_origin,
            ),
            401,
        )
        self.assertEqual(self.endpoint.calls, [])
        # Ordinary browser GET may omit Origin; the app still validates the active presenter.
        self.assert_response(
            self.client.get(BASE, params={"expected_revision": REV}, headers=no_origin), 200
        )
        self.assertIsNone(self.endpoint.calls[-1][1]["shell_origin"])

    def test_bad_selectors_query_body_and_control_shapes_never_reach_endpoint(self):
        for suffix in (
            "",
            "?expected_revision=bad",
            f"?expected_revision={REV}&extra=1",
            f"?expected_revision={REV}&expected_revision={REV}",
        ):
            self.assert_response(self.client.get(BASE + suffix, headers=HEADERS), 422)
        self.assert_response(
            self.client.get(
                BASE + "/requests/bad", params={"expected_revision": REV}, headers=HEADERS
            ),
            422,
        )
        self.assert_response(
            self.client.request(
                "GET", BASE, params={"expected_revision": REV}, headers=HEADERS, content="private"
            ),
            422,
        )
        for body in (
            {"expected_revision": REV, "enabled": "true"},
            {"expected_revision": REV, "enabled": True, "input": "private"},
        ):
            self.assert_response(
                self.client.put(BASE + "/capture", json=body, headers=HEADERS), 422
            )
        duplicate = '{"expected_revision":"' + REV + '","enabled":true,"enabled":false}'
        self.assert_response(
            self.client.put(BASE + "/capture", content=duplicate, headers=HEADERS), 400
        )
        self.assert_response(
            self.client.post(BASE + "/clear", content=" " * 4097, headers=HEADERS), 413
        )
        self.assertEqual(self.endpoint.calls, [])

    def test_typed_and_unexpected_errors_are_fixed_and_no_store(self):
        for kind, status in (
            (AgentDebuggerRejected, 422),
            (AgentDebuggerStale, 409),
            (AgentDebuggerNotFound, 404),
            (AgentDebuggerUnavailable, 503),
            (RuntimeError, 503),
        ):
            with self.subTest(kind=kind):
                self.endpoint.error = kind("PRIVATE_ERROR_SENTINEL")
                response = self.request()
                self.assert_response(response, status)
                self.assertNotIn("PRIVATE_ERROR_SENTINEL", response.text)

    def test_closed_graph_and_content_validation_withholds_malformed_private_results(self):
        original = deepcopy(self.endpoint.request)
        mutations = [
            lambda x: x.update(schema_version=True),
            lambda x: x.update(secret="PRIVATE_RESULT_SENTINEL"),
            lambda x: x["graph"]["nodes"].append(node()),
            lambda x: x["graph"]["edges"].append(
                dict(source="request", target="absent", label="bad")
            ),
            lambda x: x["graph"]["nodes"][0].update(content_state="not_captured"),
            lambda x: x["graph"]["nodes"][0].update(content=None, content_format="none"),
            lambda x: x["graph"]["nodes"][0].update(content="é" * 524289),
            lambda x: x["graph"]["nodes"][0].update(content="\ud800"),
        ]
        for mutate in mutations:
            self.endpoint.request = deepcopy(original)
            mutate(self.endpoint.request)
            response = self.request()
            self.assert_response(response, 503)
            self.assertNotIn("private fixture", response.text)
            self.assertNotIn("PRIVATE_RESULT_SENTINEL", response.text)

    def test_whole_response_bound_and_legitimate_metadata_content(self):
        self.endpoint.request["graph"]["nodes"][0].update(
            content_state="metadata", content_format="json", content="{}"
        )
        self.assert_response(self.request(), 200)
        self.endpoint.request["graph"]["nodes"] = [
            node(str(index)) | {"content": "x" * 1_048_576} for index in range(4)
        ]
        self.assert_response(self.request(), 503)

    def test_missing_endpoint_is_no_store_without_provider_work(self):
        client = TestClient(
            create_asgi_app(services=replace(self.services, agent_debugger_endpoint=None))
        )
        self.addCleanup(client.close)
        response = client.get(BASE, params={"expected_revision": REV}, headers=HEADERS)
        self.assert_response(response, 503)
        self.assertEqual(self.endpoint.calls, [])
