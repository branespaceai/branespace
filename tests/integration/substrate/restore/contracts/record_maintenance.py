"""Portable personal app retry after native record completion cannot publish ready."""

from contextlib import ExitStack
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    capture_record_preparation_intent,
)
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    prepare_record_schema_under_maintenance,
)
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.data_layer.common.transactions.schema_current import (
    maintenance as schema_maintenance,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaPreparationStopped,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.domain_records import test_domain_record_commands as records


def installed_record_plugin(case):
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
    return catalog


def prepare_installed(case, catalog, **options):
    with personal_storage_maintenance(case.home) as custody:
        return prepare_record_schema_under_maintenance(
            home=case.home,
            plugin_id=records.PLUGIN_ID,
            plugin_source_roots=(catalog,),
            custody=custody,
            vault=case.vault,
            **options,
        )


def capture_installed_intent(case, catalog):
    actor_id = "local.http.plugin.lifecycle"
    with personal_storage_runtime(case.home):
        result = activate_plugin(
            home=case.home,
            plugin_source_roots=(catalog,),
            plugin_id=records.PLUGIN_ID,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
            storage_provider=case.selected.conversation_storage(),
        )
        return capture_record_preparation_intent(
            home=case.home,
            plugin_source_roots=(catalog,),
            result=result,
            core_generation_id=str(uuid4()),
            actor_id=actor_id,
            selected_storage=case.selected,
        )


def require_checkpoint_stop_and_resume(case):
    catalog = installed_record_plugin(case)
    intent = capture_installed_intent(case, catalog)
    stopped = []
    resumed = []

    def stop_after_first(completed, total):
        stopped.append((completed, total))
        if completed == 1:
            raise RecordSchemaPreparationStopped("Stop requested by the user.")

    with case.assertRaises(RecordSchemaPreparationStopped):
        prepare_installed(case, catalog, expected_intent=intent, progress=stop_after_first)
    total = stopped[0][1]
    case.assertGreater(total, 1)
    case.assertEqual(stopped, [(0, total), (1, total)])
    receipt = prepare_installed(
        case,
        catalog,
        explicit_resume=True,
        expected_intent=intent,
        progress=lambda completed, total: resumed.append((completed, total)),
    )
    count = resumed[-1][1]
    case.assertGreater(count, 0)
    case.assertEqual(resumed, [(step, count) for step in range(count + 1)])
    case.assertEqual(prepare_installed(case, catalog), receipt)
    with (
        select_core_storage(case.home, vault=case.vault) as replacement,
        replacement.conversation_storage().runtime_session(readonly=True) as session,
        session.read_snapshot(),
    ):
        case.assertIsNotNone(session.events.get_event(receipt.completion_event_id))


def require_long_migration_statement(case, *, dialect):
    """Exercise the migration's actual handle and check an ordinary connection separately."""
    base = f"branespace.data_layer.{dialect}"
    database = import_module(base + ".database.connection")
    preparation = import_module(base + ".extensions.record_preparation")
    statements = None if dialect == "postgresql" else import_module(base + ".database.statements")
    catalog = installed_record_plugin(case)

    def limit_ms(connection):
        if dialect == "oracle":
            return connection.call_timeout
        if dialect == "sqlserver":
            return connection._native.timeout * 1000
        if dialect == "mysql":
            return statements.row(connection, "SELECT @@SESSION.max_execution_time AS ms")["ms"]
        return int(
            connection.execute(
                "SELECT setting FROM pg_settings WHERE name = 'statement_timeout'"
            ).fetchone()["setting"]
        )

    schema = import_module(base + ".database.schema")

    class ClaimObserved(Exception):
        pass

    def verify_initialization(connection, *args):
        case.assertEqual(limit_ms(connection), 0)
        raise ClaimObserved

    # Inspect the real handle after its native lock and before any initialization
    # effect. This test home is already initialized with an installed plugin.
    with (
        personal_storage_maintenance(case.home),
        patch.object(schema, "_claim", side_effect=verify_initialization),
        case.assertRaises(ClaimObserved),
    ):
        case.selected.bootstrap.initialize(case.selected.binding.identity)

    with database.open_connection(case.target.runtime(case.vault)) as ordinary:
        case.assertEqual(limit_ms(ordinary), 5000)
    enter = preparation.SchemaJournal.enter
    observed = []

    def run_statement(journal, *args, **kwargs):
        connection = journal.connection if dialect in {"oracle", "mysql"} else journal._connection
        case.assertEqual(limit_ms(connection), 0)
        if dialect == "oracle":
            statements.execute(connection, "BEGIN DBMS_SESSION.SLEEP(5.2); END;")
        elif dialect == "sqlserver":
            statements.execute(connection, "WAITFOR DELAY '00:00:05.200'")
        elif dialect == "mysql":
            case.assertEqual(statements.row(connection, "SELECT SLEEP(5.2) AS result")["result"], 0)
        else:
            connection.execute("SELECT pg_sleep(5.2)").close()
        observed.append(True)
        return enter(journal, *args, **kwargs)

    with patch.object(preparation.SchemaJournal, "enter", run_statement):
        receipt = prepare_installed(case, catalog)
    case.assertEqual(observed, [True])
    case.assertTrue(receipt.completion_event_id)


def require_interrupted_record_retry(case, *, dialect):
    """Fixture supplies real personal home/selected/target/vault, never fake storage."""
    case.assertIn(dialect, {"postgresql", "mysql", "oracle", "sqlserver"})
    base = "branespace.data_layer." + dialect
    native = import_module(base + ".database.connection")
    preparation = import_module(base + ".extensions.record_preparation")
    statements = None if dialect == "postgresql" else import_module(base + ".database.statements")
    catalog = installed_record_plugin(case)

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
            prepare_installed(case, catalog)
    before, count = facts()
    case.assertEqual(before["complete"], 0)
    with (
        case.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
        case.selected.conversation_storage().runtime_session(readonly=True),
    ):
        case.fail("ordinary runtime admitted an incomplete record profile")
    receipt = prepare_installed(case, catalog)
    after, count_after = facts()
    case.assertEqual((after["complete"], count_after), (1, count))
    case.assertGreater(after["revision"], before["revision"])
    case.assertTrue(receipt.completion_event_id)
    with (
        select_core_storage(case.home, vault=case.vault) as selected,
        selected.conversation_storage().runtime_session(readonly=True),
    ):
        pass


def require_explicit_implicit_ddl_resume(case, *, prefix, conflicting=False):
    """Lose dispatch after the real durable step entry on a private Oracle/MySQL schema."""
    native = import_module(f"branespace.data_layer.{case.dialect}.extensions.record_preparation")
    catalog = installed_record_plugin(case)
    intent = capture_installed_intent(case, catalog)
    execute, attempted = native.execute, []

    def interrupt(connection, statement, *args, **kwargs):
        if statement.startswith(prefix) and not attempted:
            attempted.append(statement)
            if conflicting:
                table = statement.split()[2]
                execute(connection, f"CREATE TABLE {table} (existing_value INTEGER)")
                execute(connection, f"INSERT INTO {table} VALUES (17)")
                connection.commit()
            raise TimeoutError("fixture interrupted schema dispatch")
        return execute(connection, statement, *args, **kwargs)

    with patch.object(native, "execute", side_effect=interrupt), case.assertRaises(TimeoutError):
        prepare_installed(case, catalog, expected_intent=intent)
    case.assertEqual(len(attempted), 1)

    def refuse_ddl(connection, statement, *args, **kwargs):
        if statement.startswith(("CREATE ", "GRANT ", "ALTER ", "DROP ")):
            case.fail("Unconfirmed schema step was repeated without fresh admission")
        return execute(connection, statement, *args, **kwargs)

    with patch.object(native, "execute", side_effect=refuse_ddl):
        with case.assertRaises(RecordSchemaUnavailable):
            prepare_installed(case, catalog, expected_intent=intent)
        if conflicting:
            with case.assertRaises(RecordSchemaUnavailable):
                prepare_installed(case, catalog, explicit_resume=True, expected_intent=intent)
            connection_service = import_module(
                f"branespace.data_layer.{case.dialect}.database.connection"
            )
            with connection_service.open_connection(case.operator) as connection:
                table = attempted[0].split()[2]
                case.assertEqual(
                    native.row(connection, f"SELECT existing_value FROM {table}")["existing_value"],
                    17,
                )
            return

    with patch.object(native, "execute", wraps=execute) as calls:
        receipt = prepare_installed(case, catalog, explicit_resume=True, expected_intent=intent)
    statements = [call.args[1] for call in calls.call_args_list]
    case.assertEqual(statements.count(attempted[0]), 1)
    if prefix == "GRANT ":
        case.assertFalse(any(statement.startswith("CREATE ") for statement in statements))
    with patch.object(native, "execute", side_effect=refuse_ddl):
        case.assertEqual(
            prepare_installed(case, catalog, explicit_resume=True, expected_intent=intent), receipt
        )
