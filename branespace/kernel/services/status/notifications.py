"""Canonical notice publication and monotonic local-operator attention."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace

from branespace.kernel.domain.substrate.branes import (
    Relation,
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.notifications import (
    DISMISSED,
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_EVENT_TYPES,
    NOTIFICATION_SCOPE,
    NOTIFICATION_SOURCE,
    PUBLISHED,
    READ,
    Notification,
    NotificationAttentionBatch,
    NotificationAttentionInvalidRequest,
    NotificationConflict,
    NotificationDraft,
    NotificationEvidence,
    NotificationNotFound,
    NotificationPage,
    identity,
    validate_attention_batch,
)
from branespace.kernel.ports.substrate.branes import BraneCommands, BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.notifications import NotificationRepository
from branespace.kernel.ports.substrate.relations import RelationProjection, RelationStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


@dataclass
class NotificationService:
    store: NotificationRepository
    events: EventAppender
    branes: BraneStore
    relations: RelationStore
    transactions: ScopedTransactionManager
    commands: BraneCommands | None = None

    def publish(self, draft: NotificationDraft, *, scope: TransactionScope) -> Notification:
        self.transactions.require_active(scope)
        if type(draft) is not NotificationDraft:
            raise TypeError("publication requires an exact notification draft")
        read = getattr(type(self.store), "publication_candidate", None)
        if callable(read):
            current = read(self.store, draft.notification_id)
        else:
            self.store.require_ready()
            current = self.store.get(draft.notification_id)
        if current is not None:
            if current.draft != draft:
                raise NotificationConflict("notification identity has different immutable facts")
            return current
        publish = getattr(type(self.store), "publish_new", None)
        if callable(publish) and self.commands is not None:
            notice = publish(
                self.store,
                draft,
                scope=scope,
                events=self.events,
                branes=self.branes,
                relations=self.relations,
                transactions=self.transactions,
                commands=self.commands,
            )
            if notice is not NotImplemented:
                return notice
        return self._record(PUBLISHED, draft, None, actor_id=draft.source_id)

    def mark_read(
        self, notification_id: str, *, scope: TransactionScope, actor_id: str = NOTIFICATION_SCOPE
    ) -> Notification:
        return self._attention(notification_id, READ, scope=scope, actor_id=actor_id)

    def dismiss(
        self, notification_id: str, *, scope: TransactionScope, actor_id: str = NOTIFICATION_SCOPE
    ) -> Notification:
        return self._attention(notification_id, DISMISSED, scope=scope, actor_id=actor_id)

    def change_attention_batch(
        self,
        *,
        action: str,
        through_revision: int,
        before: str | None = None,
        scope: TransactionScope,
        actor_id: str = NOTIFICATION_SCOPE,
    ) -> NotificationAttentionBatch:
        """Change one validated page in the caller's single transaction."""
        validate_attention_batch(action, through_revision, before)
        self.transactions.require_active(scope)
        if actor_id != NOTIFICATION_SCOPE:
            raise ValueError("notification attention belongs to the local operator")
        cursor = before
        if cursor is None and through_revision < 2**53 - 1:
            cursor = str(through_revision + 1)
        # The repository validates readiness and every returned notice before
        # this method writes. No caller may supply or retain a trusted page.
        page = self.store.list_page(limit=50, before=cursor)
        if through_revision > page.revision:
            raise NotificationAttentionInvalidRequest(
                "notification revision is not current history"
            )
        event_type = READ if action == "read" else DISMISSED
        changed = 0
        for current in page.items:
            if (
                current.published_sequence > through_revision
                or current.is_dismissed
                or (event_type == READ and current.is_read)
            ):
                continue
            self.transactions.require_active(scope)
            # put() still matches this change against its exact current
            # projection and canonical event. The page's evidence is never a
            # substitute for that per-item write check.
            self._record(event_type, current.draft, current, actor_id=actor_id)
            changed += 1
        self.transactions.require_active(scope)
        current = self.store.list_page(limit=1)
        return NotificationAttentionBatch(
            action,
            through_revision,
            changed,
            current.unread_count,
            current.revision,
            page.next_cursor,
        )

    def _attention(self, notification_id, event_type, *, scope, actor_id):
        self.transactions.require_active(scope)
        if actor_id != NOTIFICATION_SCOPE:
            raise ValueError("notification attention belongs to the local operator")
        identity(notification_id)
        self.store.require_ready()
        current = self.store.get(notification_id)
        if current is None:
            raise NotificationNotFound("notification was not found")
        if current.is_dismissed or (event_type == READ and current.is_read):
            return current
        return self._record(event_type, current.draft, current, actor_id=actor_id)

    def _record(self, event_type, draft, current, *, actor_id):
        event = self.events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=NOTIFICATION_SOURCE,
            payload=notification_event_payload(event_type, draft, current),
        )
        result = notification_from_event(event, current)
        if event_type == PUBLISHED:
            project_notification_links(result, self.branes, self.relations)
        self.store.put(result, event=event)
        return result

    def unread_count(self) -> int:
        return self.store.unread_count()

    def list_page(
        self,
        *,
        limit: int = 50,
        before: str | None = None,
        include_dismissed: bool = False,
        attention_filter: str | None = None,
    ) -> NotificationPage:
        return self.store.list_page(
            limit=limit,
            before=before,
            include_dismissed=include_dismissed,
            attention_filter=attention_filter,
        )


