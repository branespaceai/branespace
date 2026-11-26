"""Conversation-owned consent for recipients of history that can contain live app data."""

from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit

from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.ports.substrate.events import EventReadWindow

_SOURCE = "core.conversation.app_history"
_PROTECTED = "core.conversation.app_history.protected.v1"
_ALLOWED = "core.conversation.app_history.recipient_allowed.v1"
_OPERATOR = "local.node.operator"


class AppHistoryReviewRequired(ValueError):
    """The presenter must review the actual new recipients before disclosure."""


def digest(value):
    return sha256(canonical_json_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class Recipient:
    label: str
    identity: str


def model_recipient(session, *, plugin, provider, model, egress, connection_type):
    """Bind the actual selected connection without publishing settings or secret references."""
    coordinate = [plugin, provider, model, egress, connection_type]
    destination = egress.replace("_", " ")
    if connection_type:
        default = session.connections.get_global_default(connection_type)
        record = None if default is None else session.connections.get(default.connection_id)
        if record is None or record.disabled_at or record.deleted_at:
            raise AppHistoryReviewRequired("The selected model connection is unavailable.")
        coordinate.append(connection_binding_digest(record))
        destination = f"{record.display_name} · {destination}"
    return Recipient(f"{model} · {provider} · {destination}", digest(coordinate))


def from_model_scope(session, scope):
    return model_recipient(
        session,
        plugin=scope["provider"]["provider_plugin_id"],
        provider=scope["provider"]["provider_id"],
        model=scope["model"]["model_id"],
        egress=scope["data_egress"]["class"],
        connection_type=scope["connection"]["connection_type_id"],
    )


def function_recipients(session, binding, memory, profile):
    value = binding.payload
    base = value["model_tools_authority_scope"]
    model = from_model_scope(session, base)
    recipients = [model]
    for role in (profile.image_generation, profile.web_search):
        if role is None:
            continue
        target = role.binding.payload
        routed = model_recipient(
            session,
            plugin=target["provider_plugin_id"],
            provider=target["provider_id"],
            model=target["model_id"],
            egress=target["data_egress_class"],
            connection_type=target["connection_type_id"],
        )
        if routed.identity != model.identity:
            recipients.append(
                Recipient(
                    f"{target['capability_name']} (when used) · {routed.label}", routed.identity
                )
            )
    for remote in profile.remote_tools:
        target = remote.binding.payload
        identity = digest(
            [target["source_id"], target["endpoint_digest"], target["connection_binding_digest"]]
        )
        destination = urlsplit(remote.review_destination).hostname
        if not destination:
            raise AppHistoryReviewRequired("The selected tool's destination is unavailable.")
        recipients.append(Recipient(f"{destination} · connected tool (when used)", identity))
    if value["memory_mode"] == "bound":
        from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
            _embedding_requirement,
            _retention_requirement,
        )

        if memory is None:
            raise AppHistoryReviewRequired("Memory recipients are unavailable.")
        recipients.append(
            Recipient(
                "Memory · " + value["memory_plugin_id"],
                digest(
                    [
                        value[key]
                        for key in (
                            "memory_plugin_id",
                            "memory_scope_digest",
                            "memory_observe_binding_digest",
                            "memory_recall_binding_digest",
                        )
                    ]
                ),
            )
        )
        recall = memory._recall_admitted.plan
        observe = memory._observe_admitted.plan
        if len(recall.participants) != 1 or len(observe.participants) != 1:
            raise AppHistoryReviewRequired("Memory recipients could not be verified.")
        dependency = observe.participants[0].selection.dependency
        targets = (
            (recall.participants[0].selection.dependency.query_embedding, _embedding_requirement),
            (dependency.document_embedding, _embedding_requirement),
            (dependency.retention_inference, _retention_requirement),
        )
        for target, requirement in targets:
            if target is None:
                continue
            child = requirement(target)
            if child.caller_plugin_id != value["memory_plugin_id"]:
                raise AppHistoryReviewRequired("The Memory provider changed.")
            recipients.append(
                model_recipient(
                    session,
                    plugin=child.provider_plugin_id,
                    provider=child.provider_id,
                    model=child.model_id,
                    egress=child.data_egress_class,
                    connection_type=child.connection_type_id,
                )
            )
    unique = {}
    for recipient in recipients:
        unique.setdefault(recipient.identity, recipient)
    return tuple(unique.values())


def _fact(session, kind, key, conversation):
    (rows,) = session.events.read_event_windows((EventReadWindow((kind,), 1, source_id=key),))
    if not rows:
        return False
    event = rows[0]
    if (
        event.source != _SOURCE
        or event.actor_id != _OPERATOR
        or event.event_type != kind
        or event.payload.get("conversation_id") != conversation
        or event.payload.get("source_id") != key
    ):
        raise AppHistoryReviewRequired("Conversation sharing evidence is unavailable.")
    return True


def is_protected(session, conversation):
    return _fact(session, _PROTECTED, conversation, conversation)


def missing_recipients(session, conversation, recipients):
    return tuple(
        r
        for r in recipients
        if not _fact(session, _ALLOWED, digest([conversation, r.identity]), conversation)
    )


def require_shared(session, conversation, resolve):
    if is_protected(session, conversation) and missing_recipients(session, conversation, resolve()):
        raise AppHistoryReviewRequired(
            "Review the new recipients before sharing this chat's history."
        )


def record_review(session, scope, conversation, recipients, *, owner=None):
    """Caller verified the presenter's review. Commit all choices in the same personal writer."""
    if owner is not None:
        owner.require(session, conversation)
    principal = require_personal_scope(session)
    record = session.conversations.get_private_session(conversation, principal)
    if record is None or record.archived or record.active_turn_id is not None:
        raise AppHistoryReviewRequired("Wait for the current turn or choose an active chat.")

    def append(kind, key, fields):
        session.events.append_in_current_transaction(
            scope=scope,
            event_type=kind,
            source=_SOURCE,
            actor_id=_OPERATOR,
            payload={
                "schema_version": 1,
                "conversation_id": conversation,
                "source_id": key,
                **fields,
            },
        )

    if not is_protected(session, conversation):
        if owner is None:
            raise AppHistoryReviewRequired("Conversation sharing review expired.")
        append(_PROTECTED, conversation, {})
    for recipient in missing_recipients(session, conversation, recipients):
        append(
            _ALLOWED,
            digest([conversation, recipient.identity]),
            {"recipient_digest": recipient.identity},
        )
