"""Read the notification inbox projection against its canonical publication and attention events."""

import json

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.notifications import (
    DISMISSED,
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_SCOPE,
    READ,
    Notification,
    NotificationDraft,
    NotificationEvidence,
    NotificationPage,
)
from branespace.kernel.services.status.notifications import notification_from_event

_EVENT_COLUMNS = (
    "sequence",
    "id",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)


def _event(row, prefix) -> Event:
    values = {name: row[f"{prefix}_{name}"] for name in _EVENT_COLUMNS}
    values["payload"] = json.loads(values.pop("payload_json"))
    return Event(**values)


def notification_fields(row):
    return {
        name: row[name]
        for name in (
            "source_kind",
            "source_id",
            "source_key",
            "source_scope",
            "release_id",
            "title",
            "body",
            "severity",
        )
    }


def notification_facts(row, fields) -> tuple[NotificationDraft, Notification]:
    """Return the projected draft and replayed notice for comparison by the row reader."""
    draft = NotificationDraft(
        **fields,
        evidence=tuple(NotificationEvidence(**item) for item in json.loads(row["evidence_json"])),
    )
    result = notification_from_event(_event(row, "p"), None)
    if row["read_event_sequence"] is not None and (
        row["read_event_sequence"] != row["dismissed_event_sequence"]
    ):
        read = _event(row, "r")
        if read.event_type != READ:
            raise ValueError("read projection lacks its exact fact")
        result = notification_from_event(read, result)
    if row["dismissed_event_sequence"] is not None:
        dismissed = _event(row, "d")
        if dismissed.event_type != DISMISSED:
            raise ValueError("dismissed projection lacks its exact fact")
        result = notification_from_event(dismissed, result)
    return draft, result


def checked_notification(row, fields) -> Notification:
    draft, result = notification_facts(row, fields)
    if (
        row["recipient_scope"] != NOTIFICATION_SCOPE
        or draft != result.draft
        or row["notification_id"] != result.notification_id
        or row["revision"] != result.revision
        or row["last_event_sequence"] != result.last_event_sequence
        or row["attention_published_sequence"] != result.published_sequence
        or row["brane_type"] != NOTIFICATION_BRANE_TYPE
        or row["source_event_id"] != result.published_event_id
    ):
        raise ValueError("notification projection differs from its canonical facts")
    return result


def require_notification_page(*, limit, before, include_dismissed, attention_filter) -> None:
    if type(limit) is not int or not 1 <= limit <= 100 or type(include_dismissed) is not bool:
        raise ValueError("notification page is invalid")
    if attention_filter not in (None, "unread", "dismissed"):
        raise ValueError("notification attention filter is invalid")
    if before is not None and (
        type(before) is not str
        or not before.isascii()
        or not before.isdecimal()
        or not 1 <= len(before) <= 16
        or before.startswith("0")
        or not 1 <= int(before) < 2**53
    ):
        raise ValueError("notification cursor is invalid")


def notification_page(notices, limit, marker) -> NotificationPage:
    items, has_more = notices[:limit], len(notices) > limit
    return NotificationPage(
        items=items,
        next_cursor=str(items[-1].published_sequence) if has_more else None,
        has_more=has_more,
        unread_count=marker["unread_count"],
        revision=marker["event_sequence"],
    )
