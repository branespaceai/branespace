from __future__ import annotations

import unittest

from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
    StatusValidationError,
)
from branespace.kernel.services.status.service import StatusService


class StatusServiceTests(unittest.TestCase):
    def test_status_check_normalizes_string_state(self) -> None:
        check = StatusCheck(name="database", state="pass", detail="reachable")

        status = KernelStatus(checks=(check,))

        self.assertIs(check.state, StatusState.PASS)
        self.assertTrue(status.healthy)

    def test_status_check_rejects_invalid_state(self) -> None:
        with self.assertRaises(StatusValidationError):
            StatusCheck(
                name="database",
                state="passing",  # type: ignore[arg-type]
                detail="reachable",
            )

    def test_kernel_status_rejects_non_status_checks(self) -> None:
        with self.assertRaises(StatusValidationError):
            KernelStatus(checks=("database",))  # type: ignore[arg-type]

    def test_status_is_healthy_when_all_checks_pass(self) -> None:
        service = StatusService(
            probes=[
                StaticProbe(
                    StatusCheck(
                        name="database",
                        state=StatusState.PASS,
                        detail="reachable",
                    )
                ),
                StaticProbe(
                    StatusCheck(
                        name="runtime_tables",
                        state=StatusState.PASS,
                        detail="present",
                    )
                ),
            ]
        )

        status = service.status()

        self.assertTrue(status.healthy)
        self.assertEqual([check.name for check in status.checks], ["database", "runtime_tables"])

    def test_status_is_unhealthy_when_any_check_fails(self) -> None:
        status = KernelStatus(
            checks=(
                StatusCheck(name="database", state=StatusState.PASS, detail="reachable"),
                StatusCheck(name="events", state=StatusState.FAIL, detail="table missing"),
            )
        )

        self.assertFalse(status.healthy)


class StaticProbe:
    def __init__(self, *checks: StatusCheck) -> None:
        self._checks = checks

    def checks(self) -> tuple[StatusCheck, ...]:
        return self._checks


if __name__ == "__main__":
    unittest.main()
