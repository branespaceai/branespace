"""Host-attributed notification publication with callback-scoped plugin authority."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from branespace.data_layer.sqlite.database.manager import (
    DatabaseConnection,
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.notifications.repository import (
    SQLiteNotificationRepository,
)
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.notifications import (
    Notification,
    NotificationDraft,
    NotificationEvidence,
)
from branespace.kernel.services.status.notifications import NotificationService

MAX_LIFECYCLE_NOTIFICATION_ATTEMPTS = 16


class NotificationPublicationError(RuntimeError):
    """The local publication failed; the producer's original outcome is unchanged."""


class PluginNotificationPublisher(Protocol):
    def __call__(
        self,
        *,
        source_key: str,
        title: str,
        body: str,
        severity: str = "info",
    ) -> str: ...


def notification_service_for_connection(
    connection: DatabaseConnection,
) -> tuple[NotificationService, SQLiteUnitOfWork, SQLiteNotificationRepository]:
    transactions = SQLiteUnitOfWork(connection)
    store = SQLiteNotificationRepository(connection)
    return (
        NotificationService(
            store=store,
            events=SQLiteEventStore(connection),
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            transactions=transactions,
        ),
        transactions,
        store,
    )


def publish_core_notification(
    home: Path,
    source_id: str,
    source_key: str,
    title: str,
    body: str,
    severity: str = "info",
    evidence: tuple[NotificationEvidence, ...] = (),
) -> Notification:
    """Publish an owner-authored fact; callers keep publication failure separate."""
    try:
        return _publish_draft(
            home,
            NotificationDraft(
                source_kind="kernel",
                source_id=source_id,
                source_key=source_key,
                title=title,
                body=body,
                severity=severity,
                evidence=evidence,
            ),
        )
    except Exception:
        raise NotificationPublicationError("Local notification publication failed.") from None


def create_lifecycle_notification_publisher(
    *,
    home: Path,
    plugin_id: str,
    manifest_digest: str,
    runtime_artifact_revision: str,
    hook_id: str,
    signal_name: str,
    deadline: float,
) -> tuple[PluginNotificationPublisher, Callable[[], None]]:
    """Mint one host-owned publisher inside the dispatched hook's asyncio task."""
    loop = asyncio.get_running_loop()
    owner_task = asyncio.current_task()
    if owner_task is None:
        raise NotificationPublicationError("Notification callback owner is unavailable.")
    owner_thread = threading.get_ident()
    release_id = _identity_digest(plugin_id, manifest_digest, runtime_artifact_revision)
    source_scope = _identity_digest(hook_id, signal_name)
    active = True
    attempts = 0

    def revoke() -> None:
        nonlocal active
        active = False

    def require_active() -> None:
        if (
            not active
            or threading.get_ident() != owner_thread
            or owner_task.done()
            or owner_task.cancelling()
            or loop.time() >= deadline
        ):
            raise NotificationPublicationError("Notification callback is no longer active.")
        try:
            same_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            same_loop = False
        if not same_loop:
            raise NotificationPublicationError("Notification callback is no longer active.")

    def publish(*, source_key: str, title: str, body: str, severity: str = "info") -> str:
        nonlocal attempts
        require_active()
        if attempts >= MAX_LIFECYCLE_NOTIFICATION_ATTEMPTS:
            raise NotificationPublicationError("Notification callback publication limit reached.")
        attempts += 1
        try:
            # Validate the caller key before hashing so bounds and secret checks
            # also apply to the original input. Provenance is closure-owned.
            draft = NotificationDraft(
                source_kind="plugin",
                source_id=plugin_id,
                source_key=source_key,
                title=title,
                body=body,
                severity=severity,
                source_scope=source_scope,
                release_id=release_id,
            )
            draft = replace(
                draft,
                source_key=_identity_digest(release_id, hook_id, signal_name, source_key),
            )
            return _publish_draft(home, draft, require_active=require_active).notification_id
        except Exception:
            raise NotificationPublicationError("Local notification publication failed.") from None

    return publish, revoke


def _identity_digest(*fields: str) -> str:
    encoded = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _publish_draft(
    home: Path,
    draft: NotificationDraft,
    *,
    require_active: Callable[[], None] | None = None,
) -> Notification:
    sessions = SQLiteDatabaseSessionFactory(database_path(home))
    session = sessions.nonblocking_existing() if require_active is not None else sessions.existing()
    with session as connection:
        service, transactions, _ = notification_service_for_connection(connection)
        if require_active is not None:
            require_active()
        with transactions.transaction() as scope:
            if require_active is not None:
                require_active()
            notice = service.publish(draft, scope=scope)
            if require_active is not None:
                require_active()
            return notice
