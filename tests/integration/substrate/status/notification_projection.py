"""Actual notification ports and physical-evidence checks, shared by native fixtures."""

from dataclasses import replace

from branespace.kernel.domain.substrate.notifications import (
    NotificationDraft,
    NotificationsUnavailable,
)
from branespace.kernel.services.status.notifications import NotificationService


def verify_notification_projection(case, provider, execute, rows, native_errors):
    """The caller supplies only dialect execution and its exact disposable provider."""
    draft = NotificationDraft(
        source_kind="kernel",
        source_id="notification.projection.check",
        source_key="first",
        title="Native notice",
        body="Bounded local projection.",
        severity="info",
        evidence=(),
    )
    notices = []
    with provider.session() as session:
        service = NotificationService(
            session.notifications,
            session.events,
            session.branes,
            session.relations,
            session,
        )
        for key in ("first", "second", "third"):
            with session.transaction() as scope:
                notices.append(service.publish(replace(draft, source_key=key), scope=scope))
        with session.transaction() as scope:
            service.mark_read(notices[0].notification_id, scope=scope)
            service.dismiss(notices[1].notification_id, scope=scope)
        case.assertEqual(service.unread_count(), 1)
        case.assertEqual(
            [item.notification_id for item in service.list_page(attention_filter="unread").items],
            [notices[2].notification_id],
        )
        first = service.list_page(limit=1)
        case.assertTrue(first.has_more)
        second = service.list_page(limit=1, before=first.next_cursor)
        case.assertEqual(second.items[0].notification_id, notices[0].notification_id)
        case.assertFalse(second.has_more)
        case.assertEqual(
            service.list_page(attention_filter="dismissed").items[0].notification_id,
            notices[1].notification_id,
        )
        before = service.list_page(include_dismissed=True)
        with (
            case.assertRaisesRegex(RuntimeError, "rollback notice"),
            session.transaction() as scope,
        ):
            service.publish(replace(draft, source_key="rollback"), scope=scope)
            raise RuntimeError("rollback notice")
        case.assertEqual(service.list_page(include_dismissed=True), before)
        with session.transaction():
            session.notifications.rebuild()
        case.assertEqual(service.list_page(include_dismissed=True), before)
        with session.read_snapshot():
            physical = rows(session, "SELECT * FROM notification_projection_state")
        case.assertEqual(len(physical), 1)
        case.assertEqual(
            tuple(
                physical[0][key]
                for key in ("actual_notices", "actual_attention", "actual_inbox", "actual_unread")
            ),
            (3, 3, 2, 1),
        )
        # An older deletion must remain unavailable even when the latest head survives.
        with case.assertRaisesRegex(RuntimeError, "rollback corruption"), session.transaction():
            execute(
                session,
                "DELETE FROM notification_attention WHERE notification_id='"
                + notices[0].notification_id
                + "'",
            )
            with case.assertRaises(NotificationsUnavailable):
                service.list_page(include_dismissed=True)
            raise RuntimeError("rollback corruption")
        case.assertEqual(service.list_page(include_dismissed=True), before)
    # Each deliberate native refusal may invalidate its session. Inspect durable
    # state through a fresh owner rather than reusing that failed transaction.
    for statement in (
        # The duplicated publication coordinate cannot redirect indexed selection.
        "UPDATE notification_attention SET published_event_sequence=0",
        # Physical evidence is trigger-owned, not writable by the runtime principal.
        "UPDATE notification_projection_state SET actual_notices=0",
    ):
        with provider.session() as session, case.assertRaises(native_errors), session.transaction():
            execute(session, statement)
        with provider.session(readonly=True) as session:
            service = NotificationService(
                session.notifications, session.events, session.branes, session.relations, session
            )
            case.assertEqual(service.list_page(include_dismissed=True), before)
