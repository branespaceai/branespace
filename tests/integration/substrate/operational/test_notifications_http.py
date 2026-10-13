import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.notifications.contracts import (
    NotificationCenterInvalidRequest,
    NotificationCenterNotFound,
    NotificationCenterUnavailable,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

NOTICE_ID = "bd3895f5-3d4b-4207-beda-2b7c605ac24f"
INBOX = "/api/v1/notifications"
WORK = "/api/v1/background-work"
ATTENTION = f"{INBOX}/{NOTICE_ID}/attention"
AUTH = {"Authorization": "Bearer notification-test"}


class NotificationHttpTests(unittest.TestCase):
    def test_reads_are_bounded_authorized_no_store_and_effect_free(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        response = client.get(INBOX + "?limit=25&before=50&include_dismissed=true", headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        endpoint.notifications.assert_called_once_with(
            limit=25, before="50", include_dismissed=True
        )
        response = client.get(WORK + "?limit=1&cursor=opaque-cursor", headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        endpoint.background_work.assert_called_once_with(limit=1, cursor="opaque-cursor")
        endpoint.attention.assert_not_called()

    def test_attention_accepts_only_exact_notice_and_monotonic_command(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        for action in ("read", "dismiss"):
            response = client.post(ATTENTION, headers=AUTH, json={"action": action})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            endpoint.attention.assert_called_with(notification_id=NOTICE_ID, action=action)
        endpoint.notifications.assert_not_called()
        endpoint.background_work.assert_not_called()

    def test_authority_checked_before_body_or_query_and_endpoint(self):
        for headers in ({}, [("Authorization", "one"), ("Authorization", "two")]):
            for method, path in (("GET", INBOX), ("GET", WORK), ("POST", ATTENTION)):
                with self.subTest(method=method, headers=headers):
                    endpoint = _endpoint()
                    response = _client(endpoint).request(
                        method, path + "?private-sentinel=x", headers=headers, content="broken"
                    )
                    self.assertEqual(response.status_code, 401, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertNotIn("private-sentinel", response.text)
                    self.assertEqual(endpoint.mock_calls, [])

    def test_read_queries_reject_invalid_duplicate_and_unknown_parameters(self):
        common = ("limit=0", "limit=101", "limit=true", "limit=1&limit=2", "private=x")
        inbox = (
            "before=0",
            "before=01",
            "before=-1",
            "before=9007199254740992",
            "before=1&before=2",
            "include_dismissed=1",
            "include_dismissed=true&include_dismissed=false",
        )
        work = ("cursor=", "cursor=%00", "cursor=a&cursor=b", "cursor=" + "x" * 1025)
        for path, queries in ((INBOX, common + inbox), (WORK, common + work)):
            for query in queries:
                with self.subTest(path=path, query=query):
                    endpoint = _endpoint()
                    response = _client(endpoint).get(path + "?" + query, headers=AUTH)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(endpoint.mock_calls, [])

    def test_attention_cannot_publish_change_origin_or_execute_an_action(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        for payload in (
            {},
            [],
            {"action": "unread"},
            {"action": "retry"},
            {"action": True},
            {"action": "read", "source_id": "another-plugin"},
            {"action": "read", "title": "forged"},
        ):
            with self.subTest(payload=payload):
                response = client.post(ATTENTION, headers=AUTH, json=payload)
                self.assertEqual(response.status_code, 422, response.text)
        for body, expected in (
            ('{"action":"read","action":"dismiss"}', 400),
            ("broken", 400),
            ("{" + " " * 1024, 413),
        ):
            response = client.post(ATTENTION, headers=AUTH, content=body)
            self.assertEqual(response.status_code, expected, response.text)
        for path in (ATTENTION + "?action=read", ATTENTION.replace(NOTICE_ID, "invalid")):
            response = client.post(path, headers=AUTH, json={"action": "read"})
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(endpoint.mock_calls, [])

    def test_missing_storage_or_endpoint_never_looks_like_empty_success(self):
        response = _client(None).get(INBOX, headers=AUTH)
        self.assertEqual(response.status_code, 503, response.text)
        for error, expected in (
            (NotificationCenterUnavailable, 503),
            (NotificationCenterNotFound, 404),
            (NotificationCenterInvalidRequest, 422),
        ):
            endpoint = _endpoint()
            endpoint.attention.side_effect = error("private-sentinel")
            response = _client(endpoint).post(ATTENTION, headers=AUTH, json={"action": "read"})
            self.assertEqual(response.status_code, expected, response.text)
            self.assertNotIn("private-sentinel", response.text)

    def test_unexpected_errors_use_safe_unavailable_response(self):
        endpoint = _endpoint()
        endpoint.background_work.side_effect = RuntimeError("private-sentinel")
        response = _client(endpoint).get(WORK, headers=AUTH)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")


class NotificationPersistenceHttpTests(unittest.TestCase):
    def test_real_store_pagination_attention_and_reopen(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.app.server.features.substrate_inspection.notifications import (
            AppNotificationCenterEndpoint,
        )
        from branespace.app.services.governance.notifications.publication import (
            publish_core_notification,
        )

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            initialize_selected_core(home)
            provider = select_core_storage(home).conversation_storage()
            notices = [
                publish_core_notification(
                    "test.owner",
                    f"fact-{index}",
                    "Work completed",
                    "Safe owner fact.",
                    storage_provider=provider,
                )
                for index in range(3)
            ]
            client = _client(AppNotificationCenterEndpoint(app_home=home))
            first = client.get(INBOX + "?limit=2", headers=AUTH)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["unread_count"], 3)
            self.assertEqual(
                [item["notification_id"] for item in first.json()["items"]],
                [notices[2].notification_id, notices[1].notification_id],
            )
            older = client.get(INBOX, params={"before": first.json()["next_cursor"]}, headers=AUTH)
            self.assertEqual(older.status_code, 200, older.text)
            self.assertEqual(
                older.json()["items"][0]["notification_id"], notices[0].notification_id
            )
            for action in ("read", "dismiss", "read"):
                response = client.post(
                    f"{INBOX}/{notices[2].notification_id}/attention",
                    json={"action": action},
                    headers=AUTH,
                )
                self.assertEqual(response.status_code, 200, response.text)
            client = _client(AppNotificationCenterEndpoint(app_home=home))
            restored = client.get(INBOX, headers=AUTH).json()
            self.assertEqual(restored["unread_count"], 2)
            self.assertEqual(len(restored["items"]), 2)
            history = client.get(INBOX + "?include_dismissed=true", headers=AUTH).json()
            self.assertIsNotNone(history["items"][0]["dismissed_at"])
            self.assertGreater(history["revision"], first.json()["revision"])
            work = client.get(WORK, headers=AUTH)
            self.assertEqual(work.status_code, 200, work.text)
            self.assertEqual(work.json()["total_count"], 0)
            self.assertEqual(work.json()["items"], [])
            missing = client.post(ATTENTION, json={"action": "read"}, headers=AUTH)
            self.assertEqual(missing.status_code, 404, missing.text)


def _endpoint():
    endpoint = Mock()
    endpoint.notifications.return_value = {"items": [], "unread_count": 0}
    endpoint.background_work.return_value = {"items": [], "total_count": 0}
    endpoint.attention.return_value = {"notification_id": NOTICE_ID, "read_at": "now"}
    return endpoint


def _client(endpoint):
    return TestClient(
        create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_command_authority_verifier=FakeAuthorityVerifier(),
                notification_center_endpoint=endpoint,
            )
        ),
        raise_server_exceptions=False,
    )
