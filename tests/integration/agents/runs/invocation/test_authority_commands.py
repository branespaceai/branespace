from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import authority_commands
from branespace.app.services.agents.runs.core.authority_commands import (
    AUTHORITY_GRANT_OUTCOME_UNKNOWN_REASON,
    AUTHORITY_REVOKE_OUTCOME_UNKNOWN_REASON,
    AgentRunAuthorityCommandError,
    grant_agent_run_authority,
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
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.grants import PermissionGrantService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.agents.runs.bindings import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    CALLER_PLUGIN_ID,
    MODEL_ID,
    MODEL_PROVIDER_ID,
    prepared_binding,
    runtime_snapshot,
)
from tests.support.substrate.home import initialized_home


class AgentRunAuthorityCommandTests(unittest.TestCase):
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

            with patch_runtime(app_home, runtime_snapshot()):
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
                    patch_runtime(app_home, runtime_snapshot()),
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


def patch_runtime(home, snapshot):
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

    return patch.object(authority_commands, "load_plugin_runtime_providers", side_effect=load)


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
