from __future__ import annotations

import unittest

from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.services.status.service import StatusService


class StatusServiceTests(unittest.TestCase):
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
