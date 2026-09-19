from __future__ import annotations

import unittest

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import (
    CommandPolicy,
    CommandPolicyConfigurationError,
    CommandPolicyDenied,
)


class CommandPolicyTests(unittest.TestCase):
    def test_descriptor_requires_name_and_allowed_origin(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "command_name"):
            CommandDescriptor(name=" ", allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,))
        with self.assertRaisesRegex(CommandValidationError, "allowed_origin"):
            CommandDescriptor(name="kernel.plugins.install", allowed_origins=(" ",))
        with self.assertRaisesRegex(CommandValidationError, "allowed_origins"):
            CommandDescriptor(name="kernel.plugins.install", allowed_origins=())

    def test_descriptor_rejects_duplicate_origins(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "duplicate"):
            CommandDescriptor(
                name="kernel.plugins.install",
                allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_CLI_COMMAND_ORIGIN),
            )

    def test_request_requires_command_name_and_origin(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "command_name"):
            CommandRequest(command_name="", origin=LOCAL_CLI_COMMAND_ORIGIN)
        with self.assertRaisesRegex(CommandValidationError, "origin"):
            CommandRequest(command_name="kernel.plugins.install", origin=None)
        with self.assertRaisesRegex(CommandValidationError, "origin"):
            CommandRequest(command_name="kernel.plugins.install", origin=" local.cli ")

    def test_policy_denies_unknown_command(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(command_name="kernel.plugins.activate", origin=LOCAL_CLI_COMMAND_ORIGIN)
        )

        self.assertEqual(
            decision,
            CommandDecision(
                command_name="kernel.plugins.activate",
                origin=LOCAL_CLI_COMMAND_ORIGIN,
                allowed=False,
                reason="unknown command: kernel.plugins.activate.",
            ),
        )

    def test_policy_denies_disallowed_origin(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(command_name="kernel.plugins.install", origin="local.http")
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.command_name, "kernel.plugins.install")
        self.assertEqual(decision.origin, "local.http")
        self.assertEqual(
            decision.reason,
            "command kernel.plugins.install is not allowed from origin local.http.",
        )

    def test_local_http_origin_constant_is_valid_but_not_implicitly_allowed(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.capability_invocations.invoke",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(
                command_name="kernel.capability_invocations.invoke",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.origin, "local.http")

    def test_capability_invocation_policy_allows_local_http_only_for_that_command(
        self,
    ) -> None:
        from branespace.app.services.governance.capabilities.invocation_preflights.queries import (
            CAPABILITY_INVOCATION_COMMAND_POLICY,
        )

        allowed = CAPABILITY_INVOCATION_COMMAND_POLICY.decide(
            CommandRequest(
                command_name="kernel.capability_invocations.invoke",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )
        denied = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        ).decide(
            CommandRequest(
                command_name="kernel.plugins.install",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )

        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertFalse(denied.allowed)

    def test_policy_allows_listed_origin(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(
                command_name="kernel.plugins.install",
                origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "command origin allowed.")

    def test_require_allowed_raises_for_denied_command(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        with self.assertRaisesRegex(
            CommandPolicyDenied,
            "command kernel.plugins.install is not allowed from origin local.http",
        ):
            policy.require_allowed(
                CommandRequest(command_name="kernel.plugins.install", origin="local.http")
            )

    def test_policy_rejects_duplicate_descriptors(self) -> None:
        descriptor = CommandDescriptor(
            name="kernel.plugins.install",
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        )

        with self.assertRaisesRegex(CommandPolicyConfigurationError, "duplicate command"):
            CommandPolicy(descriptors=(descriptor, descriptor))
