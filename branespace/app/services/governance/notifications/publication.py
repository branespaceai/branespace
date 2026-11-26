"""Host-attributed notification publication with callback-scoped plugin authority."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Protocol

from branespace.app.services.governance.notifications.storage import (
    notification_service,
    notification_storage,
)
from branespace.kernel.domain.substrate.notifications import (
    Notification,
    NotificationDraft,
    NotificationEvidence,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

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


def publish_core_notification(
    source_id: str,
    source_key: str,
    title: str,
    body: str,
    severity: str = "info",
    evidence: tuple[NotificationEvidence, ...] = (),
    *,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
) -> Notification:
    """Publish an owner-authored fact; callers keep publication failure separate."""
    try:
        return _publish_draft(
            NotificationDraft(
                source_kind="kernel",
                source_id=source_id,
                source_key=source_key,
                title=title,
                body=body,
                severity=severity,
                evidence=evidence,
            ),
            storage_provider=storage_provider,
            expected_history=expected_history,
        )
    except Exception:
        raise NotificationPublicationError("Local notification publication failed.") from None


def create_lifecycle_notification_publisher(
    *,
    storage_provider: ConversationStorageProvider,
    plugin_id: str,
    manifest_digest: str,
    runtime_artifact_revision: str,
    hook_id: str,
    signal_name: str,
    deadline: float,
    expected_history=None,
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
            return _publish_draft(
                draft,
                require_active=require_active,
                storage_provider=storage_provider,
                expected_history=expected_history,
            ).notification_id
        except Exception:
            raise NotificationPublicationError("Local notification publication failed.") from None

    return publish, revoke


def _identity_digest(*fields: str) -> str:
    encoded = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _publish_draft(
    draft: NotificationDraft,
    *,
    require_active: Callable[[], None] | None = None,
    storage_provider: ConversationStorageProvider,
    expected_history=None,
) -> Notification:
    with notification_storage(
        storage_provider,
        expected_history=expected_history,
        require_active=require_active,
        publishing=True,
    ) as (storage, scope, _):
        return notification_service(storage).publish(draft, scope=scope)
