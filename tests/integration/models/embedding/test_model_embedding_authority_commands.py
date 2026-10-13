from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.embedding.authority_commands import (
    ModelEmbeddingAuthorityCommandError,
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grants,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    build_model_embedding_fixture,
)


class ModelEmbeddingAuthorityCommandTests(unittest.TestCase):
    def test_grant_derives_exact_binding_and_persists_only_embedding_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            result = grant_authority(fixture)
            records = read_scoped_permission_grants(
                database_path(fixture.app_home),
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.embed.authority_scope.v1",
                authority_scope_digest=result.authority_scope_digest,
            )

            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.caller_plugin_id, FIXTURE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, MODEL_EMBED_CAPABILITY_NAME)
            self.assertEqual(result.risk_class, "high")
            self.assertEqual(result.provider_id, FIXTURE_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, FIXTURE_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.provider_class, "deterministic_test")
            self.assertEqual(result.model_id, FIXTURE_MODEL_ID)
            self.assertEqual(result.data_egress_class, "none")
            self.assertIsNone(result.connection_type_id)
            self.assertEqual(
                result.vector_space_schema_id,
                "model.embed.vector_space.v1",
            )
            self.assertRegex(result.vector_space_digest, r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(
                result.authority_scope_schema_id,
                "model.embed.authority_scope.v1",
            )
            self.assertRegex(
                result.authority_scope_digest,
                r"^sha256:[0-9a-f]{64}$",
            )
            self.assertEqual(result.status, "active")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)
            self.assertEqual(fixture.provider_call_count, 0)

            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertIs(record.status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertEqual(
                record.authority_scope,
                {
                    "schema_version": 1,
                    "provider": {
                        "provider_id": FIXTURE_PROVIDER_ID,
                        "provider_plugin_id": FIXTURE_PROVIDER_PLUGIN_ID,
                        "provider_class": "deterministic_test",
                    },
                    "model": {"model_id": FIXTURE_MODEL_ID},
                    "vector_space": {
                        "schema_id": "model.embed.vector_space.v1",
                        "digest": result.vector_space_digest,
                    },
                    "data_egress": {"class": "none"},
                    "connection": {"connection_type_id": None},
                },
            )

    def test_grant_revoke_and_reactivation_are_exact_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            first = grant_authority(fixture)
            second = grant_authority(fixture)
            revoked = revoke_authority(fixture)
            revoked_again = revoke_authority(fixture)
            reactivated = grant_authority(fixture)

            self.assertFalse(first.already_granted)
            self.assertTrue(second.already_granted)
            self.assertEqual(second.authority_scope_digest, first.authority_scope_digest)
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertEqual(revoked.status, "revoked")
            self.assertEqual(revoked.authority_scope_digest, first.authority_scope_digest)
            self.assertTrue(revoked_again.grant_found)
            self.assertTrue(revoked_again.already_revoked)
            self.assertFalse(reactivated.already_granted)
            self.assertTrue(reactivated.reactivated)
            self.assertEqual(reactivated.authority_scope_digest, first.authority_scope_digest)
            self.assertEqual(fixture.provider_call_count, 0)

    def test_unknown_model_cannot_create_or_revoke_a_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            for command in (grant_model_embedding_authority, revoke_model_embedding_authority):
                with (
                    self.subTest(command=command.__name__),
                    self.assertRaises(ModelEmbeddingAuthorityCommandError),
                ):
                    command(
                        storage_provider=select_core_storage(
                            fixture.app_home
                        ).conversation_storage(),
                        home=fixture.app_home,
                        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                        provider_id=FIXTURE_PROVIDER_ID,
                        model_id="deterministic.embed.unknown",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        plugin_source_roots=(fixture.plugin_source_root,),
                    )

            records = read_scoped_permission_grants(
                database_path(fixture.app_home),
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
            )
            self.assertEqual(records, ())
            self.assertEqual(fixture.provider_call_count, 0)

    def test_revoke_missing_exact_authority_is_an_idempotent_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_model_embedding_fixture(Path(tmpdir))

            result = revoke_authority(fixture)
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

    def test_non_cli_origin_is_denied_before_home_or_runtime_access(self) -> None:
        with (
            patch(
                "branespace.app.services.models.embedding.authority_commands."
                "load_plugin_runtime_providers"
            ) as load_runtime,
            self.assertRaises(ModelEmbeddingAuthorityCommandError),
        ):
            grant_model_embedding_authority(
                storage_provider=object(),
                home=Path("does-not-exist"),
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                command_origin="local.http",
                plugin_source_roots=(Path("must-not-be-read"),),
            )

        load_runtime.assert_not_called()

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


def grant_authority(fixture):
    return grant_model_embedding_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def revoke_authority(fixture):
    return revoke_model_embedding_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


if __name__ == "__main__":
    unittest.main()
