"""Bounded inbox attention composed from the existing canonical commands."""

from branespace.kernel.domain.substrate.notifications import (
    NotificationAttentionBatch,
    NotificationAttentionInvalidRequest,
    validate_attention_batch,
)

from .storage import notification_session


def change_notification_batch(
    provider, *, action, through_revision, before=None, expected_history=None
):
    validate_attention_batch(action, through_revision, before)
    with notification_session(provider, expected_history=expected_history) as (service, scope):
        return service.change_attention_batch(
            action=action, through_revision=through_revision, before=before, scope=scope
        )


__all__ = (
    "NotificationAttentionBatch",
    "NotificationAttentionInvalidRequest",
    "change_notification_batch",
)
