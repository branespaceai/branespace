from __future__ import annotations

import unittest

from branespace.app.services.computer_executions.direct import commands
from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
)
from tests.support.computer.service.fixtures import (
    REQUEST_PATH_MARKER,
    _fixture,
)
from tests.support.computer.service.harnesses import (
    _PreparationHarness,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_prepare_discards_transient_result_on_every_persistence_uncertainty(
        self,
    ) -> None:
        fixture = _fixture()
        for persistence_error in (
            ComputerExecutionPersistenceUnavailableError(),
            ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ),
        ):
            with self.subTest(error_type=type(persistence_error).__name__):
                harness = _PreparationHarness(fixture)
                harness.persistence_error = persistence_error

                result = harness.prepare()

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.UNAVAILABLE,
                )
                self.assertIsNone(result.prepare_result)
                self.assertEqual(harness.entropy_calls, 1)
                self.assertEqual(harness.events.count("persistence.prepare"), 1)
                rendered = repr(result)
                self.assertNotIn(
                    fixture.token.to_transport_value(),
                    rendered,
                )
                self.assertNotIn(REQUEST_PATH_MARKER, rendered)

    def test_prepare_result_factory_enforces_the_exact_domain_result_type(self) -> None:
        with self.assertRaises(RuntimeError):
            commands._prepare_command_result(  # type: ignore[attr-defined]
                state=PrepareSupervisedComputerCommandState.PREPARED,
                prepare_result=object(),
            )


if __name__ == "__main__":
    unittest.main()
