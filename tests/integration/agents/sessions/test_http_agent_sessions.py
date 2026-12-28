from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.server.features.agents.agent_sessions import (
    AppAgentSessionEndpoint,
)
from branespace.app.services.artifacts import import_artifact
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    _create_session,
    _headers,
    _http_service,
    _SequentialControl,
    _text_turn,
)


class HttpDurableAgentSessionTests(unittest.TestCase):
    def test_contextual_turn_accepts_and_reopens_exact_confirmed_attachment_selectors(
        self,
    ) -> None:
        with _http_service() as (service, preset, open_client):

            def import_png(content: bytes, display_name: str):
                return import_artifact(
                    home=service.app_home,
                    plugin_source_roots=(Path(__file__).resolve().parents[4] / "plugins",),
                    content=content,
                    display_name=display_name,
                    media_type="image/png",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )

            imported = import_png(b"exact http attachment", "diagram.png")
            foreign = import_png(b"foreign http attachment", "foreign.png")
            client = open_client()
            created = _create_session(client, "contextual-http-create")
            session_id = created.json()["session"]["session_id"]
            selector = {
                "position": 1,
                "artifact_id": imported.artifact_id,
                "artifact_version_id": imported.version_id,
                "content_object_id": imported.content_object_id,
                "display_name": imported.display_name,
                "media_type": imported.media_type,
                "size_bytes": imported.content_size_bytes,
            }

            def submit(key: str, *, confirmed: bool):
                return client.post(
                    f"{PATH}/{session_id}/turns",
                    headers=_headers(key),
                    json={
                        **_text_turn(preset, "Inspect the diagram."),
                        "attachments": [selector],
                        "attachment_egress_confirmed": confirmed,
                    },
                )

            unconfirmed = submit("contextual-http-unconfirmed", confirmed=False)
            submitted = submit("contextual-http-confirmed", confirmed=True)
            reopened = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)
            turn_id = submitted.json()["turn"]["turn_id"]
            content_url = (
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{imported.version_id}/content"
            )
            content = client.get(content_url, headers=AUTHORIZATION)
            foreign_artifact = client.get(
                f"{PATH}/{session_id}/turns/{turn_id}/artifacts/{foreign.version_id}/content",
                headers=AUTHORIZATION,
            )
            foreign_session = client.get(
                f"{PATH}/00000000-0000-4000-8000-000000000000/turns/{turn_id}/artifacts/"
                f"{imported.version_id}/content",
                headers=AUTHORIZATION,
            )
            unauthenticated = client.get(content_url)
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers=_headers("contextual-http-content-archive"),
            )
            archived_content = client.get(content_url, headers=AUTHORIZATION)

        self.assertEqual(unconfirmed.status_code, 422, unconfirmed.text)
        self.assertNotIn("exact http attachment", unconfirmed.text)
        self.assertEqual(submitted.status_code, 202, submitted.text)
        self.assertEqual(
            submitted.json()["turn"]["attachments"], [{**selector, "is_first_appearance": True}]
        )
        self.assertTrue(submitted.json()["turn"]["attachment_egress_confirmed"])
        self.assertEqual(
            reopened.json()["turns"][0]["attachments"], [{**selector, "is_first_appearance": True}]
        )
        self.assertTrue(reopened.json()["turns"][0]["attachment_egress_confirmed"])
        self.assertEqual(content.status_code, 200, content.text)
        self.assertEqual(content.content, b"exact http attachment")
        self.assertEqual(content.headers["content-type"], "image/png")
        self.assertEqual(content.headers["cache-control"], "no-store")
        self.assertEqual(content.headers["x-content-type-options"], "nosniff")
        self.assertEqual(foreign_artifact.status_code, 404, foreign_artifact.text)
        self.assertEqual(foreign_session.status_code, 404, foreign_session.text)
        self.assertEqual(unauthenticated.status_code, 401, unauthenticated.text)
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived_content.status_code, 404, archived_content.text)

    def test_permanent_deletion_is_archived_only_idempotent_and_absent_afterward(
        self,
    ) -> None:
        with _http_service() as (_, _, open_client):
            client = open_client()
            created = _create_session(client, "http-delete-create")
            session_id = created.json()["session"]["session_id"]
            delete_url = f"{PATH}/{session_id}/delete-permanently"
            rejected = client.post(delete_url, headers=_headers("http-delete-rejected"))
            archived = client.delete(
                f"{PATH}/{session_id}",
                headers=_headers("http-delete-archive"),
            )
            deleted = client.post(delete_url, headers=_headers("http-delete-confirmed"))
            duplicate = client.post(delete_url, headers=_headers("http-delete-confirmed"))
            listed = client.get(f"{PATH}?include_archived=true", headers=AUTHORIZATION)
            missing = client.get(f"{PATH}/{session_id}", headers=AUTHORIZATION)

        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(
            deleted.json(),
            {
                "session_id": session_id,
                "deleted": True,
                "duplicate": False,
                "content_cleanup_pending": False,
            },
        )
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(listed.json()["sessions"], [])
        self.assertEqual(missing.status_code, 404, missing.text)

    def test_turn_sequential_challenge_is_scoped_to_an_existing_session_turn(self) -> None:
        with _http_service() as (service, preset, open_client):
            control = _SequentialControl()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                sequential_control=control,
            )
            client = open_client(endpoint)
            created = _create_session(client, "challenge-create")
            session_id = created.json()["session"]["session_id"]
            submitted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=_headers("challenge-submit"),
                json=_text_turn(preset, "Use a computer tool."),
            )
            turn_id = submitted.json()["turn"]["turn_id"]

            url = f"{PATH}/{session_id}/turns/{turn_id}/sequential-challenge"
            inactive = client.get(url, headers=AUTHORIZATION)
            control.challenge_ids[turn_id] = "challenge-exact"
            active = client.get(url, headers=AUTHORIZATION)
            unauthenticated = client.get(url)
            wrong_session = client.get(
                f"{PATH}/00000000-0000-4000-8000-000000000000/turns/{turn_id}/sequential-challenge",
                headers=AUTHORIZATION,
            )

        self.assertEqual(inactive.status_code, 200, inactive.text)
        self.assertEqual(
            inactive.json(),
            {
                "schema_id": "conversation.turn.sequential_challenge.v1",
                "schema_version": 1,
                "state": "none",
                "challenge_id": None,
            },
        )
        self.assertEqual(active.status_code, 200, active.text)
        self.assertEqual(active.json()["state"], "active")
        self.assertEqual(active.json()["challenge_id"], "challenge-exact")
        self.assertEqual(active.headers["cache-control"], "no-store")
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(wrong_session.status_code, 404)


if __name__ == "__main__":
    unittest.main()
