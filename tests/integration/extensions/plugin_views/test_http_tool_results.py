import unittest

from fastapi.testclient import TestClient

from branespace.surfaces.http.features.extensions.plugin_views.contracts import (
    PluginViewEndpointUnavailable,
)
from tests.integration.extensions.plugin_views.test_http_plugin_views import (
    AUTHORIZATION,
    COORDINATE,
    _Endpoint,
    _route_app,
)

CONVERSATION = "00000000-0000-4000-8000-000000000001"
READ = dict(
    conversation_id=CONVERSATION,
    result_id="00000000-0000-4000-8000-000000000002",
    source_binding_digest="sha256:" + "a" * 64,
    view=COORDINATE,
)


class Endpoint(_Endpoint):
    def __init__(self):
        super().__init__()
        self.result_calls = []

    def list_tool_results(self, **values):
        self.result_calls.append(values)
        return dict(schema_version=1, items=[])

    def read_tool_result(self, **values):
        self.result_calls.append(values)
        raise PluginViewEndpointUnavailable("private diagnostic must not be returned")


class HttpToolResultTests(unittest.TestCase):
    def test_offers_and_reads_are_authorized_and_uncacheable(self):
        endpoint = Endpoint()
        client = TestClient(_route_app(endpoint))
        response = client.get(
            "/api/v1/plugin-view-results",
            params=dict(conversation_id=CONVERSATION),
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["items"], [])
        response = client.post("/api/v1/plugin-view-results/read", json=READ, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private diagnostic", response.text)
        self.assertEqual(endpoint.result_calls, [dict(conversation_id=CONVERSATION), READ])

    def test_no_authority_never_reads_the_private_body(self):
        endpoint = Endpoint()
        client = TestClient(_route_app(endpoint, allowed=False))
        response = client.post(
            "/api/v1/plugin-view-results/read",
            content='{"private-sentinel":',
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(endpoint.result_calls, [])
        self.assertNotIn("private-sentinel", response.text)

    def test_closed_bounded_read_rejects_selector_widening(self):
        endpoint = Endpoint()
        client = TestClient(_route_app(endpoint))
        for value in (
            READ | dict(source_binding_digest="wrong"),
            READ | dict(unexpected=True),
            READ | dict(result_id="invalid"),
        ):
            response = client.post(
                "/api/v1/plugin-view-results/read", json=value, headers=AUTHORIZATION
            )
            self.assertEqual(response.status_code, 422, response.text)
        response = client.post(
            "/api/v1/plugin-view-results/read", content="x" * 32769, headers=AUTHORIZATION
        )
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(endpoint.result_calls, [])
