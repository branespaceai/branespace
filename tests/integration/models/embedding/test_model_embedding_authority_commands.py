from __future__ import annotations

import inspect
import unittest

from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grants,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.models.embedding_invocations import (
    embedding_case,
    revoke_embedding_authority,
)


class ModelEmbeddingAuthorityCommandTests(unittest.TestCase):
    def test_revoke_missing_exact_authority_is_an_idempotent_noop(self) -> None:
        with embedding_case() as fixture:
            result = revoke_embedding_authority(fixture)
            records = read_scoped_permission_grants(
                database_path(fixture.app_home),
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
            )

            self.assertEqual(result.operation, "revoke")
            self.assertEqual(result.status, "revoked")
            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)
            self.assertEqual(records, ())
            self.assertEqual(fixture.provider_call_count, 0)

    def test_public_commands_accept_no_raw_scope_or_fingerprint_overrides(self) -> None:
        expected = {
            "home",
            "storage_provider",
            "caller_plugin_id",
            "provider_id",
            "model_id",
            "command_origin",
            "plugin_source_roots",
            "actor_id",
        }
        forbidden = {
            "authority_scope",
            "authority_scope_digest",
            "provider_plugin_id",
            "provider_class",
            "risk_class",
            "data_egress_class",
            "connection_type_id",
            "vector_space",
            "vector_space_digest",
            "revision_id",
            "dimensions",
        }

        for command in (grant_model_embedding_authority, revoke_model_embedding_authority):
            with self.subTest(command=command.__name__):
                parameters = set(inspect.signature(command).parameters)
                self.assertEqual(parameters, expected)
                self.assertTrue(parameters.isdisjoint(forbidden))


if __name__ == "__main__":
    unittest.main()