def notification_event_payload(event_type, draft, current):
    return {
        "schema_version": 1,
        "notification_id": draft.notification_id,
        "scope": NOTIFICATION_SCOPE,
        "revision": 1 if current is None else current.revision + 1,
        **({"notice": draft.payload()} if event_type == PUBLISHED else {}),
    }


def notification_from_event(event: Event, current: Notification | None) -> Notification:
    """Validate a closed canonical history; replay never invokes its producer."""
    payload = event.payload
    fields = {"schema_version", "notification_id", "scope", "revision"}
    if event.event_type == PUBLISHED:
        fields.add("notice")
    if (
        event.source != NOTIFICATION_SOURCE
        or event.event_type not in NOTIFICATION_EVENT_TYPES
        or set(payload) != fields
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or payload["scope"] != NOTIFICATION_SCOPE
        or type(payload["revision"]) is not int
        or payload["revision"] != (1 if current is None else current.revision + 1)
    ):
        raise ValueError("notification canonical history is invalid")
    if event.event_type == PUBLISHED:
        draft = NotificationDraft.from_payload(payload["notice"])
        if current is not None or payload["notification_id"] != draft.notification_id:
            raise ValueError("notification publication identity is invalid")
        if event.actor_id != draft.source_id:
            raise ValueError("notification publication attribution is invalid")
        return Notification(
            **{**draft.payload(), "evidence": draft.evidence},
            published_sequence=event.sequence,
            published_event_id=event.id,
            created_at=event.created_at,
            last_event_sequence=event.sequence,
        )
    if (
        current is None
        or payload["notification_id"] != current.notification_id
        or current.is_dismissed
        or (event.event_type == READ and current.is_read)
        or event.actor_id != NOTIFICATION_SCOPE
        or event.sequence <= current.last_event_sequence
    ):
        raise ValueError("notification attention history is inconsistent")
    return replace(
        current,
        read_at=current.read_at or event.created_at,
        dismissed_at=event.created_at if event.event_type == DISMISSED else None,
        revision=payload["revision"],
        last_event_sequence=event.sequence,
    )


def project_notification_links(notice, branes: BraneStore, relations: RelationStore) -> None:
    current = branes.get_brane(notice.notification_id)
    if current is None:
        branes.create_brane(
            brane_id=notice.notification_id,
            brane_type=NOTIFICATION_BRANE_TYPE,
            source_event_id=notice.published_event_id,
        )
    elif (
        current.brane_type != NOTIFICATION_BRANE_TYPE
        or current.source_event_id != notice.published_event_id
    ):
        raise NotificationConflict("notification identity belongs to another durable fact")
    links = tuple(notification_evidence_links(notice))
    existing = relations.get_relations(tuple(relation_id for relation_id, _ in links))
    missing = []
    for relation_id, participants in links:
        current_relation = existing.get(relation_id)
        if current_relation is None:
            missing.append(
                RelationProjection(
                    relation_id,
                    notice.published_event_id,
                    RelationDraft("core.notification.evidence", participants),
                )
            )
        else:
            _require_evidence_relation(notice, current_relation, relation_id, participants)
    if missing:
        relations.create_relations(tuple(missing))


def require_notification_evidence(
    notice: Notification, relations: RelationStore | Mapping[str, Relation]
) -> None:
    """Inspect only this notice's bounded links; a read never repairs missing evidence."""
    for relation_id, participants in notification_evidence_links(notice):
        _require_evidence_relation(
            notice,
            relations.get(relation_id)
            if isinstance(relations, Mapping)
            else relations.get_relation(relation_id),
            relation_id,
            participants,
        )


def _require_evidence_relation(notice, relation, relation_id, participants):
    if (
        relation is None
        or relation.id != relation_id
        or relation.relation_type != "core.notification.evidence"
        or relation.participants != participants
        or relation.source_event_id != notice.published_event_id
        or relation.schema_version != 1
        or relation.weight != 1.0
    ):
        raise NotificationConflict("notification evidence identity is inconsistent")


def notification_evidence_links(notice: Notification):
    """Derive the same exact projection identities for publication, reads, and replay."""
    evidence = list(notice.evidence)
    if notice.source_kind == "plugin":
        origin = NotificationEvidence(RelationTargetType.PLUGIN, notice.source_id)
        if origin not in evidence:
            evidence.append(origin)
    for item in evidence:
        if (item.target_type, item.target_id) == (RelationTargetType.BRANE, notice.notification_id):
            raise ValueError("notification evidence cannot refer to itself")
        relation_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL, f"{notice.notification_id}:{item.target_type}:{item.target_id}"
            )
        )
        participants = (
            RelationParticipant(
                "notification", RelationTargetType.BRANE, notice.notification_id, 1
            ),
            RelationParticipant("evidence", item.target_type, item.target_id, 2),
        )
        yield relation_id, participants
