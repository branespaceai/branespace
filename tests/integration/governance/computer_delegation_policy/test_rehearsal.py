"""Policy edits fence future preparation without rewriting its sealed authority."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tool_grants import (
    AppFunctionToolGrantReviews,
)
from branespace.app.server.features.governance.computer_delegation_policy import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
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

PATH = "/api/v1/computer-delegation-policy"


class ComputerDelegationPolicyRehearsalTests(unittest.TestCase):
    def test_tightening_fences_preparation_without_changing_exact_permission_review(self):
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
            computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                storage_provider=select_core_storage(harness.home).conversation_storage()
            ),
        )
        headers = AUTHORIZATION | {
            "Origin": origin,
            "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
        }
        client = TestClient(create_asgi_app(services=transport), headers=headers)
        self.addCleanup(client.close)
        selected = {
            "maximum_computer_allowance": 4,
            "maximum_delegation_lifetime_seconds": 600,
        }
        with patch("socket.getaddrinfo", side_effect=AssertionError("Preparation attempted DNS")):
            absent = client.get(PATH)
            self.assertEqual(absent.status_code, 200)
            self.assertIsNone(absent.json()["revision"])
            saved = client.put(PATH, json={"expected_revision": None, "policy": selected})
            self.assertEqual(saved.status_code, 200, saved.text)
            # A new application facade reconstructs the canonical saved value.
            reloaded = TestClient(
                create_asgi_app(
                    services=replace(
                        transport,
                        computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                            storage_provider=select_core_storage(
                                harness.home
                            ).conversation_storage()
                        ),
                    )
                ),
                headers=headers,
            )
            self.addCleanup(reloaded.close)
            capture = reloaded.get(PATH).json()
            self.assertEqual(capture["policy"], selected)
            changed = reloaded.put(
                PATH,
                json={
                    "expected_revision": capture["revision"],
                    "policy": selected
                    | {
                        "maximum_computer_allowance": 8,
                        "maximum_delegation_lifetime_seconds": 1200,
                    },
                },
            )
            self.assertEqual(changed.status_code, 200, changed.text)
            limits = {
                key: capture["policy"][f"maximum_{key}"]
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
                        "policy": selected | {"maximum_computer_allowance": 2},
                    },
                )
                self.assertEqual(final.status_code, 200, final.text)
                with self.assertRaises(FunctionToolRunRolesUnavailable):
                    prepared.require_current()
                self.assertEqual(prepared.computer.policy, policy)
                self.assertEqual({key: policy.payload[key] for key in limits}, limits)
        added = harness.events.list_events()[len(before) :]
        self.assertEqual([event.event_type for event in added], ["kernel.setting.set"] * 3)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
