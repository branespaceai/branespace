"""Actual PostgreSQL notification counts, bounded selection and forward recovery."""

import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import Error, sql

from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.kernel.domain.substrate.notifications import (
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_SCOPE,
    NOTIFICATION_SOURCE,
    PUBLISHED,
    NotificationDraft,
    NotificationsUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.status.notifications import NotificationService
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.status.notification_projection import (
    verify_notification_projection,
)


def draft(key):
    return NotificationDraft(
        source_kind="kernel",
        source_id="notification.native",
        source_key=key,
        title="Native notice",
        body="Unicode σχήμα.",
        severity="info",
        evidence=(),
    )


def service(session):
    return NotificationService(
        session.notifications, session.events, session.branes, session.relations, session
    )


class PostgreSQLNotificationProjectionTests(PostgreSQLRestoreFixture):
    def test_actual_ports_counts_and_privilege_drift(self):
        from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges

        verify_notification_projection(
            self,
            self.provider(),
            lambda session, statement: session._connection.execute(statement).close(),
            lambda session, statement: session._connection.execute(statement).fetchall(),
            (Error,),
        )
        for privilege, grantee in (
            (
                sql.SQL("EXECUTE ON FUNCTION maintain_notification_projection_state()"),
                sql.SQL("PUBLIC"),
            ),
            (
                sql.SQL("UPDATE(actual_inbox) ON notification_projection_state"),
                sql.Identifier(self.role),
            ),
        ):
            with open_connection(self.operator) as connection:
                connection.execute(sql.SQL("GRANT {} TO {}").format(privilege, grantee)).close()
            try:
                with (
                    open_connection(self.runtime) as connection,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    require_runtime_privileges(connection, self.runtime)
            finally:
                with open_connection(self.operator) as connection:
                    connection.execute(
                        sql.SQL("REVOKE {} FROM {}").format(privilege, grantee)
                    ).close()
        with open_connection(self.operator) as connection:
            physical = connection.execute("SELECT * FROM notification_projection_state").fetchone()
            connection.execute("DELETE FROM notification_projection_state").close()
            try:
                with (
                    self.provider().session(readonly=True) as session,
                    session.read_snapshot(),
                    self.assertRaises(NotificationsUnavailable),
                ):
                    session.notifications.list_page()
                with self.assertRaises(Error), connection.transaction():
                    connection.execute(
                        "UPDATE notification_attention SET revision=revision"
                    ).close()
            finally:
                connection.execute(
                    "INSERT INTO notification_projection_state VALUES(%s,%s,%s,%s,%s)",
                    tuple(physical.values()),
                ).close()

    def test_dismissed_history_does_not_expand_empty_or_one_item_page_work(self):
        metrics = []
        with self.provider().session() as session:
            selected = service(session)
            count = 0
            for target in (0, 32, 512):
                with session.transaction() as scope:
                    for number in range(count, target):
                        notice = selected.publish(draft(str(number)), scope=scope)
                        selected.dismiss(notice.notification_id, scope=scope)
                count = target
                with session.read_snapshot():
                    native = session._connection.native_for_validation()
                    execute = type(native).execute
                    observed = []

                    def measure(
                        connection,
                        statement,
                        *args,
                        native=native,
                        execute=execute,
                        observed=observed,
                        **kwargs,
                    ):
                        if (
                            connection is native
                            and isinstance(statement, str)
                            and statement.startswith(("SELECT", "WITH selected"))
                        ):
                            plan = execute(
                                connection,
                                "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement,
                                *args,
                                **kwargs,
                            ).fetchone()["QUERY PLAN"][0]["Plan"]
                            observed.append(
                                {
                                    "buffers": plan.get("Shared Hit Blocks", 0)
                                    + plan.get("Shared Read Blocks", 0),
                                    "rows": plan["Actual Rows"],
                                }
                            )
                        return execute(connection, statement, *args, **kwargs)

                    with patch.object(type(native), "execute", measure):
                        self.assertEqual(selected.list_page(limit=1).items, ())
                        self.assertEqual(
                            selected.list_page(limit=1, attention_filter="unread").items, ()
                        )
                    self.assertEqual(len(observed), 4)
                    metrics.append({"dismissed": target, "queries": observed})
            with session.transaction() as scope:
                visible = selected.publish(draft("visible"), scope=scope)
            with session.read_snapshot():
                with patch.object(type(native), "execute", measure):
                    page = selected.list_page(limit=1)
                self.assertEqual(page.items, (visible,))
                self.assertFalse(page.has_more)
                self.assertEqual(len(observed), 6)
                metrics[-1]["one_item_queries"] = observed[4:]
                metrics[-1]["queries"] = observed[:4]
        # A fixed empty selection must not scan hundreds of dismissed rows.
        # Native buffer counts are separate from instrumentation dispatches.
        for window in metrics:
            self.assertLessEqual(
                max(
                    item["buffers"]
                    for item in window["queries"] + window.get("one_item_queries", [])
                ),
                32,
            )
        evidence = os.environ.get("BRANE_PG_EVIDENCE_DIRECTORY")
        if evidence:
            Path(evidence, "notification-page-work.json").write_text(json.dumps(metrics, indent=2))

    def test_prior_schema_backfill_keeps_exact_publication_order(self):
        from branespace.data_layer.postgresql.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.postgresql.substrate.notifications import (
            PostgreSQLNotificationRepository,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        previous = replace(self.operator, namespace="notice_previous_" + uuid4().hex)
        migrations = load_migrations()
        index = next(
            i for i, item in enumerate(migrations) if item.name == "notification_projection_state"
        )
        with open_connection(previous, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(previous.namespace))
            ).close()
        try:
            with open_connection(previous) as connection:
                connection.execute(
                    "CREATE TABLE core_schema_migrations(version TEXT PRIMARY KEY,"
                    "name TEXT NOT NULL,checksum TEXT NOT NULL)"
                ).close()
                connection.execute(
                    "CREATE TABLE core_storage_identity(singleton INTEGER PRIMARY KEY,history_id TEXT NOT NULL)"
                ).close()
                connection.execute(
                    "INSERT INTO core_storage_identity VALUES(1,%s)", (str(uuid4()),)
                ).close()
                run_forward_migrations(connection, migrations=migrations[:index])
                identities = []
                for key in ("first", "second", "third"):
                    notice = draft(key)
                    event = connection.execute(
                        "INSERT INTO events(id,event_type,actor_id,source,payload_json) "
                        "VALUES(%s,%s,%s,%s,%s) RETURNING id,sequence",
                        (
                            str(uuid4()),
                            PUBLISHED,
                            notice.source_id,
                            NOTIFICATION_SOURCE,
                            json.dumps(
                                {
                                    "schema_version": 1,
                                    "notification_id": notice.notification_id,
                                    "scope": NOTIFICATION_SCOPE,
                                    "revision": 1,
                                    "notice": notice.payload(),
                                }
                            ),
                        ),
                    ).fetchone()
                    connection.execute(
                        "INSERT INTO branes(id,brane_type,source_event_id) VALUES(%s,%s,%s)",
                        (notice.notification_id, NOTIFICATION_BRANE_TYPE, event["id"]),
                    ).close()
                    connection.execute(
                        "INSERT INTO notifications(notification_id,source_kind,source_id,source_key,"
                        "source_scope,release_id,title,body,severity,evidence_json,published_event_sequence) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s)",
                        (
                            notice.notification_id,
                            notice.source_kind,
                            notice.source_id,
                            notice.source_key,
                            notice.source_scope,
                            notice.release_id,
                            notice.title,
                            notice.body,
                            notice.severity,
                            event["sequence"],
                        ),
                    ).close()
                    connection.execute(
                        "INSERT INTO notification_attention"
                        "(notification_id,recipient_scope,revision,last_event_sequence) "
                        "VALUES(%s,%s,1,%s)",
                        (notice.notification_id, NOTIFICATION_SCOPE, event["sequence"]),
                    ).close()
                    identities.append(notice.notification_id)
                connection.execute(
                    "UPDATE notification_projection SET event_sequence=%s,notice_count=3,inbox_count=3,unread_count=3",
                    (event["sequence"],),
                ).close()
                self.assertEqual(
                    run_forward_migrations(connection, migrations=migrations[: index + 1]), 1
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT actual_notices,actual_attention,actual_inbox,actual_unread "
                        "FROM notification_projection_state"
                    ).fetchone(),
                    dict(actual_notices=3, actual_attention=3, actual_inbox=3, actual_unread=3),
                )
                repository = PostgreSQLNotificationRepository(
                    connection, PostgreSQLUnitOfWork(connection)
                )
                self.assertEqual(
                    [item.notification_id for item in repository.list_page().items],
                    list(reversed(identities)),
                )
        finally:
            with open_connection(previous, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(previous.namespace))
                ).close()

    def test_native_archive_replacement_restores_counts_and_trigger_authority(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        with self.provider().session() as session, session.transaction() as scope:
            service(session).publish(draft("retained"), scope=scope)
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "notice.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, path)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with self.provider(history).session() as session, session.transaction() as scope:
            service(session).publish(draft("departed"), scope=scope)
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session() as session:
            self.assertEqual(service(session).unread_count(), 1)
            with session.transaction() as scope:
                service(session).publish(draft("after"), scope=scope)
            self.assertEqual(service(session).unread_count(), 2)
