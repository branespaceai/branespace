from __future__ import annotations

import unittest
from types import SimpleNamespace

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.live_activity import (
    _locked_inference_coordinate,
    _require_scrubbed_agentic_url,
)

SESSION_ID = "11111111-1111-4111-8111-111111111111"


class _Driver:
    def __init__(self, *, resource_custody: bool = True) -> None:
        self.resource_custody = resource_custody

    def current_url(self) -> str:
        return f"http://127.0.0.1:8765/?session={SESSION_ID}"

    def execute_script(self, script: str) -> object:
        if "branespace_handoff" not in script:
            raise AssertionError("unexpected script")
        return self.resource_custody


class LiveActivityPhaseTests(unittest.TestCase):
    def test_uses_only_the_exact_lock_bound_inference_coordinate(self) -> None:
        digest = "sha256:" + "a" * 64
        context = SimpleNamespace(
            lock={
                "models": {
                    "inference": {
                        "model_id": "qualification-model:fixed",
                        "manifest_sha256": digest,
                    }
                }
            }
        )

        self.assertEqual(
            _locked_inference_coordinate(context),  # type: ignore[arg-type]
            ("qualification-model:fixed", "a" * 64),
        )
        context.lock["models"]["inference"]["manifest_sha256"] = "caller-asserted"
        with self.assertRaisesRegex(WebShellAcceptanceError, "locked inference model"):
            _locked_inference_coordinate(context)  # type: ignore[arg-type]

    def test_requires_one_scrubbed_session_query_and_resource_history(self) -> None:
        browser = SimpleNamespace(driver=_Driver())
        _require_scrubbed_agentic_url(
            browser,  # type: ignore[arg-type]
            origin="http://127.0.0.1:8765",
            session_id=SESSION_ID,
        )

        browser.driver.resource_custody = False
        with self.assertRaisesRegex(WebShellAcceptanceError, "URL custody"):
            _require_scrubbed_agentic_url(
                browser,  # type: ignore[arg-type]
                origin="http://127.0.0.1:8765",
                session_id=SESSION_ID,
            )


if __name__ == "__main__":
    unittest.main()
