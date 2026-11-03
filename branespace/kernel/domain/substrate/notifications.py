"""Local operator notices; presentation and attention carry no effect authority."""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass

from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.secrets import validate_no_raw_secret_values

NOTIFICATION_SOURCE = "kernel.notifications"
NOTIFICATION_BRANE_TYPE = "core.notification"
NOTIFICATION_SCOPE = "local.operator"
PUBLISHED = "core.notification.published"
READ = "core.notification.read"
DISMISSED = "core.notification.dismissed"
NOTIFICATION_EVENT_TYPES = (PUBLISHED, READ, DISMISSED)
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]*\Z")


class NotificationConflict(ValueError):
    """A source-scoped publication identity already has different immutable facts."""


class NotificationNotFound(LookupError):
    """The exact notification does not exist."""


class NotificationsUnavailable(RuntimeError):
    """The local inbox cannot prove a complete, valid projection."""


class NotificationAttentionInvalidRequest(ValueError):
    """The requested bounded attention window is invalid."""


@dataclass(frozen=True, slots=True)
class NotificationAttentionBatch:
    action: str
    through_revision: int
    changed_count: int
    unread_count: int
    revision: int
    next_cursor: str | None


def validate_attention_batch(action, through_revision, before=None) -> None:
    if (
        type(action) is not str
        or action not in {"read", "dismiss"}
        or type(through_revision) is not int
    ):
        raise NotificationAttentionInvalidRequest("invalid notification attention batch")
    if not 0 <= through_revision < 2**53:
        raise NotificationAttentionInvalidRequest("invalid notification revision")
    if before is not None and (
        type(before) is not str
        or not before.isascii()
        or not before.isdecimal()
        or before.startswith("0")
        or len(before) > 16
        or not 1 <= int(before) <= through_revision
    ):
        raise NotificationAttentionInvalidRequest("invalid notification cursor")


def identity(value: str, *, maximum: int = 256, optional: bool = False) -> None:
    if (
        type(value) is not str
        or len(value) > maximum
        or (not (optional and value == "") and _IDENTITY.fullmatch(value) is None)
    ):
        raise ValueError("notification identity is invalid")
    validate_no_raw_secret_values(value)


def sequence(value: int, *, minimum: int = 0) -> None:
    if type(value) is not int or not minimum <= value < 2**53:
        raise ValueError("notification sequence is invalid")


def plain_text(
    value: str, *, maximum: int, multiline: bool = False, optional: bool = False
) -> None:
    if (
        type(value) is not str
        or (not value and not optional)
        or value != value.strip()
        or len(value) > maximum
    ):
        raise ValueError("notification text is invalid")
    if any(
        unicodedata.category(character).startswith("C") and not (multiline and character == "\n")
        for character in value
    ):
        raise ValueError("notification text contains unsupported controls")
    validate_no_raw_secret_values(value)


@dataclass(frozen=True, slots=True)
class NotificationEvidence:
    target_type: RelationTargetType
    target_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_type", RelationTargetType(self.target_type))
        identity(self.target_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class NotificationDraft:
    source_kind: str
    source_id: str
    source_key: str
    title: str
    body: str
    severity: str = "info"
    source_scope: str = ""
    release_id: str = ""
    evidence: tuple[NotificationEvidence, ...] = ()

    def __post_init__(self) -> None:
        if type(self.source_kind) is not str or self.source_kind not in ("kernel", "plugin"):
            raise ValueError("notification source kind is invalid")
        identity(self.source_id)
        identity(self.source_key, maximum=128)
        identity(self.source_scope, optional=True)
        identity(self.release_id, optional=True)
        plain_text(self.title, maximum=160)
        plain_text(self.body, maximum=2000, multiline=True, optional=True)
        if type(self.severity) is not str or self.severity not in (
            "info",
            "success",
            "warning",
            "error",
        ):
            raise ValueError("notification severity is invalid")
        if (
            type(self.evidence) is not tuple
            or len(self.evidence) > 8
            or any(type(item) is not NotificationEvidence for item in self.evidence)
            or len(set(self.evidence)) != len(self.evidence)
        ):
            raise ValueError("notification evidence is invalid")

    @property
    def notification_id(self) -> str:
        return str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"{NOTIFICATION_SOURCE}:{self.source_kind}:"
                f"{len(self.source_id)}:{self.source_id}:{self.source_key}",
            )
        )

    def payload(self) -> dict:
        return {
            "source_kind": self.source_kind,
            "source_id": self.source_id,
            "source_key": self.source_key,
            "title": self.title,
            "body": self.body,
            "severity": self.severity,
            "source_scope": self.source_scope,
            "release_id": self.release_id,
            "evidence": [asdict(item) for item in self.evidence],
        }

    @classmethod
    def from_payload(cls, payload) -> NotificationDraft:
        values = dict(payload)
        values["evidence"] = tuple(NotificationEvidence(**item) for item in values["evidence"])
        return cls(**values)


@dataclass(frozen=True, slots=True, kw_only=True)
class Notification(NotificationDraft):
    published_sequence: int
    published_event_id: str
    created_at: str
    read_at: str | None = None
    dismissed_at: str | None = None
    revision: int = 1
    last_event_sequence: int

    def __post_init__(self) -> None:
        NotificationDraft.__post_init__(self)
        sequence(self.published_sequence, minimum=1)
        sequence(self.last_event_sequence, minimum=self.published_sequence)
        sequence(self.revision, minimum=1)
        identity(self.published_event_id)
        plain_text(self.created_at, maximum=40)
        for timestamp in (self.read_at, self.dismissed_at):
            if timestamp is not None:
                plain_text(timestamp, maximum=40)
        if self.dismissed_at is not None and self.read_at is None:
            raise ValueError("dismissed notification must be read")

    @property
    def draft(self) -> NotificationDraft:
        return NotificationDraft.from_payload(self.payload())

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    @property
    def is_dismissed(self) -> bool:
        return self.dismissed_at is not None


@dataclass(frozen=True, slots=True)
class NotificationPage:
    items: tuple[Notification, ...]
    next_cursor: str | None
    has_more: bool
    unread_count: int
    revision: int
