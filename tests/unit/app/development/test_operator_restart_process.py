"""Disposable real-launch proof of confirmed restart and browser reattachment."""

from __future__ import annotations

import unittest

import httpx

from tests.integration.governance.authority import test_development_shell_recovery as fixture
from tests.unit.app.development import test_development_supervisor_process as process_fixture


class OperatorRestartProcessTests(unittest.TestCase):
    def test_confirmed_restart_replaces_core_and_recovers_same_browser_twice(self):
        proof = fixture.DevelopmentShellRecoveryTests()
        proof.setUp()
        self.addCleanup(proof.doCleanups)
        frozen, executable = process_fixture._frozen_cli(self)
        port, command = process_fixture._serve_command(proof.home, executable)
        errors = []
        process, launches, threads = process_fixture._start_cli(
            self, command, frozen, errors, markers=("Traceback", "ERROR", "CancelledError")
        )
        launch = process_fixture._wait_for_launch(process, launches)
        if launch is None:
            self.fail("disposable Core did not become ready")
        restart = "/api/v1/shell/runtime/restart"
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            proof.pair(client, launch)
            current = proof.renew(client)
            for _ in range(2):
                old = current
                headers = {**fixture.CONTEXT, "Authorization": f"Bearer {old['authority_token']}"}
                body = {"expected_generation_id": old["generation_id"], "confirmed": True}
                response = client.post(restart, headers=headers, json=body)
                self.assertEqual(response.status_code, 202, "confirmed restart rejected")
                self.assertEqual(response.json()["generation_id"], old["generation_id"])
                current = process_fixture._next_generation(proof, client, old, timeout=30)
                self.assertNotEqual(current["generation_id"], old["generation_id"])
                self.assertNotEqual(
                    current["supervisor_lifetime_id"], old["supervisor_lifetime_id"]
                )
                self.assertEqual(current["presenter_session"]["binding_id"], proof.binding_id)
                replay = client.post(restart, headers=headers, json=body)
                self.assertEqual(replay.status_code, 401)
                stale = client.post(
                    restart,
                    headers={
                        **fixture.CONTEXT,
                        "Authorization": f"Bearer {current['authority_token']}",
                    },
                    json=body,
                )
                self.assertEqual(stale.status_code, 409)
                self.assertEqual(proof.renew(client)["generation_id"], current["generation_id"])
        self.assertTrue(launches.empty(), "restart unexpectedly minted another pairing launch")
        process_fixture._stop(process)
        for thread in threads:
            thread.join(timeout=2)
        self.assertEqual(errors, [])
