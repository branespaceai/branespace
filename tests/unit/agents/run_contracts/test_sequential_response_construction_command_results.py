from __future__ import annotations

import unittest
from typing import Any

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AgentRunSequentialDisclosureDisposition,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
)
from tests.unit.agents.run_contracts._sequential_command_result_fixtures import (
    _COMMON_FIELDS,
    _COMMON_REASONS,
    _command_fields,
)

_COMMAND_FIELDS = _COMMON_FIELDS | {"disclosure_disposition", "disclosure"}
_TERMINAL_STATES = frozenset(
    {
        "duplicate_completed",
        "cancelled",
        "failed",
        "succeeded",
        "disclosure_withheld",
        "disclosure_failed",
    }
)
_NOT_REPLAYED = frozenset(
    {
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "already_running",
        "already_terminal",
    }
)
_REASONS = {
    **_COMMON_REASONS,
    "disclosure_withheld": "disclosure_withheld",
    "disclosure_failed": "disclosure_failed",
}


def _disclosure(*, text: str = "released") -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "schema_version": 1,
        "blocks": [{"type": "text", "text": text}],
    }


def _payload(
    state: str,
    *,
    lifecycle_present: bool | None = None,
    lane: str | None = None,
    construction_outcome_unknown: bool = False,
) -> dict[str, Any]:
    fields = _command_fields(
        state,
        start=True,
        lifecycle_present=lifecycle_present,
        reason_code=_REASONS[state],
    )
    if not fields["lifecycle_present"]:
        lane = None
    elif lane is None:
        lane = "not_recorded" if state == "already_running" else "succeeded"

    if state == "succeeded":
        disposition = "released"
        disclosure = _disclosure()
    elif state == "disclosure_withheld":
        disposition, disclosure = "withheld", None
    elif state == "disclosure_failed":
        disposition, disclosure = "failed", None
    elif state == "outcome_unknown" and construction_outcome_unknown:
        disposition, disclosure = "outcome_unknown", None
    elif state in _NOT_REPLAYED:
        disposition, disclosure = "not_replayed", None
    else:
        disposition, disclosure = "not_applicable", None

    return {
        "schema_id": (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID),
        "schema_version": (
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION
        ),
        **fields,
        "disclosure_disposition": disposition,
        "disclosure": disclosure,
        "observation_lane_state": lane,
    }


class SequentialResponseConstructionCommandResultTests(unittest.TestCase):
    def test_outcome_unknown_distinguishes_preconstruction_and_custody_branches(self) -> None:
        preconstruction = parse_agent_run_sequential_response_construction_command_result(
            _payload("outcome_unknown")
        )
        self.assertFalse(preconstruction.lifecycle_present)
        self.assertIs(
            preconstruction.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        )

        in_custody = parse_agent_run_sequential_response_construction_command_result(
            _payload(
                "outcome_unknown",
                lifecycle_present=True,
                construction_outcome_unknown=True,
            )
        )
        self.assertTrue(in_custody.lifecycle_present)
        self.assertIs(
            in_custody.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(in_custody.disclosure)

        invalid = _payload(
            "outcome_unknown",
            construction_outcome_unknown=True,
        )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(invalid)


if __name__ == "__main__":
    unittest.main()
