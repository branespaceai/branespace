import tempfile
import unittest
from contextlib import closing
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
BATCH = f"{INBOX}/attention"
AUTH = {"Authorization": "Bearer notification-test"}


class NotificationHttpTests(unittest.TestCase):
    def test_reads_are_bounded_authorized_no_store_and_effect_free(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        response = client.get(INBOX + "?limit=25&before=50&include_dismissed=true", headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        endpoint.notifications.assert_called_once_with(
            limit=25, before="50", include_dismissed=True, attention_filter=None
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
        endpoint = _endpoint()
        client = self.enterContext(closing(_client(endpoint)))
        for headers in ({}, [("Authorization", "one"), ("Authorization", "two")]):
            for method, path in (
                ("GET", INBOX),
                ("GET", WORK),
                ("POST", ATTENTION),
                ("POST", BATCH),
            ):
                with self.subTest(method=method, headers=headers):
                    endpoint.reset_mock()
                    client.cookies.clear()
                    response = client.request(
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
            "attention=all",
            "attention=unread&attention=dismissed",
            "attention=unknown",
        )
        work = ("cursor=", "cursor=%00", "cursor=a&cursor=b", "cursor=" + "x" * 1025)
        endpoint = _endpoint()
        client = self.enterContext(closing(_client(endpoint)))
        for path, queries in ((INBOX, common + inbox), (WORK, common + work)):
            for query in queries:
                with self.subTest(path=path, query=query):
                    endpoint.reset_mock()
                    client.cookies.clear()
                    response = client.get(path + "?" + query, headers=AUTH)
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
        with closing(_client(None)) as missing:
            response = missing.get(INBOX, headers=AUTH)
            self.assertEqual(response.status_code, 503, response.text)
        endpoint = _endpoint()
        client = self.enterContext(closing(_client(endpoint)))
        for error, expected in (
            (NotificationCenterUnavailable, 503),
            (NotificationCenterNotFound, 404),
            (NotificationCenterInvalidRequest, 422),
        ):
            endpoint.reset_mock()
            client.cookies.clear()
            endpoint.attention.side_effect = error("private-sentinel")
            response = client.post(ATTENTION, headers=AUTH, json={"action": "read"})
            self.assertEqual(response.status_code, expected, response.text)
            self.assertNotIn("private-sentinel", response.text)

    def test_unexpected_errors_use_safe_unavailable_response(self):
        endpoint = _endpoint()
        endpoint.background_work.side_effect = RuntimeError("private-sentinel")
        response = _client(endpoint).get(WORK, headers=AUTH)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("private-sentinel", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_batch_attention_requires_an_exact_bounded_cutoff_and_cursor(self):
        endpoint = _endpoint()
        client = _client(endpoint)
        payload = {"action": "read", "through_revision": 70, "before": None}
        response = client.post(BATCH, headers=AUTH, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        endpoint.attention_batch.assert_called_once_with(**payload)
        endpoint.reset_mock()
        for change in (
            {"action": []},
            {"action": "unread"},
            {"through_revision": True},
            {"through_revision": -1},
            {"through_revision": 2**53},
            {"before": "71"},
            {"before": "01"},
            {"before": 20},
            {"before": "0"},
            {"before": "١"},
            {"private": "sentinel"},
        ):
            with self.subTest(change=change):
                response = client.post(BATCH, headers=AUTH, json=payload | change)
                self.assertEqual(response.status_code, 422, response.text)
        for body, expected in (
            ('{"action":"read","action":"dismiss","through_revision":70,"before":null}', 400),
            ("{" + " " * 1024, 413),
            ('{"action":"read"}', 422),
        ):
            response = client.post(BATCH, headers=AUTH, content=body)
            self.assertEqual(response.status_code, expected, response.text)
        response = client.post(BATCH + "?retry=true", headers=AUTH, json=payload)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(endpoint.mock_calls, [])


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
            with select_core_storage(home) as selected:
                provider = selected.conversation_storage()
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
            dismissed = client.get(INBOX + "?attention=dismissed&limit=1", headers=AUTH)
            self.assertEqual(dismissed.status_code, 200, dismissed.text)
            self.assertEqual(
                dismissed.json()["items"][0]["notification_id"], notices[2].notification_id
            )
            unread = client.get(INBOX + "?attention=unread&limit=1", headers=AUTH)
            self.assertEqual(unread.status_code, 200, unread.text)
            self.assertEqual(
                unread.json()["items"][0]["notification_id"], notices[1].notification_id
            )
            batch = client.post(
                BATCH,
                headers=AUTH,
                json={
                    "action": "read",
                    "through_revision": history["revision"],
                    "before": None,
                },
            )
            self.assertEqual(batch.status_code, 200, batch.text)
            self.assertEqual(batch.json()["changed_count"], 2)
            self.assertEqual(batch.json()["unread_count"], 0)
            self.assertIsNone(batch.json()["next_cursor"])
            work = client.get(WORK, headers=AUTH)
            self.assertEqual(work.status_code, 200, work.text)
            self.assertEqual(work.json()["total_count"], 0)
            self.assertEqual(work.json()["items"], [])
            missing = client.post(ATTENTION, json={"action": "read"}, headers=AUTH)
            self.assertEqual(missing.status_code, 404, missing.text)

    def test_attention_acknowledgement_survives_selected_owner_cleanup_failure(self):
        from dataclasses import replace
        from unittest.mock import patch

        from branespace.app.runtime.storage import selection
        from branespace.app.server.features.substrate_inspection.notifications import (
            AppNotificationCenterEndpoint,
        )
        from branespace.app.services.governance.notifications.publication import (
            publish_core_notification,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            selection.initialize_selected_core(home)
            with selection.select_core_storage(home) as selected:
                notice = publish_core_notification(
                    "test.owner",
                    "completed",
                    "Completed",
                    "Safe fact.",
                    storage_provider=selected.conversation_storage(),
                )
            selected = selection.select_core_storage(home)

            def close():
                selected.close()
                raise CoreStorageUnavailable("private native close detail")

            owned = replace(selected, _services=replace(selected._services, close=close))
            with (
                patch.object(selection, "select_core_storage", return_value=owned),
                self.assertLogs(selection.__name__, level="WARNING") as logs,
            ):
                result = AppNotificationCenterEndpoint(app_home=home).attention(
                    notification_id=notice.notification_id, action="read"
                )
            self.assertIsNotNone(result["read_at"])
            self.assertNotIn("private native", " ".join(logs.output))
            with (
                selection.select_core_storage(home) as reopened,
                reopened.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                stored = session.notifications.get(notice.notification_id)
                self.assertEqual(stored.read_at, result["read_at"])


def _endpoint():
    endpoint = Mock()
    endpoint.notifications.return_value = {"items": [], "unread_count": 0}
    endpoint.background_work.return_value = {"items": [], "total_count": 0}
    endpoint.attention.return_value = {"notification_id": NOTICE_ID, "read_at": "now"}
    endpoint.attention_batch.return_value = {
        "action": "read",
        "through_revision": 70,
        "changed_count": 50,
        "unread_count": 5,
        "revision": 120,
        "next_cursor": "21",
    }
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
