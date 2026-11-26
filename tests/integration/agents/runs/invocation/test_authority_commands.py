from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.core import authority_commands
from branespace.app.services.agents.runs.core.authority_commands import (
    AUTHORITY_GRANT_FAILED_REASON,
    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
    AUTHORITY_REVOKE_FAILED_REASON,
    AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON,
    AgentRunAuthorityCommandError,
    grant_agent_run_authority,
    require_agent_run_authority_command_allowed,
    revoke_agent_run_authority,
)
from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
    RuntimePublicationMetadata,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.grants import PermissionGrantService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.agents.runs.bindings import (
    AGENT_AUTHORITY_SCOPE_DIGEST,
    AGENT_MANIFEST_DIGEST,
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    BINDING_DIGEST,
    CALLER_PLUGIN_ID,
    MODEL_AUTHORITY_SCOPE_DIGEST,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    prepared_binding,
    runtime_snapshot,
)


class AgentRunAuthorityCommandTests(unittest.TestCase):
    def test_grant_writes_only_the_exact_golden_caller_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            snapshot = runtime_snapshot()
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(app_home, snapshot),
            ) as load_runtime:
                result = grant_agent_run_authority(**command_arguments(app_home, resources))

            load_runtime.assert_called_once()
            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, AGENT_RUN_CAPABILITY_NAME)
            self.assertEqual(result.risk_class, "high")
            self.assertEqual(result.agent_provider_id, AGENT_PROVIDER_ID)
            self.assertEqual(result.agent_provider_plugin_id, AGENT_PLUGIN_ID)
            self.assertEqual(result.model_provider_id, MODEL_PROVIDER_ID)
            self.assertEqual(result.model_provider_plugin_id, MODEL_PLUGIN_ID)
            self.assertEqual(result.selected_model_id, MODEL_ID)
            self.assertEqual(result.execution_profile, AGENT_RUN_EXECUTION_PROFILE)
            self.assertEqual(result.binding_digest, BINDING_DIGEST)
            self.assertEqual(result.authority_scope_schema_id, "agent.run.authority_scope.v1")
            self.assertEqual(result.authority_scope_digest, AGENT_AUTHORITY_SCOPE_DIGEST)
            self.assertEqual(
                result.model_authority_scope_schema_id,
                "model.infer.authority_scope.v1",
            )
            self.assertEqual(
                result.model_authority_scope_digest,
                MODEL_AUTHORITY_SCOPE_DIGEST,
            )
            self.assertEqual(result.status, "active")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

            records = scoped_grants(app_home)
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(record.capability_name, AGENT_RUN_CAPABILITY_NAME)
            self.assertIs(record.risk_class, RiskClass.HIGH)
            self.assertEqual(record.authority_scope_schema_id, result.authority_scope_schema_id)
            self.assertEqual(record.authority_scope_digest, result.authority_scope_digest)
            self.assertEqual(record.authority_scope, prepared_binding().authority_scope.payload)
            self.assertFalse(
                any(
                    candidate.caller_plugin_id == AGENT_PLUGIN_ID
                    and candidate.capability_name == MODEL_INFER_CAPABILITY_NAME
                    for candidate in records
                )
            )

    def test_grant_revoke_are_idempotent_and_reactivate_only_the_exact_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(app_home, runtime_snapshot()),
            ):
                first = grant_agent_run_authority(**command_arguments(app_home, resources))
                second = grant_agent_run_authority(**command_arguments(app_home, resources))
                revoked = revoke_agent_run_authority(**command_arguments(app_home, resources))
                revoked_again = revoke_agent_run_authority(**command_arguments(app_home, resources))
                reactivated = grant_agent_run_authority(**command_arguments(app_home, resources))

            self.assertFalse(first.already_granted)
            self.assertTrue(second.already_granted)
            self.assertEqual(second.authority_scope_digest, first.authority_scope_digest)
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertTrue(revoked_again.grant_found)
            self.assertTrue(revoked_again.already_revoked)
            self.assertFalse(reactivated.already_granted)
            self.assertTrue(reactivated.reactivated)
            self.assertEqual(len(scoped_grants(app_home)), 1)
            self.assertIs(scoped_grants(app_home)[0].status, ScopedPermissionGrantStatus.ACTIVE)

    def test_revoke_preserves_provider_model_authority_and_other_agent_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            prepared = prepared_binding()
            grant_scoped_authority(
                app_home,
                caller_plugin_id=AGENT_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                scope_schema_id=prepared.model_authority_scope.schema_id,
                scope_payload=prepared.model_authority_scope.payload,
                scope_digest=prepared.model_authority_scope.digest,
            )

            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(app_home, runtime_snapshot()),
            ):
                exact = grant_agent_run_authority(**command_arguments(app_home, resources))
                other = grant_agent_run_authority(
                    **command_arguments(app_home, resources, model_id="example-model-2")
                )
                revoked = revoke_agent_run_authority(**command_arguments(app_home, resources))

            records = scoped_grants(app_home)
            by_digest = {record.authority_scope_digest: record for record in records}
            self.assertIs(
                by_digest[prepared.model_authority_scope.digest].status,
                ScopedPermissionGrantStatus.ACTIVE,
            )
            self.assertEqual(
                by_digest[prepared.model_authority_scope.digest].caller_plugin_id,
                AGENT_PLUGIN_ID,
            )
            self.assertIs(
                by_digest[exact.authority_scope_digest].status,
                ScopedPermissionGrantStatus.REVOKED,
            )
            self.assertIs(
                by_digest[other.authority_scope_digest].status,
                ScopedPermissionGrantStatus.ACTIVE,
            )
            self.assertEqual(revoked.authority_scope_digest, exact.authority_scope_digest)

    def test_generic_high_risk_grant_is_not_an_exact_agent_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            grant_generic_agent_run(app_home)
            self.assertEqual(scoped_grants(app_home), ())

            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(app_home, runtime_snapshot()),
            ):
                result = revoke_agent_run_authority(**command_arguments(app_home, resources))

            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)
            self.assertEqual(scoped_grants(app_home), ())
            with closing(connect_database(database_path(app_home))) as connection:
                generic = SQLitePermissionGrantStore(connection).get(
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    risk_class=RiskClass.HIGH,
                )
            self.assertIsNotNone(generic)
            assert generic is not None
            self.assertEqual(generic.status.value, "active")

    def test_manifest_drift_requires_a_new_exact_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(app_home, runtime_snapshot()),
            ):
                original = grant_agent_run_authority(**command_arguments(app_home, resources))
            with patch.object(
                authority_commands,
                "load_plugin_runtime_providers",
                side_effect=published_runtime(
                    app_home,
                    runtime_snapshot(
                        agent_manifest_digest="sha256:" + ("9" * 64),
                    ),
                ),
            ):
                drifted = grant_agent_run_authority(**command_arguments(app_home, resources))

            self.assertEqual(AGENT_MANIFEST_DIGEST, "sha256:" + ("1" * 64))
            self.assertNotEqual(drifted.binding_digest, original.binding_digest)
            self.assertNotEqual(
                drifted.authority_scope_digest,
                original.authority_scope_digest,
            )
            self.assertFalse(drifted.already_granted)
            records = scoped_grants(app_home)
            self.assertEqual(len(records), 2)
            self.assertTrue(
                all(record.status is ScopedPermissionGrantStatus.ACTIVE for record in records)
            )

    def test_non_cli_origin_short_circuits_before_derivation_for_both_commands(self) -> None:
        def roots_that_must_not_be_read():
            raise AssertionError("plugin roots must not be read")
            yield Path("unreachable")

        for command in (grant_agent_run_authority, revoke_agent_run_authority):
            with (
                self.subTest(command=command.__name__),
                patch.object(authority_commands, "derive_agent_run_authority") as derive,
                self.assertRaisesRegex(
                    AgentRunAuthorityCommandError,
                    "not allowed from origin local.http",
                ),
            ):
                command(
                    home=None,
                    storage_provider=object(),
                    caller_plugin_id="",
                    agent_provider_id="",
                    model_provider_id="",
                    model_id="",
                    command_origin="local.http",
                    plugin_source_roots=roots_that_must_not_be_read(),
                )
            derive.assert_not_called()

    def test_only_exact_authority_command_names_are_cli_allowed(self) -> None:
        require_agent_run_authority_command_allowed(
            AGENT_RUN_AUTHORITY_GRANT_COMMAND,
            LOCAL_CLI_COMMAND_ORIGIN,
            None,
        )
        require_agent_run_authority_command_allowed(
            AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
            LOCAL_CLI_COMMAND_ORIGIN,
            None,
        )
        with self.assertRaisesRegex(AgentRunAuthorityCommandError, "unknown command"):
            require_agent_run_authority_command_allowed(
                "kernel.agent_runs.authority.generic",
                LOCAL_CLI_COMMAND_ORIGIN,
                None,
            )

    def test_transaction_outcome_unknown_is_fixed_and_not_misclassified(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            for command, method_name, expected_reason in (
                (
                    grant_agent_run_authority,
                    "grant_with_prior_status_in_current_transaction",
                    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
                ),
                (
                    revoke_agent_run_authority,
                    "revoke_in_current_transaction",
                    AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON,
                ),
            ):
                with (
                    self.subTest(command=command.__name__),
                    patch.object(
                        authority_commands,
                        "load_plugin_runtime_providers",
                        side_effect=published_runtime(app_home, runtime_snapshot()),
                    ),
                    patch.object(
                        ScopedPermissionGrantService,
                        method_name,
                        side_effect=TransactionCommitOutcomeUnknownError("raw transaction detail"),
                    ) as mutation,
                    self.assertRaises(AgentRunAuthorityCommandError) as raised,
                ):
                    command(**command_arguments(app_home, resources))

                self.assertEqual(str(raised.exception), expected_reason)
                self.assertNotIn("raw transaction detail", str(raised.exception))
                self.assertIsInstance(
                    raised.exception.__cause__,
                    TransactionCommitOutcomeUnknownError,
                )
                mutation.assert_called_once()

    def test_database_failures_are_fixed_and_do_not_expose_driver_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            app_home = initialized_home(tmpdir)
            for command, method, expected_reason in (
                (
                    grant_agent_run_authority,
                    "grant_with_prior_status_in_current_transaction",
                    AUTHORITY_GRANT_FAILED_REASON,
                ),
                (
                    revoke_agent_run_authority,
                    "revoke_in_current_transaction",
                    AUTHORITY_REVOKE_FAILED_REASON,
                ),
            ):
                with (
                    self.subTest(command=command.__name__),
                    patch.object(
                        authority_commands,
                        "load_plugin_runtime_providers",
                        side_effect=published_runtime(app_home, runtime_snapshot()),
                    ),
                    patch.object(
                        ScopedPermissionGrantService,
                        method,
                        side_effect=ConversationStorageError("PRIVATE_DATABASE_DETAIL"),
                    ),
                    self.assertRaises(AgentRunAuthorityCommandError) as raised,
                ):
                    command(**command_arguments(app_home, resources))

                self.assertEqual(str(raised.exception), expected_reason)
                self.assertNotIn("PRIVATE_DATABASE_DETAIL", str(raised.exception))


def published_runtime(home, snapshot):
    def load(*, storage_provider, **arguments):
        from dataclasses import replace

        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(None)
            cursor = session.preparation_changes.read(runtime_only=True).cursor
        snapshot.active_capabilities.seal()
        return replace(
            snapshot,
            _publication_metadata=RuntimePublicationMetadata(
                cursor=cursor,
                home=home.resolve(),
                storage_provider=storage_provider,
                source_records=(),
                source_errors=(),
                source_conflicts=(),
                releases=(),
                activation_namespace=(),
                activation_candidates=(),
                history=history,
            ),
        )

    return load


def initialized_home(tmpdir: str) -> Path:
    app_home = Path(tmpdir) / "home"
    initialize_selected_core(app_home)
    return app_home


def command_arguments(
    app_home: Path, resources: ExitStack, *, model_id: str = MODEL_ID
) -> dict[str, object]:
    return {
        "home": app_home,
        "storage_provider": resources.enter_context(
            select_core_storage(app_home)
        ).conversation_storage(),
        "caller_plugin_id": CALLER_PLUGIN_ID,
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "model_id": model_id,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (),
        "actor_id": "local-user",
    }


def scoped_grants(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteScopedPermissionGrantStore(connection).list_grants()


def grant_scoped_authority(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    scope_schema_id: str,
    scope_payload,
    scope_digest: str,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope_schema_id,
            authority_scope=scope_payload,
            authority_scope_digest=scope_digest,
            actor_id="test-user",
        )


def grant_generic_agent_run(app_home: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            actor_id="test-user",
        )


if __name__ == "__main__":
    unittest.main()
