from __future__ import annotations

import unittest
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from branespace.app.services.governance.local_access.shell_authority_handoff import (
    InMemoryShellAuthorityHandoffCommand,
)
from branespace.app.services.governance.local_access.trusted_shell_launch import (
    TrustedShellLaunchIssuer,
    TrustedShellLaunchUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterUnavailableError,
)

SHELL_ORIGIN = "http://127.0.0.1:49152"
HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
INITIAL_PRESENTER_CODE = "YmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmJiYmI"


class TrustedShellLaunchIssuerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.command = InMemoryShellAuthorityHandoffCommand(
            authority_token="current-process-bearer",
            handoff_code="a" * 43,
        )
        self.presenter = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/private/tmp/brane-home",
            handoff_code=INITIAL_PRESENTER_CODE,
            utc_now=lambda: datetime(2026, 9, 5, 12, 0, 0, tzinfo=UTC),
        )

    def tearDown(self) -> None:
        self.presenter.close()

    def test_each_explicit_issue_creates_one_independently_redeemable_launch(self) -> None:
        issuer = TrustedShellLaunchIssuer(
            command_handoffs=self.command,
            presenter_handoffs=self.presenter,
            launch_url_builder=lambda command, presenter: (
                f"{SHELL_ORIGIN}/#branespace_handoff={command}"
                f"&branespace_presenter_handoff={presenter}"
            ),
        )

        first = _fragment(issuer.issue_url())
        second = _fragment(issuer.issue_url())

        self.assertNotEqual(first, second)
        for fragment in (first, second):
            command = self.command.redeem(handoff_code=fragment["branespace_handoff"])
            self.assertEqual(command.result_state, "redeemed")
            session = self.presenter.redeem(
                bootstrap=WebShellPresenterBootstrap(
                    handoff_code=fragment["branespace_presenter_handoff"]
                ),
                shell_origin=SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:/private/tmp/brane-home",
                host_generation_id=HOST_GENERATION_ID,
            )
            self.assertEqual(session.shell_origin, SHELL_ORIGIN)

    def test_failed_url_construction_revokes_both_new_handoffs(self) -> None:
        captured: list[tuple[str, str]] = []

        def fail(command: str, presenter: str) -> str:
            captured.append((command, presenter))
            raise RuntimeError("do not disclose")

        issuer = TrustedShellLaunchIssuer(
            command_handoffs=self.command,
            presenter_handoffs=self.presenter,
            launch_url_builder=fail,
        )

        with self.assertRaises(TrustedShellLaunchUnavailableError):
            issuer.issue_url()

        command_code, presenter_code = captured[0]
        self.assertEqual(
            self.command.redeem(handoff_code=command_code).result_state,
            "invalid",
        )
        with self.assertRaises(WebShellPresenterUnavailableError):
            self.presenter.redeem(
                bootstrap=WebShellPresenterBootstrap(handoff_code=presenter_code),
                shell_origin=SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:/private/tmp/brane-home",
                host_generation_id=HOST_GENERATION_ID,
            )

    def test_empty_registries_mint_nothing_until_explicit_issue(self) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="current-process-bearer",
            create_initial_handoff=False,
        )
        presenter = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/private/tmp/brane-home",
            create_initial_handoff=False,
            utc_now=lambda: datetime(2026, 9, 5, 12, 0, 0, tzinfo=UTC),
        )
        issuer = TrustedShellLaunchIssuer(
            command_handoffs=command,
            presenter_handoffs=presenter,
            launch_url_builder=lambda command_code, presenter_code: (
                f"{SHELL_ORIGIN}/#branespace_handoff={command_code}"
                f"&branespace_presenter_handoff={presenter_code}"
            ),
        )
        try:
            with self.assertRaisesRegex(Exception, "handoff is unavailable"):
                _ = command.handoff_code
            with self.assertRaises(WebShellPresenterUnavailableError):
                _ = presenter.handoff_code

            fragment = _fragment(issuer.issue_url())

            self.assertEqual(
                command.redeem(handoff_code=fragment["branespace_handoff"]).result_state,
                "redeemed",
            )
            session = presenter.redeem(
                bootstrap=WebShellPresenterBootstrap(
                    handoff_code=fragment["branespace_presenter_handoff"]
                ),
                shell_origin=SHELL_ORIGIN,
                actor_id="local.node.operator",
                authority_scope="app_home:/private/tmp/brane-home",
                host_generation_id=HOST_GENERATION_ID,
            )
            self.assertEqual(session.shell_origin, SHELL_ORIGIN)
        finally:
            issuer.close()
            presenter.close()


def _fragment(url: str) -> dict[str, str]:
    values = parse_qs(urlsplit(url).fragment, strict_parsing=True)
    return {key: items[0] for key, items in values.items()}


if __name__ == "__main__":
    unittest.main()
