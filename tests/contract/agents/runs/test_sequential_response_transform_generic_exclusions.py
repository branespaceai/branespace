from __future__ import annotations

import unittest

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
)
from tests.contract.agents.runs.generic_exclusion_checks import (
    assert_envelope_denied,
)

CAPABILITY_NAME = AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
UNSUPPORTED_REASON = (
    "agent.run.sequential.response.transform is not available through generic "
    "capability invocation."
)


class SequentialResponseTransformGenericExclusionTests(unittest.TestCase):
    def test_exclusion_targets_only_the_exact_capability(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(CAPABILITY_NAME),
            UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "agent.run.sequential.response.transform.v2",
            "agent.run.sequential.response.transform.custom",
            "agent.run.sequential.response.transforms",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_envelope_denies_before_payload_freezing_or_preflight(self) -> None:
        assert_envelope_denied(self, CAPABILITY_NAME, UNSUPPORTED_REASON)


if __name__ == "__main__":
    unittest.main()
