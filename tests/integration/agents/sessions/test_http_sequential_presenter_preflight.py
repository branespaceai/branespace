from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    PATH,
    route_app,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    configured_service,
)

SHELL_ORIGIN = "http://127.0.0.1:5173"
REQUEST_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000148"
CURRENT_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000149"
ROTATED_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000150"


class HttpSequentialPresenterPreflightTests(unittest.TestCase):
    def test_unavailable_presenter_rejects_before_acceptance_and_exact_retry_is_stable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.sequential_trusted_host",
                agent_provider_plugin_id="ai.example.agent",
                model_provider_id="ai.example.model.default",
                model_provider_plugin_id="ai.example.model",
                model_id="example-model",
                memory_mode="bound",
                memory_plugin_id="ai.example.memory",
                memory_recall_provider_id="ai.example.memory.recall",
                memory_observe_provider_id="ai.example.memory.observe",
                memory_scope_id="default",
                computer_selection_id=TEST_COMPUTER_SELECTION_ID,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                command_origin="local.cli",
            ).preset
            control = _PresenterControl()
            endpoint = AppAgentSessionEndpoint(
                service=service,
                worker=None,
                sequential_control=control,
            )
            client = TestClient(route_app(endpoint))
            created = client.post(
                PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "presenter-preflight-create"},
                json={},
            )
            session_id = created.json()["session"]["session_id"]
            body = {
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "sequential_preset_id": sequential.preset_id,
                "sequential_preset_revision": sequential.revision,
                "model_id": None,
                "goal": [{"type": "text", "text": "Create a legacy C++ hello world."}],
            }
            headers = {
                **AUTHORIZATION,
                "Idempotency-Key": "presenter-preflight-submit",
                "Origin": SHELL_ORIGIN,
                "Branespace-Presenter-Session-Id": REQUEST_PRESENTER_SESSION_ID,
            }

            unavailable = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json=body,
            )
            after_rejection = service.get_session(session_id=session_id)

            control.current_presenter_session_id = CURRENT_PRESENTER_SESSION_ID
            accepted = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json=body,
            )
            control.current_presenter_session_id = None
            duplicate = client.post(
                f"{PATH}/{session_id}/turns",
                headers=headers,
                json=body,
            )
            changed_selector = client.post(
                f"{PATH}/{session_id}/turns",
                headers={
                    **headers,
                    "Branespace-Presenter-Session-Id": ROTATED_PRESENTER_SESSION_ID,
                },
                json=body,
            )
            fresh_unavailable = client.post(
                f"{PATH}/{session_id}/turns",
                headers={
                    **headers,
                    "Idempotency-Key": "presenter-preflight-fresh-submit",
                },
                json=body,
            )
            claimed = service.claim_next_turn(generation_id="00000000-0000-4000-8000-000000000151")
            reopened = service.get_session(session_id=session_id)

        self.assertEqual(unavailable.status_code, 503, unavailable.text)
        self.assertIn(
            "browser approval session is unavailable or about to expire", unavailable.text
        )
        self.assertEqual(after_rejection.summary.turn_count, 0)
        self.assertEqual(after_rejection.turns, ())
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertFalse(accepted.json()["duplicate"])
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(
            duplicate.json()["turn"]["turn_id"],
            accepted.json()["turn"]["turn_id"],
        )
        self.assertEqual(changed_selector.status_code, 422, changed_selector.text)
        self.assertIn("idempotency key was already used", changed_selector.text)
        self.assertEqual(fresh_unavailable.status_code, 503, fresh_unavailable.text)
        self.assertIn(
            "browser approval session is unavailable or about to expire",
            fresh_unavailable.text,
        )
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(
            claimed.web_presenter_session_id,
            REQUEST_PRESENTER_SESSION_ID,
        )
        self.assertEqual(reopened.summary.turn_count, 1)
        self.assertEqual(
            control.calls,
            [
                (
                    REQUEST_PRESENTER_SESSION_ID,
                    SHELL_ORIGIN,
                    AUTHORITY_SCOPE,
                ),
                (
                    REQUEST_PRESENTER_SESSION_ID,
                    SHELL_ORIGIN,
                    AUTHORITY_SCOPE,
                ),
                (
                    REQUEST_PRESENTER_SESSION_ID,
                    SHELL_ORIGIN,
                    AUTHORITY_SCOPE,
                ),
            ],
        )


class _PresenterControl:
    def __init__(self) -> None:
        self.current_presenter_session_id: str | None = None
        self.calls: list[tuple[str, str, str]] = []

    def resolve_presenter_session_for_turn_submission(
        self,
        *,
        web_presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
        delegation_lifetime_seconds: int,
    ) -> str | None:
        assert delegation_lifetime_seconds == 1800
        self.calls.append((web_presenter_session_id, shell_origin, authority_scope))
        return self.current_presenter_session_id

    def challenge_id_for_turn(self, *, turn_id: str) -> str | None:
        del turn_id
        return None


if __name__ == "__main__":
    unittest.main()
