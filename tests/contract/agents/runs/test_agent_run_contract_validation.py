from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from tests.support.agents.runs.contracts import (
    closed_contract_cases,
)


class AgentRunClosedSchemaRejectionTests(unittest.TestCase):
    def test_every_closed_schema_rejects_wrong_top_level_field_types(self) -> None:
        for name, validator, payload, _required_fields, wrong_types in closed_contract_cases():
            for field_name, wrong_value in wrong_types.items():
                with (
                    self.subTest(contract=name, field=field_name),
                    self.assertRaises(AgentRunContractValidationError),
                ):
                    validator(payload | {field_name: wrong_value})


if __name__ == "__main__":
    unittest.main()
