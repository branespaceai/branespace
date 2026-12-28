from __future__ import annotations

import inspect
import unittest
from dataclasses import fields

from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
    revoke_memory_observe_authority,
    revoke_memory_recall_authority,
)


class MemoryOperationAuthorityCommandTests(unittest.TestCase):
    def test_public_wrappers_accept_no_raw_authority_or_database_overrides(self) -> None:
        expected = (
            "storage_provider",
            "home",
            "caller_plugin_id",
            "selection",
            "command_origin",
            "plugin_source_roots",
            "actor_id",
        )
        forbidden_tokens = {
            "artifact",
            "binding",
            "capability",
            "contract",
            "database",
            "digest",
            "facet",
            "operation",
            "provider_plugin",
            "risk",
            "scope",
        }
        for command in (
            grant_memory_observe_authority,
            revoke_memory_observe_authority,
            grant_memory_recall_authority,
            revoke_memory_recall_authority,
        ):
            with self.subTest(command=command.__name__):
                parameters = tuple(inspect.signature(command).parameters)
                self.assertEqual(parameters, expected)
                self.assertFalse(
                    any(
                        token in parameter for parameter in parameters for token in forbidden_tokens
                    )
                )

    def test_authority_result_is_exact_content_free_metadata(self) -> None:
        from branespace.app.services.memory.operation_contracts.dtos import (
            MemoryOperationAuthorityCommandResult,
        )

        self.assertEqual(
            tuple(item.name for item in fields(MemoryOperationAuthorityCommandResult)),
            (
                "app_home",
                "operation",
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "provider_id",
                "provider_plugin_id",
                "participant_ordinal",
                "participant_required",
                "binding_schema_id",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
                "status",
                "already_granted",
                "reactivated",
                "grant_found",
                "already_revoked",
            ),
        )


if __name__ == "__main__":
    unittest.main()
