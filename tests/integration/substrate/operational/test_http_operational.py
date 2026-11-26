from __future__ import annotations

import unittest
from unittest.mock import Mock

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.operational.contracts import (
    OperationalNotFound,
    OperationalRequestConflict,
    OperationalUnavailable,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

STATUS = "/api/v1/operational-status"
HISTORY = "/api/v1/operational-failures/failure-1/history"
ACTION = "/api/v1/operational-failures/failure-1/actions"
ACKNOWLEDGE = "/api/v1/operational-status/reporting-gap/acknowledge"
AUTHORIZATION = {"Authorization": "Bearer operational-test"}
COMMAND = {"action_id": "inspect", "expected_revision": 2, "request_id": "request-1"}
DEFAULT_VERIFIER = object()


class HttpOperationalTests(unittest.TestCase):
    def test_reporting_acknowledgement_is_explicit_exact_and_content_free(self):
        command = {"gap_id": "a" * 64, "history_digest": "b" * 64}
        endpoint = _endpoint()
        endpoint.acknowledge_reporting_gap = Mock(return_value={"mode": "normal"})
        client = _client(endpoint)
        response = client.post(ACKNOWLEDGE, headers=AUTHORIZATION, json=command)
        self.assertEqual(response.status_code, 200, response.text)
        endpoint.acknowledge_reporting_gap.assert_called_once_with(**command)
        for error, status in ((OperationalRequestConflict, 409), (OperationalUnavailable, 503)):
            endpoint.acknowledge_reporting_gap.side_effect = error("private-sentinel")
            response = client.post(ACKNOWLEDGE, headers=AUTHORIZATION, json=command)
            self.assertEqual(response.status_code, status)
            self.assertNotIn("private-sentinel", response.text)
        for payload in (
            {**command, "extra": True},
            {**command, "gap_id": "private"},
            {**command, "history_digest": []},
        ):
            response = client.post(ACKNOWLEDGE, headers=AUTHORIZATION, json=payload)
            self.assertEqual(response.status_code, 422)
        self.assertEqual(endpoint.acknowledge_reporting_gap.call_count, 3)

    def test_reads_are_authorized_paginated_and_do_not_recover(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        for _ in range(2):
            status = client.get(STATUS + "?after=opaque-1&limit=25", headers=AUTHORIZATION)
            history = client.get(HISTORY, headers=AUTHORIZATION)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json(), endpoint.status.return_value)
            self.assertEqual(status.headers["cache-control"], "no-store")
            self.assertEqual(history.status_code, 200, history.text)
            self.assertEqual(history.json(), endpoint.history.return_value)
            self.assertEqual(history.headers["cache-control"], "no-store")
        endpoint.status.assert_called_with(after="opaque-1", limit=25)
        endpoint.history.assert_called_with(failure_id="failure-1", after="", limit=50)
        endpoint.recover.assert_not_called()

    def test_recovery_passes_exact_revision_and_request_identity_once(self):
        endpoint = _endpoint()
        response = _client(endpoint).post(ACTION, headers=AUTHORIZATION, json=COMMAND)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), endpoint.recover.return_value)
        endpoint.recover.assert_called_once_with(failure_id="failure-1", **COMMAND)
        endpoint.status.assert_not_called()
        endpoint.history.assert_not_called()

    def test_unknown_recovery_remains_explicit_and_is_not_reported_resolved(self):
        endpoint = _endpoint()
        endpoint.recover.return_value["failure"]["status"] = "outcome_unknown"
        response = _client(endpoint).post(ACTION, headers=AUTHORIZATION, json=COMMAND)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["resolved"])
        self.assertIsNone(response.json()["resolution_event_id"])
        self.assertEqual(response.json()["failure"]["status"], "outcome_unknown")

    def test_all_routes_require_exactly_one_authorization_header_before_parsing(self):
        for headers in ({}, [("Authorization", "one"), ("Authorization", "two")]):
            for method, path in (
                ("GET", STATUS),
                ("GET", HISTORY),
                ("POST", ACTION),
                ("POST", ACKNOWLEDGE),
            ):
                with self.subTest(method=method, path=path, headers=headers):
                    endpoint = _endpoint()
                    response = _client(endpoint).request(
                        method, path + "?private-sentinel=bad", headers=headers, content="broken"
                    )
                    self.assertEqual(response.status_code, 401, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertNotIn("private-sentinel", response.text)
                    self.assertEqual(endpoint.mock_calls, [])

    def test_rejected_or_unavailable_authority_never_calls_endpoint(self):
        for verifier, expected in (
            (FakeAuthorityVerifier(allowed=False), 401),
            (None, 503),
            (FakeAuthorityVerifier(authority_scope=None), 503),
        ):
            for method, path in (
                ("GET", STATUS),
                ("GET", HISTORY),
                ("POST", ACTION),
                ("POST", ACKNOWLEDGE),
            ):
                with self.subTest(method=method, path=path, verifier=verifier):
                    endpoint = _endpoint()
                    response = _client(endpoint, verifier=verifier).request(
                        method, path, headers=AUTHORIZATION, json=COMMAND
                    )
                    self.assertEqual(response.status_code, expected, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertEqual(endpoint.mock_calls, [])

    def test_read_queries_are_bounded_closed_and_reject_duplicates(self):
        for query in (
            "limit=0",
            "limit=101",
            "limit=1.5",
            "limit=true",
            "limit=",
            "limit=1&limit=2",
            "after=a&after=b",
            "provider_id=private-sentinel",
            "after=" + "x" * 513,
            "after=%20padded",
            "after=%00",
            "limit=%2B1",
        ):
            for path in (STATUS, HISTORY):
                with self.subTest(path=path, query=query):
                    endpoint = _endpoint()
                    response = _client(endpoint).get(path + "?" + query, headers=AUTHORIZATION)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertNotIn("private-sentinel", response.text)
                    self.assertEqual(endpoint.mock_calls, [])

    def test_cursor_and_identity_validation_precedes_the_endpoint(self):
        for path in (
            HISTORY + "?after=not-a-sequence",
            HISTORY + "?after=-1",
            HISTORY + "?after=9007199254740992",
            STATUS + "?after=internal%20space",
            HISTORY.replace("failure-1", "invalid%20identity"),
        ):
            with self.subTest(path=path):
                endpoint = _endpoint()
                response = _client(endpoint).get(path, headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(endpoint.mock_calls, [])

    def test_recovery_body_is_closed_strict_and_bounded(self):
        payloads = (
            [],
            {},
            {**COMMAND, "provider_id": "private-sentinel"},
            {**COMMAND, "expected_revision": True},
            {**COMMAND, "expected_revision": "2"},
            {**COMMAND, "expected_revision": 0},
            {**COMMAND, "expected_revision": 9_007_199_254_740_992},
            {**COMMAND, "action_id": ""},
            {**COMMAND, "action_id": "x" * 257},
            {**COMMAND, "request_id": " padded"},
            {**COMMAND, "request_id": "\x00"},
        )
        endpoint = _endpoint()
        client = _client(endpoint)
        for payload in payloads:
            with self.subTest(payload=payload):
                response = client.post(ACTION, headers=AUTHORIZATION, json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-sentinel", response.text)
        for content, expected in (
            ('{"action_id":"inspect","action_id":"inspect"}', 400),
            ("{broken", 400),
            ("{" + " " * 4_096, 413),
        ):
            response = client.post(ACTION, headers=AUTHORIZATION, content=content)
            self.assertEqual(response.status_code, expected, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
        response = client.post(ACTION + "?request_id=other", headers=AUTHORIZATION, json=COMMAND)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(endpoint.mock_calls, [])

    def test_request_identity_cannot_retain_authority_token(self):
        verifier = FakeAuthorityVerifier()
        verifier.idempotency_key_collides_with_authority = Mock(return_value=True)
        endpoint = _endpoint()
        response = _client(endpoint, verifier=verifier).post(
            ACTION, headers=AUTHORIZATION, json=COMMAND
        )
        self.assertEqual(response.status_code, 422, response.text)
        verifier.idempotency_key_collides_with_authority.assert_called_once_with(
            idempotency_key="request-1"
        )
        self.assertEqual(endpoint.mock_calls, [])

    def test_expected_errors_map_to_safe_responses(self):
        for error, expected in (
            (OperationalNotFound, 404),
            (OperationalRequestConflict, 409),
            (OperationalUnavailable, 503),
        ):
            for method, path, name in (
                ("GET", HISTORY, "history"),
                ("POST", ACTION, "recover"),
            ):
                with self.subTest(error=error, path=path):
                    endpoint = _endpoint()
                    getattr(endpoint, name).side_effect = error("private-sentinel")
                    response = _client(endpoint).request(
                        method, path, headers=AUTHORIZATION, json=COMMAND
                    )
                    self.assertEqual(response.status_code, expected, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertNotIn("private-sentinel", response.text)

    def test_unavailable_and_unexpected_read_failures_never_look_normal(self):
        for error in (
            None,
            OperationalUnavailable("private-sentinel"),
            RuntimeError("private-sentinel"),
        ):
            endpoint = None if error is None else _endpoint()
            if error is not None:
                endpoint.status.side_effect = error
            response = _client(endpoint).get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("private-sentinel", response.text)
            self.assertNotIn("mode", response.json())

    def test_unexpected_recovery_failure_is_not_retried_or_exposed(self):
        endpoint = _endpoint()
        endpoint.recover.side_effect = RuntimeError("private-sentinel")
        response = _client(endpoint).post(ACTION, headers=AUTHORIZATION, json=COMMAND)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-sentinel", response.text)
        self.assertNotIn("resolved", response.json())
        endpoint.recover.assert_called_once()

    def test_status_reason_is_closed_and_never_uses_exception_prose(self):
        for reason, expected in (
            ("operational_reporting_incomplete", "operational_reporting_incomplete"),
            ("private-sentinel", "operational_status_unavailable"),
            ({"private": "sentinel"}, "operational_status_unavailable"),
        ):
            endpoint = _endpoint()
            endpoint.status.side_effect = OperationalUnavailable("private-sentinel", reason=reason)
            response = _client(endpoint).get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": expected})
            self.assertNotIn("private", response.text)
            endpoint.recover.assert_not_called()


def _client(endpoint, *, verifier=DEFAULT_VERIFIER):
    if verifier is DEFAULT_VERIFIER:
        verifier = FakeAuthorityVerifier()
    return TestClient(
        create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                operational_endpoint=endpoint,
                local_http_command_authority_verifier=verifier,
            )
        )
    )


def _endpoint():
    failure = {
        "id": "failure-1",
        "revision": 2,
        "status": "unresolved",
        "plugin_id": "provider.test",
        "operation": "capability",
        "scope_label": "Operation",
        "title": "Operation failed",
        "detail": "The operation needs attention.",
        "first_observed_at": "2026-09-17T10:00:00Z",
        "last_observed_at": "2026-09-17T10:00:00Z",
        "actions": [
            {
                "id": "inspect",
                "label": "Check request outcome",
                "kind": "command",
                "available": True,
                "unavailable_reason": None,
            }
        ],
    }
    endpoint = Mock(spec=("status", "history", "recover"))
    endpoint.status.return_value = {
        "mode": "alternate",
        "unresolved_count": 1,
        "observed_at": "2026-09-17T10:00:00Z",
        "failures": [failure],
        "next_cursor": None,
    }
    endpoint.history.return_value = {
        "items": [
            {
                "id": "event-1",
                "timestamp": "2026-09-17T10:00:00Z",
                "kind": "observed",
                "detail": "The operation needs attention.",
            }
        ],
        "next_cursor": None,
    }
    endpoint.recover.return_value = {
        "failure": failure,
        "resolved": False,
        "resolution_event_id": None,
        "detail": "The request outcome is still unknown.",
    }
    return endpoint
