"""Save/reload request defaults, then inspect and prepare exact captured Run limits."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.defaults import AppAgentRunDefaultsEndpoint
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_web_roles,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    PATH as PROFILE_PATH,
)
from tests.support.http.fakes import FakeAuthorityVerifier

PATH = "/api/v1/agent-run-defaults"


class AgentRunDefaultsRehearsalTests(unittest.TestCase):
    def test_saved_limits_feed_permission_review_and_remain_pinned_after_settings_change(self):
        harness = fixture.FunctionToolProfilePreparationTests.harness(self)
        before = harness.events.list_events()
        origin = "http://127.0.0.1:18873"
        scope = f"app_home:{harness.home}"
        generation = harness.mounted.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        grant_reviews = AppFunctionToolGrantReviews(
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=origin,
        )
        self.addCleanup(grant_reviews.close)
        transport = replace(
            services(grant_reviews, verifier=FakeAuthorityVerifier(authority_scope=scope)),
            agent_run_defaults_endpoint=AppAgentRunDefaultsEndpoint(app_home=harness.home),
        )
        headers = AUTHORIZATION | {
            "Origin": origin,
            "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
        }
        client = TestClient(create_asgi_app(services=transport), headers=headers)
        self.addCleanup(client.close)
        selected = {
            "computer_allowance": 4,
            "delegation_lifetime_seconds": 600,
            "response_operators": None,
        }
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation attempted DNS")):
            absent = client.get(PATH)
            self.assertEqual(absent.status_code, 200)
            self.assertIsNone(absent.json()["revision"])
            saved = client.put(PATH, json={"expected_revision": None, "defaults": selected})
            self.assertEqual(saved.status_code, 200, saved.text)
            # A new application facade reconstructs the canonical saved value.
            reloaded = TestClient(
                create_asgi_app(
                    services=replace(
                        transport,
                        agent_run_defaults_endpoint=AppAgentRunDefaultsEndpoint(
                            app_home=harness.home
                        ),
                    )
                ),
                headers=headers,
            )
            self.addCleanup(reloaded.close)
            capture = reloaded.get(PATH).json()
            self.assertEqual(capture["defaults"], selected)
            changed = reloaded.put(
                PATH,
                json={
                    "expected_revision": capture["revision"],
                    "defaults": selected
                    | {"computer_allowance": 8, "delegation_lifetime_seconds": 1200},
                },
            )
            self.assertEqual(changed.status_code, 200, changed.text)
            limits = {
                key: capture["defaults"][key]
                for key in (
                    "computer_allowance",
                    "delegation_lifetime_seconds",
                )
            }
            review = reloaded.get(
                PROFILE_PATH + "/" + harness.preset.preset_id + "/grant-requirements",
                params={"expected_revision": harness.preset.revision, **limits},
            )
            self.assertEqual(review.status_code, 200, review.text)
            self.assertEqual({key: review.json()[key] for key in limits}, limits)
            self.assertTrue(review.json()["requirements"])
            selectors = fixture.FunctionToolProfilePreparationTests.arguments(self, harness) | {
                **limits,
                "predicate_count": 1,
                "verified_authority_scope": scope,
                "shell_origin": origin,
                "presenter_registry": registry,
                "presenter_session_id": presenter.presenter_session_id,
            }
            with prepare_function_tool_web_roles(**selectors) as prepared:
                policy = prepared.computer.policy
                self.assertEqual({key: policy.payload[key] for key in limits}, limits)
                self.assertEqual(prepared.profile.record, harness.preset)
                final = reloaded.put(
                    PATH,
                    json={
                        "expected_revision": changed.json()["revision"],
                        "defaults": selected | {"computer_allowance": 2},
                    },
                )
                self.assertEqual(final.status_code, 200, final.text)
                prepared.require_current()
                self.assertEqual(prepared.computer.policy, policy)
                self.assertEqual({key: policy.payload[key] for key in limits}, limits)
        added = harness.events.list_events()[len(before) :]
        self.assertEqual([event.event_type for event in added], ["kernel.setting.set"] * 3)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
