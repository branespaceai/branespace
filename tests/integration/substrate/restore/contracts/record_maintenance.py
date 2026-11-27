"""Portable personal app retry after native record completion cannot publish ready."""

from contextlib import ExitStack
from importlib import import_module
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    prepare_record_schema_under_maintenance,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.common.transactions.schema_current import (
    maintenance as schema_maintenance,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.domain_records import test_domain_record_commands as records


def require_interrupted_record_retry(case, *, dialect):
    """Fixture supplies real personal home/selected/target/vault, never fake storage."""
    case.assertIn(dialect, {"postgresql", "mysql", "oracle", "sqlserver"})
    base = "branespace.data_layer." + dialect
    native = import_module(base + ".database.connection")
    preparation = import_module(base + ".extensions.record_preparation")
    statements = None if dialect == "postgresql" else import_module(base + ".database.statements")
    catalog = case.home / "record_retry_catalog"
    records._write_plugin(catalog)
    values = dict(
        home=case.home,
        plugin_source_roots=(catalog,),
        plugin_id=records.PLUGIN_ID,
        command_origin="local.cli",
        storage_provider=case.selected.conversation_storage(),
    )
    install_plugin(**values)
    enable_plugin(**values)

    def prepare():
        with personal_storage_maintenance(case.home) as custody:
            return prepare_record_schema_under_maintenance(
                home=case.home,
                plugin_id=records.PLUGIN_ID,
                plugin_source_roots=(catalog,),
                custody=custody,
                vault=case.vault,
            )

    def facts():
        with native.open_connection(
            case.target.operator(case.vault),
            **({"readonly": True} if dialect in {"postgresql", "oracle"} else {}),
        ) as connection:

            def read(source):
                return (
                    connection.execute(source).fetchone()
                    if statements is None
                    else statements.row(connection, source)
                )

            head = read("SELECT revision,complete FROM core_schema_current")
            count = read("SELECT COUNT(*) AS total FROM events")["total"]
            return dict(head), count

    def fail(*args, **kwargs):
        raise RecordSchemaUnavailable("fixture final record verification failure")

    with ExitStack() as stack:
        stack.enter_context(patch.object(schema_maintenance, "complete_profile_change", fail))
        if hasattr(preparation, "complete_profile_change"):
            stack.enter_context(patch.object(preparation, "complete_profile_change", fail))
        with case.assertRaisesRegex(RecordSchemaUnavailable, "fixture final record verification"):
            prepare()
    before, count = facts()
    case.assertEqual(before["complete"], 0)
    with (
        case.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
        case.selected.conversation_storage().runtime_session(readonly=True),
    ):
        case.fail("ordinary runtime admitted an incomplete record profile")
    receipt = prepare()
    after, count_after = facts()
    case.assertEqual((after["complete"], count_after), (1, count))
    case.assertGreater(after["revision"], before["revision"])
    case.assertTrue(receipt.completion_event_id)
    with (
        select_core_storage(case.home, vault=case.vault) as selected,
        selected.conversation_storage().runtime_session(readonly=True),
    ):
        pass
