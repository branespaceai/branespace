from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.sessions.construction.execution import (
    ConversationTurnConstruction,
)
from branespace.app.services.agents.sessions.construction.preparation import (
    seal_conversation_construction,
)
from branespace.app.services.agents.sessions.context.turn_context import turn_binding
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as public_text,
)
from branespace.kernel.domain.agents.sessions import response_construction as contract
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionFailurePolicy,
    ConstructionInitiatorKind,
)
from branespace.kernel.domain.tools.agent.authority import (
    response_construction as function_tools,
)


def _selection(provider_ids=()):
    return {
        "schema_id": public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
        "schema_version": 1,
        "operator_provider_ids": list(provider_ids),
    }


def _stage(ordinal, provider_id):
    return {
        "ordinal": ordinal,
        "provider_id": provider_id,
        "provider_plugin_id": "com.example.response_operators",
        "capability_name": public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        "risk_class": "high",
        "activated_manifest_digest": "sha256:" + "1" * 64,
        "runtime_artifact_revision": "sha256:" + "2" * 64,
        "steward_plugin_id": (
            public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
        ),
        "contract_id": public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "contract_digest": public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        "handler_shape": public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE,
        "configuration_digest": (
            public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
        ),
    }


def _display(provider_ids=()):
    return contract.construction_display(
        selection=_selection(provider_ids),
        stages=[_stage(index, provider_id) for index, provider_id in enumerate(provider_ids, 1)],
    )


def _review():
    return {
        "schema_id": contract.CONSTRUCTION_REVIEW_SCHEMA,
        "schema_version": 1,
        "turn_id": "turn-one",
        "conversation_id": "conversation-one",
        "challenge_id": "review-one",
        "presenter_session_id": "presenter-one",
        "presenter_nonce": "nonce-one",
        "issued_at": "2026-09-20T12:00:00Z",
        "expires_at": "2026-09-20T12:05:00Z",
        "actor_id": "local.node.operator",
        "authority_scope": "local.node",
        "shell_origin": "http://127.0.0.1:5173",
        "run_plan_commitment": "hmac-sha256:" + "3" * 64,
        "construction_display": _display(),
        "plan_commitment": "hmac-sha256:" + "4" * 64,
        "fingerprint": "fingerprint-one",
    }


