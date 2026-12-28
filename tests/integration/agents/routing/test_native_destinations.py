"""Workspace-v5 routing reuses ordinary conversation admission and custody."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.app.services.agents.routing_profiles.candidates import (
    memory_candidate_aliases,
)
from branespace.app.services.agents.runs.core.model_authority import (
    AgentRunModelAuthorityUnavailable,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5 as FAMILY,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.routing import test_submission as routing_fixture
from tests.integration.agents.sessions.http_session_fixtures import route_services
from tests.support.agents.runs.session_service import TEST_COMPUTER_SELECTION_ID


class NativeRoutingDestinationTests(unittest.TestCase):
    def setUp(self):
        self.f = routing_fixture.RoutingSubmissionTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.target = create_sequential_agent_run_composition_preset_v5(
            home=self.f.service.app_home,
            display_name="Weather and illustration Agent",
            agent_provider_id="ai.example.agent.sequential_trusted_host",
            agent_provider_plugin_id="ai.example.agent",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
            memory_mode="disabled",
            memory_plugin_id=None,
            memory_recall_provider_id=None,
            memory_observe_provider_id=None,
            memory_scope_id=None,
            computer_selection_id=TEST_COMPUTER_SELECTION_ID,
            image_generation_provider_id="ai.example.model.image",
            image_generation_provider_plugin_id="ai.example.model",
            image_generation_model_id="image-model",
            web_search_provider_id="ai.example.model.search",
            web_search_provider_plugin_id="ai.example.model",
            web_search_model_id="search-model",
            command_origin="local.cli",
        ).preset
        self.candidate = RoutingProfileCandidate(
            "agent",
            FAMILY,
            self.target.preset_id,
            self.target.revision,
            "Search and generate images",
        )
        self.f.profile.document.candidates = (self.candidate, self.f.candidate)
        self.f.profile.document.fallback_alias = "agent"
        self.f.result = RoutingInvocationResult("selected", target_alias="agent")
        self.presenter = Mock(return_value=self.f.surface["presenter_session_id"])
        self.f.sessions._sequential_control = SimpleNamespace(
            resolve_presenter_session_for_turn_submission=self.presenter
        )
        self.f.command["text_blocks"] = (
            "Find out what the weather forecast for tomorrow in Ostrava, Czech Republic, is, "
            "and then generate an image depicting that forecast.",
        )
        self.f.command["computer_allowance"] = 7
        self.f.command["delegation_lifetime_seconds"] = 120
        self.client = self.enterContext(
            TestClient(
                create_asgi_app(
                    services=replace(
                        route_services(self.f.sessions), routing_submission_endpoint=self.f.owner
                    )
                )
            )
        )
        self.path = f"/api/v1/agent-sessions/{self.f.session}/routing-turns"
        self.headers = {
            "Authorization": "Bearer local-secret",
            "Origin": self.f.surface["shell_origin"],
            "Branespace-Presenter-Session-Id": self.f.surface["presenter_session_id"],
            "Idempotency-Key": "routed-request",
        }

    def submit(self):
        command = self.f.command
        body = {
            name: command[name]
            for name in (
                "router_profile_id",
                "expected_revision",
                "computer_allowance",
                "delegation_lifetime_seconds",
            )
        }
        body["goal"] = [{"type": "text", "text": command["text_blocks"][0]}]
        if "response_construction" in command:
            body["response_construction"] = command["response_construction"]
        result = self.client.post(self.path, headers=self.headers, json=body)
        self.assertEqual(202, result.status_code, result.text)
        return result

    def test_router_memory_labels_require_an_exact_bound_destination_and_skip_basic_reads(self):
        with (
            self.f.service._execution.provider.session(readonly=True) as storage,
            storage.read_snapshot(),
        ):
            record = storage.agent_profile_presets.get(self.target.preset_id)
        memory = replace(
            record.document,
            memory_mode="bound",
            memory_plugin_id="test.memory",
            memory_recall_provider_id="test.recall",
            memory_observe_provider_id="test.observe",
            memory_scope_id="personal",
        )
        session = Mock()
        session.agent_profile_presets.get.return_value = replace(record, document=memory)
        stale = replace(self.candidate, alias="stale", preset_revision="rev_" + "1" * 32)
        aliases = memory_candidate_aliases(
            (self.f.candidate, stale, self.candidate), session=session
        )
        self.assertEqual(aliases, ("agent",))
        session.agent_profile_presets.get.assert_called_once_with(self.target.preset_id)
        session.presets.get.assert_not_called()
        session.agent_profile_presets.get.return_value = record
        self.assertEqual(memory_candidate_aliases((self.candidate,), session=session), ())

    def test_valid_uncertainty_uses_explicit_native_fallback(self):
        self.f.result = RoutingInvocationResult("uncertain")
        self.submit()
        final = self.f.wait()
        self.assertEqual("submitted", final["state"], final)
        with (
            self.f.service._execution.provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertTrue(session.routing_attempts.get(final["attempt_id"]).used_fallback)

    def test_unreadable_authority_is_not_reported_as_a_missing_permission(self):
        self.f.target_authority.side_effect = AgentRunModelAuthorityUnavailable("private detail")
        self.submit()
        final = self.f.wait()
        self.assertEqual("failed", final["state"])
        self.assertEqual("routing_target_authorization_unavailable", final["reason_code"])
        self.assertIsNone(final["submission"])
        self.assertEqual((), self.f.service.get_session(session_id=self.f.session).turns)
        self.presenter.assert_not_called()

    def test_cancelled_classification_never_enters_native_target(self):
        self.submit()
        self.assertTrue(self.f.started.wait(5))
        current = self.f.owner.read_submission(
            session_id=self.f.session, idempotency_key="routed-request", **self.f.surface
        )
        self.f.owner.cancel(
            session_id=self.f.session,
            attempt_id=current["attempt_id"],
            idempotency_key="cancel",
            **self.f.surface,
        )
        final = self.f.wait()
        self.assertEqual("cancelled", final["state"], final)
        self.assertIsNone(final["submission"])
        self.presenter.assert_not_called()

    def test_unavailable_presenter_keeps_unknown_receipt_and_never_replays(self):
        self.presenter.return_value = None
        self.submit()
        final = self.f.wait()
        self.assertEqual("outcome_unknown", final["state"])
        self.assertEqual((), self.f.service.get_session(session_id=self.f.session).turns)
        replay = self.submit()
        self.assertEqual("outcome_unknown", replay.json()["state"])
        self.assertEqual(1, len(self.f.calls))
        self.presenter.assert_called_once()
