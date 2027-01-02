"""Explicit skills stay with the selected Web writer and its exact receipt."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.sessions.lifecycle import submission
from branespace.app.services.agents.sessions.runtime.function_tool_web import FunctionToolWebTurn
from branespace.app.services.extensions.management.skills.commands import install_skill_package
from branespace.app.services.extensions.management.skills.packages import new_skill_document
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission_receipt as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolSkillTests(unittest.TestCase):
    def setUp(self):
        harness = profile.FunctionToolProfilePreparationTests.harness

        def stage(owner, **kwargs):
            h = harness(owner, **kwargs)
            installed = install_skill_package(
                home=h.home,
                roots=(h.root,),
                files={
                    "review/SKILL.md": new_skill_document(
                        name="review", description="Review", instructions="Review the request."
                    )
                },
                command_origin="local.cli",
                actor_id=None,
                storage_provider=sqlite_storage_provider(h.home),
            )
            self.skill_id = installed["plugin_id"] + ":review"
            return h

        # Mount after installation to exercise intake independently of live reload.
        self.http = fixture.FunctionToolSubmissionReceiptTests()
        self.http.addCleanup = self.addCleanup
        with patch.object(profile.FunctionToolProfilePreparationTests, "harness", stage):
            self.http.setUp()
        self.sessions = self.http.f.f.f.sessions

    def post(self, text):
        http = self.http
        return http.client.post(
            http.path,
            headers=http.headers,
            json=http.body | {"goal": [{"type": "text", "text": text}]},
        )

    def test_money_and_uppercase_variable_accept_without_skill_discovery(self):
        text = "We have a $100k budget. What fits? $5, $1,000 and $PATH"
        with patch.object(submission, "installed_skills_in_session", side_effect=AssertionError):
            accepted = self.post(text)
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(accepted.json()["turn"]["submitted_text_blocks"], [text])

    def test_qualified_and_short_references_reach_initial_consent_once(self):
        text = f"/review Use ${self.skill_id} and $review"
        accepted = self.post(text)
        self.assertEqual(accepted.status_code, 202)
        turn = accepted.json()["turn"]
        self.assertEqual(turn["submitted_text_blocks"], [text])
        self.assertEqual(self.http.wait_initial(turn["turn_id"])["state"], "prepared")
        self.assertEqual(self.http.read().json()["submission"], accepted.json())
        self.assertEqual(self.post(text).json(), accepted.json())
        self.assertEqual(len(self.sessions.get_session(session_id=self.http.session_id).turns), 1)
        self.assertEqual(self.http.h.requests(), [])

    def test_missing_skill_retains_one_safe_refusal_and_no_turn(self):
        before = self.http.h.events.list_events()
        for text in ("What is $name?", "/word hello"):
            with self.subTest(text=text):
                self.http.headers["Idempotency-Key"] = str(uuid4())
                for response in (self.post(text), self.http.read(), self.post(text)):
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.json(), {"detail": "skill_reference_invalid"})
                    self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.http.h.events.list_events(), before)
        self.assertEqual(self.http.h.requests(), [])
        self.assertEqual(self.sessions.get_session(session_id=self.http.session_id).turns, ())

    def test_unconfirmed_key_never_advertises_a_definite_refusal(self):
        with patch.object(FunctionToolWebTurn, "_submission_key_is_unreserved", return_value=False):
            for response in (self.post("$missing"), self.http.read()):
                self.assertEqual(response.status_code, 503)
                self.assertIn("outcome is unknown", response.json()["detail"])

    def dispatch(self, text):
        queue = AppPendingInputEndpoint(
            home=self.http.h.home,
            session=AppAgentSessionEndpoint(service=self.sessions, worker=None),
            function_tools=self.http.endpoint,
            routing=None,
        )
        self.addCleanup(queue.close)
        sid = self.http.session_id
        queue.enqueue(
            session_id=sid,
            input_id=str(uuid4()),
            mode="queue",
            family="function_tools",
            target_turn_id=None,
            surface=self.http.f.surface,
            submission=self.http.body | {"goal": [{"type": "text", "text": text}]},
        )
        queue._dispatch(queue.service.claim(sid))
        return queue.snapshot(session_id=sid)

    def test_queued_skill_keeps_its_claim(self):
        after = self.dispatch("Use $review")
        self.assertFalse(after["control"]["paused"])
        (turn,) = self.sessions.get_session(session_id=self.http.session_id).turns
        self.assertEqual(after["items"][0]["turn_id"], turn.turn_id)
        self.assertEqual(after["items"][0]["state"], "running")

    def test_invalid_queued_skill_holds_without_claiming_a_turn(self):
        after = self.dispatch("/missing")
        self.assertTrue(after["control"]["paused"])
        self.assertEqual(after["items"][0]["state"], "held")
        self.assertEqual(after["items"][0]["reason"], "skill_reference_invalid")
        self.assertEqual(self.sessions.get_session(session_id=self.http.session_id).turns, ())
