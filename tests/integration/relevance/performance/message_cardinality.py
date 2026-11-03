"""Shared assertions for explicitly provisioned native counter fixtures.

The caller owns disposable initialization, native migration/backfill, snapshot
configuration, artifact freezing and cleanup. This helper uses real native SQL;
it never substitutes an engine or patches privileges/catalog observations.
"""

from importlib import import_module
from uuid import uuid4

from branespace.data_layer.transactions.message_source_facts import (
    decode_message_source_facts,
    message_source_statement,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def _execute(connection, dialect, statement, parameters=None):
    if dialect == "postgresql":
        connection.execute(statement, parameters).close()
    else:
        import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
            connection, statement, parameters
        )


def _row(connection, dialect, statement, parameters=None):
    if dialect == "postgresql":
        with connection.execute(statement, parameters) as cursor:
            return cursor.fetchone()
    return import_module(f"branespace.data_layer.{dialect}.database.statements").row(
        connection, statement, parameters
    )


def _bind(dialect, name):
    return f":{name}" if dialect == "oracle" else f"%({name})s"


def _begin(connection, dialect):
    statement = {
        "postgresql": "BEGIN",
        "mysql": "START TRANSACTION",
        "oracle": "SET TRANSACTION READ WRITE",
        "sqlserver": "BEGIN TRANSACTION",
    }[dialect]
    _execute(connection, dialect, statement)


def _facts(connection, dialect):
    return decode_message_source_facts(_row(connection, dialect, message_source_statement(dialect)))


def _commit(connection, dialect):
    if dialect == "sqlserver":
        _execute(connection, dialect, "COMMIT TRANSACTION")
    else:
        connection.commit()


def _rollback(connection, dialect):
    if dialect == "sqlserver":
        _execute(connection, dialect, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
    else:
        connection.rollback()


def _savepoint(connection, dialect, *, rollback=False):
    if dialect == "sqlserver":
        statement = (
            "ROLLBACK TRANSACTION counter_sample" if rollback else "SAVE TRANSACTION counter_sample"
        )
    else:
        statement = (
            "ROLLBACK TO SAVEPOINT counter_sample" if rollback else "SAVEPOINT counter_sample"
        )
        if dialect == "oracle" and rollback:
            statement = "ROLLBACK TO counter_sample"
    _execute(connection, dialect, statement)


def verify_native_projection(test, *, dialect, runtime, operator):
    """Prove native deltas, protection, rollback and corrupt-state behavior.

    runtime/operator are zero-argument contextmanager factories. The database
    must be a disposable current-schema fixture with at least one canonical
    event. Returned metadata is content-free and is not release evidence.
    """
    driver, name = {
        "postgresql": ("psycopg", "Error"),
        "mysql": ("pymysql", "MySQLError"),
        "oracle": ("oracledb", "Error"),
        "sqlserver": ("pyodbc", "Error"),
    }[dialect]
    native_error = getattr(import_module(driver), name)
    conversation = str(uuid4())
    where = " WHERE conversation_id=" + _bind(dialect, "conversation")
    selection = {"conversation": conversation}
    eligible = "TRUE" if dialect == "postgresql" else "1"
    ineligible = "FALSE" if dialect == "postgresql" else "0"
    with runtime() as connection:
        initial = _facts(connection, dialect)
        event = _row(connection, dialect, "SELECT MAX(sequence) AS sequence FROM events")
        test.assertGreater(event["sequence"], 0)
        _begin(connection, dialect)
        for _ in range(3):
            values = dict(
                message=str(uuid4()),
                conversation=conversation,
                turn=str(uuid4()),
                content=str(uuid4()),
                sequence=event["sequence"],
            )
            columns = (
                "message_id,conversation_id,turn_id,content_object_id,role,eligible,"
                "source_event_sequence,changed_event_sequence"
            )
            bindings = ",".join(
                _bind(dialect, key) for key in ("message", "conversation", "turn", "content")
            )
            statement = (
                "INSERT INTO conversation_relevance_messages("
                + columns
                + ") VALUES("
                + bindings
                + ",'user',"
                + eligible
                + ","
                + _bind(dialect, "sequence")
                + ","
                + _bind(dialect, "sequence")
                + ")"
            )
            _execute(connection, dialect, statement, values)
        _commit(connection, dialect)
        seeded = _facts(connection, dialect)
        test.assertEqual(seeded.eligible_count, initial.eligible_count + 3)
        test.assertGreater(seeded.projection_revision, initial.projection_revision)
        _begin(connection, dialect)
        _execute(
            connection,
            dialect,
            "UPDATE conversation_relevance_messages SET eligible=" + ineligible + where,
            selection,
        )
        changed = _facts(connection, dialect)
        test.assertEqual(changed.eligible_count, initial.eligible_count)
        test.assertEqual(
            (changed.corpus_revision, changed.source_event_sequence),
            (seeded.corpus_revision, seeded.source_event_sequence),
        )
        _savepoint(connection, dialect)
        _execute(
            connection,
            dialect,
            "UPDATE conversation_relevance_messages SET eligible=" + eligible + where,
            selection,
        )
        test.assertEqual(_facts(connection, dialect).eligible_count, seeded.eligible_count)
        _savepoint(connection, dialect, rollback=True)
        test.assertEqual(_facts(connection, dialect), changed)
        _rollback(connection, dialect)
        test.assertEqual(_facts(connection, dialect), seeded)
        # Remove the change-feed references before exercising admitted base-row DELETE.
        _begin(connection, dialect)
        _execute(
            connection,
            dialect,
            "DELETE FROM conversation_relevance_changes WHERE message_id IN "
            "(SELECT message_id FROM conversation_relevance_messages"
            + where
            + ")",
            selection,
        )
        _execute(
            connection, dialect, "DELETE FROM conversation_relevance_messages" + where, selection
        )
        test.assertEqual(_facts(connection, dialect).eligible_count, initial.eligible_count)
        _rollback(connection, dialect)
        test.assertEqual(_facts(connection, dialect), seeded)
        for statement in (
            "UPDATE conversation_relevance_state SET eligible_count=eligible_count+1",
            "DELETE FROM conversation_relevance_state",
            "INSERT INTO conversation_relevance_state VALUES(1,0,0)",
        ):
            _begin(connection, dialect)
            try:
                with test.assertRaises(native_error):
                    _execute(connection, dialect, statement)
            finally:
                _rollback(connection, dialect)
            test.assertEqual(_facts(connection, dialect), seeded)
    with operator() as connection:
        _begin(connection, dialect)
        _execute(connection, dialect, "DELETE FROM conversation_relevance_state")
        with test.assertRaises(CoreStorageUnavailable):
            _facts(connection, dialect)
        try:
            with test.assertRaises(native_error):
                _execute(
                    connection,
                    dialect,
                    "UPDATE conversation_relevance_messages SET eligible=" + ineligible + where,
                    selection,
                )
        finally:
            _rollback(connection, dialect)
        test.assertEqual(_facts(connection, dialect), seeded)
        _begin(connection, dialect)
        _execute(
            connection,
            dialect,
            "UPDATE conversation_relevance_state SET projection_revision=9223372036854775807",
        )
        try:
            with test.assertRaises(native_error):
                _execute(
                    connection,
                    dialect,
                    "UPDATE conversation_relevance_messages SET eligible=" + ineligible + where,
                    selection,
                )
        finally:
            _rollback(connection, dialect)
        test.assertEqual(_facts(connection, dialect), seeded)
    return {"dialect": dialect, "seeded_messages": 3, "bulk_rows": 3, "projection": "verified"}