class ConversationResponseConstructionTests(unittest.TestCase):
    def test_empty_selection_has_distinct_conversation_host_roles(self):
        display = _display()
        self.assertEqual(display["selection"]["operator_provider_ids"], ())
        self.assertEqual(display["stages"], ())
        self.assertNotEqual(display["host_role_revision"], function_tools._ROLE_REVISION)
        for ordinary, tool_role in (
            (contract.CONSTRUCTION_SOURCE, function_tools.CONSTRUCTION_SOURCE),
            (contract.CONSTRUCTION_PORT, function_tools.CONSTRUCTION_PORT),
            (contract.CONSTRUCTION_GATE, function_tools.CONSTRUCTION_GATE),
            (contract.CONSTRUCTION_SINK, function_tools.CONSTRUCTION_SINK),
            (contract.CONSTRUCTION_DISCLOSURE, function_tools.CONSTRUCTION_DISCLOSURE),
            (contract.CONSTRUCTION_PROFILE, function_tools.CONSTRUCTION_PROFILE),
        ):
            with self.subTest(role=ordinary):
                self.assertNotEqual(ordinary, tool_role)
                with self.assertRaises(ValueError):
                    contract.construction_contract(tool_role)
        with self.assertRaises(TypeError):
            display["schema_version"] = 2

    def test_selection_retains_order_and_repeated_provider_stages(self):
        ids = ("com.example.first", "com.example.second", "com.example.first")
        display = _display(ids)
        self.assertEqual(display["selection"]["operator_provider_ids"], ids)
        self.assertEqual(tuple(stage["provider_id"] for stage in display["stages"]), ids)
        self.assertEqual(tuple(stage["ordinal"] for stage in display["stages"]), (1, 2, 3))
        for stages in (
            list(reversed(display["stages"])),
            [_stage(1, ids[1]), _stage(2, ids[0]), _stage(3, ids[2])],
        ):
            with self.subTest(stages=stages), self.assertRaises(ValueError):
                contract.validate_construction_display({**display, "stages": stages})

    def test_display_rejects_omission_unknown_fields_and_wrong_host_roles(self):
        display = _display()
        for changes in (
            {"selection": None},
            {"schema_version": True},
            {"extra": True},
            {"source_adapter_id": function_tools.CONSTRUCTION_SOURCE},
            {"host_role_revision": function_tools._ROLE_REVISION},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                contract.validate_construction_display({**display, **changes})

    def test_authority_binds_every_review_coordinate_and_selected_display(self):
        review = _review()
        baseline = contract.construction_authority_binding(review)
        self.assertEqual(baseline.authority_contract.contract_id, contract.CONSTRUCTION_AUTHORITY)
        for key, value in review.items():
            if key in {"schema_id", "schema_version", "actor_id", "construction_display"}:
                continue
            with self.subTest(key=key):
                changed = contract.construction_authority_binding({**review, key: value + "x"})
                self.assertNotEqual(changed.scope_commitment, baseline.scope_commitment)
        changed = contract.construction_authority_binding(
            {**review, "construction_display": _display(("com.example.first",))}
        )
        self.assertNotEqual(changed.scope_commitment, baseline.scope_commitment)
        initiator = contract.construction_host_initiator_binding(review)
        self.assertEqual(initiator.kind, ConstructionInitiatorKind.HOST)
        self.assertEqual(initiator.initiator_id, "local.node.operator")
        self.assertEqual(initiator.authority, baseline)

    def test_authority_rejects_incomplete_or_foreign_review_envelopes(self):
        review = _review()
        cases = [
            {**review, "schema_id": "foreign.review.v1"},
            {**review, "schema_version": True},
            {**review, "actor_id": "plugin.caller"},
            {**review, "extra": "unbound"},
            {**review, "turn_id": None},
            {**review, "turn_id": ""},
            {**review, "construction_display": {}},
            {key: value for key, value in review.items() if key != "plan_commitment"},
        ]
        for invalid in cases:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                contract.construction_authority_binding(invalid)

    def test_zero_stage_plan_keeps_gate_and_exact_signed_destination(self):
        review = _review()
        checks = []
        prepared = SimpleNamespace(
            require_current=lambda: checks.append("current"),
            display=review["construction_display"],
            preflight=SimpleNamespace(operators=()),
        )
        plan = seal_conversation_construction(
            prepared=prepared, review=review, invocation_id="ordinary-run-one"
        )
        self.assertEqual(checks, ["current"])
        self.assertEqual(plan.operation_id.value, "conversation-response:ordinary-run-one")
        self.assertEqual(plan.stages, ())
        self.assertEqual(plan.gate.adapter.adapter_id, contract.CONSTRUCTION_GATE)
        self.assertEqual(plan.source.adapter.adapter_id, contract.CONSTRUCTION_SOURCE)
        self.assertEqual(plan.source.supported_port_contracts, (plan.port.port_contract,))
        self.assertEqual(plan.sink.adapter.adapter_id, contract.CONSTRUCTION_SINK)
        self.assertEqual(plan.sink.authority, contract.construction_authority_binding(review))
        self.assertEqual(
            plan.sink.destination_scope_commitment, plan.sink.authority.scope_commitment
        )
        self.assertEqual(plan.failure_policy, ConstructionFailurePolicy.WITHHOLD)
        self.assertEqual(
            plan.port.transform_protocol.contract_id,
            public_text.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        )
        self.assertEqual(
            plan.subject_contract.contract_id,
            public_text.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
        )
        with self.assertRaises(ValueError):
            seal_conversation_construction(
                prepared=prepared,
                review={**review, "construction_display": _display(("com.example.first",))},
                invocation_id="ordinary-run-one",
            )

    def test_source_rejects_review_and_run_or_turn_mispairing_before_sealing(self):
        review = _review()
        claimed = SimpleNamespace(
            turn_id=review["turn_id"],
            conversation_id=review["conversation_id"],
            selection=SimpleNamespace(preset_id="preset-one", preset_revision=1),
            conversation_authority_agent_provider_id="agent.provider",
            conversation_authority_agent_provider_plugin_id="agent.plugin",
            accepted_event_id="accepted-one",
            claimed_generation_id="generation-one",
        )
        metadata = {"branespace.conversation_turn.v1": turn_binding(claimed)}
        prepared = SimpleNamespace(
            plan_commitment=review["run_plan_commitment"],
            challenge_packet=SimpleNamespace(
                prepare_request=SimpleNamespace(payload={"request": {"metadata": metadata}})
            ),
        )
        for changes in (
            {"turn_id": "turn-two"},
            {"conversation_id": "conversation-two"},
            {"run_plan_commitment": "hmac-sha256:" + "5" * 64},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ConversationTurnConstruction(
                    home=None,
                    storage_provider=object(),
                    expected_history=None,
                    claimed=claimed,
                    prepared=None,
                    review=SimpleNamespace(plan={**review, **changes}),
                    reviews=None,
                    prepare_result=prepared,
                )
        metadata["branespace.conversation_turn.v1"]["turn_id"] = "turn-two"
        with self.assertRaises(ValueError):
            ConversationTurnConstruction(
                home=None,
                storage_provider=object(),
                expected_history=None,
                claimed=claimed,
                prepared=None,
                review=SimpleNamespace(plan=review),
                reviews=None,
                prepare_result=prepared,
            )

    def test_source_validates_durable_challenge_against_exact_prepare_result(self):
        review = _review()
        claimed = SimpleNamespace(
            turn_id=review["turn_id"], conversation_id=review["conversation_id"]
        )
        prepared = SimpleNamespace(
            plan_commitment=review["run_plan_commitment"],
            challenge_packet=SimpleNamespace(
                challenge_id="initial-challenge-one",
                prepare_request=SimpleNamespace(
                    payload={"request": {"metadata": {"branespace.conversation_turn.v1": {}}}}
                ),
            ),
        )
        module = "branespace.app.services.agents.sessions.construction.execution."
        with (
            patch(module + "turn_binding", return_value={}),
            patch(module + "read_durable_sequential_run_challenge", return_value="durable"),
            patch(
                module + "validate_sequential_run_challenge_prepare_result",
                side_effect=ValueError("mismatched durable Run"),
            ) as validate,
            patch(module + "seal_conversation_construction") as seal,
            self.assertRaisesRegex(ValueError, "mismatched durable Run"),
        ):
            ConversationTurnConstruction(
                home=None,
                storage_provider=object(),
                expected_history=None,
                claimed=claimed,
                prepared=None,
                review=SimpleNamespace(plan=review),
                reviews=None,
                prepare_result=prepared,
            )
        validate.assert_called_once_with("durable", prepare_result=prepared)
        seal.assert_not_called()


if __name__ == "__main__":
    unittest.main()
