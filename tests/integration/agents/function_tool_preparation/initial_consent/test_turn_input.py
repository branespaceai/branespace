"""Initial consent may use only the canonical current turn's submitted goal."""

from __future__ import annotations

import json
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolTurnInputTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.home = self.f.prepared.profile.home

    def input_path(self):
        digest = self.f.turn.submitted_content_object_id
        return self.home / "objects" / "sha256" / digest[:2] / digest

    def test_foreign_goal_cannot_borrow_an_exact_canonical_turn_claim(self):
        before = self.f.owner.harness.events.list_events()
        original = self.f.prepared.prepare_result.plan.payload
        request = json.loads(canonical_json_bytes(original["request"]))
        request["goal"][0]["text"] += "\nThis goal was never submitted."
        prepared = prepare_function_tool_initial_consent(
            profile=self.f.prepared.profile,
            computer=self.f.prepared.computer,
            request=request,
            computer_cwd=original["computer_cwd"],
            computer_predicates=original["computer_predicates"],
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(prepared)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_missing_or_corrupt_input_cannot_supply_initial_authority(self):
        path = self.input_path()
        original = path.read_bytes()
        before = self.f.owner.harness.events.list_events()
        for replacement in (None, b"fixture-corrupt-input"):
            with self.subTest(replacement=replacement):
                if replacement is None:
                    path.unlink()
                else:
                    path.write_bytes(replacement)
                try:
                    with self.assertRaises(FunctionToolInitialConsentUnavailable):
                        capture_function_tool_initial_authority(self.f.prepared)
                    self.assertEqual(self.f.owner.harness.events.list_events(), before)
                finally:
                    path.write_bytes(original)
                    path.chmod(0o600)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_input_after_capture_invalidates_consumption_without_a_run(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        self.input_path().unlink()
        before = self.f.owner.harness.events.list_events()
        result = self.f.consume(approved, authority)
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertIs(
            result.invalidated_challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED
        )
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_input_after_consumption_refuses_launch_and_retains_bound_run(self):
        owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        self.addCleanup(initialized.custody.close)
        self.input_path().unlink()
        before = self.f.owner.harness.events.list_events()
        with self.assertRaisesRegex(RuntimeError, "^function_tool_initial_launch_unavailable$"):
            initialized.custody._claim_for_worker_launch()
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            job_id=initialized.challenge.payload["job_id"],
        )
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["turn_id"], self.f.turn.turn_id)
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_contradictory_content_relation_cannot_supply_initial_authority(self):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            relation = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                target_type="brane",
                target_id=self.f.turn.submitted_message_id,
                relation_types=(CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,),
                limit=2,
            )[0]
            connection.execute("UPDATE relations SET weight = 0.5 WHERE id = ?", (relation.id,))
            connection.commit()
        before = self.f.owner.harness.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.f.prepared)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
