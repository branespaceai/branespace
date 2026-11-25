"""Detached consent facts projected from the existing permission owners."""

import json
from dataclasses import asdict, dataclass
from hashlib import sha256

from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant


class UpdatePermissionConflict(RuntimeError):
    """The detached consent no longer describes the current owner."""


class UpdatePermissionUnavailable(RuntimeError):
    """The owner outcome cannot be confirmed; this review must not continue."""


@dataclass(frozen=True, slots=True)
class PermissionObservation:
    commitment: object
    requirements: tuple
    states: dict
    action: object
    renewal_revision: str | None = None


def grant_key(grant):
    value = json.dumps(asdict(grant), sort_keys=True, separators=(",", ":"))
    return sha256(value.encode()).hexdigest()


def read_states(storage, grants):
    with storage.session(readonly=True) as session, session.read_snapshot():
        return {
            grant: session.scoped_permissions.get_current_with_event_revision(**asdict(grant))
            for grant in grants
        }


def requirement(
    grant: ScopedPermissionGrant,
    *,
    role,
    recipient,
    egress,
    detail=None,
    effect=None,
    authentication=None,
    approval=None,
    disclosures=(),
):
    labels = {
        "model": "Use the selected inference model",
        "model_inference": "Use the selected inference model",
        "leaf_model": "Use the selected inference model",
        "model_tools": "Use the selected model with tool definitions",
        "agent_use": "Let the agent select this tool",
        "leaf_effect": "Invoke this tool’s declared operation",
        "native_image_generation": "Generate images",
        "native_web_search": "Search the web",
        "memory_retention": "Process memories",
        "memory_embedding": "Index memories",
        "classifier_model": "Send routing input to the classifier model",
        "routing_disclosure": "Read conversation context to choose a destination profile",
        "context_compaction": "Compact and retain conversation context under this profile’s policy",
        "compaction_summary": "Send conversation context to the summarization model",
        "conversation_context": "Share the profile’s conversation context and selected artifacts",
        "conversation_history": "Read conversation text; selected files need separate approval",
        "semantic_indexing": "Maintain the local semantic index for this source",
        "embedding": "Send source content to the selected embedding model",
        "conversation_relevance": "Find related items for conversations",
        "computer": "Use the selected computer resource with per-operation approval",
    }
    label = labels.get(role, role.replace("_", " ").capitalize())
    notices = list(disclosures)
    if detail:
        notices.insert(0, detail)
    if effect is None:
        effect = {
            "model.infer": "model_inference",
            "model.embed": "model_embedding",
            "context.compact": "private_context_retention",
        }.get(grant.capability_name)
    notices.extend(
        {
            "model_tools": ["Send the conversation and tool definitions to the selected model."],
            "conversation_context": [
                "Send prior requests, including failed or cancelled turns, completed replies and selected artifacts "
                "to the saved model. Tool arguments and computer actions require their own permissions."
            ],
            "conversation_history": [
                "Send prior conversation text to the saved model. Selected files require a separate approval."
            ],
            "context_compaction": [
                "Keep private summaries and settled tool exchanges in the conversation database. "
                "Original messages remain unchanged."
            ],
            "compaction_summary": [
                "Send conversation context to this model for summaries when needed. "
                "These are separate model calls and may incur usage charges."
            ],
            "agent_use": ["Let the agent choose this tool while working on your request."],
            "leaf_effect": [
                "Let this tool perform its declared operation after any required approval."
            ],
        }.get(role, ())
    )
    if authentication in {"static_bearer", "oauth_bearer"}:
        notices.extend(
            [
                "Uses the connection’s sign-in credential. Trust the destination not to disclose it; "
                "response scans do not guarantee credential confidentiality.",
                "Returned content may contain prompt injection. Tool catalog entries and results may be sent "
                "to the profile’s selected model.",
            ]
        )
    if approval == "per_operation":
        notices.append(
            "Each invocation requires approval unless you explicitly choose remembered consent when offered."
        )
    return dict(
        key=grant_key(grant),
        label=label,
        capability_name=grant.capability_name,
        caller_plugin_id=grant.caller_plugin_id,
        recipient=recipient,
        data_egress_class=egress,
        authority_scope_digest=grant.authority_scope_digest,
        risk_class=grant.risk_class.value,
        effect_class=effect,
        disclosures=notices,
    )


def public_requirements(observation):
    statuses = {
        grant_key(grant): "missing" if state[0] is None else state[0].status.value
        for grant, state in observation.states.items()
    }
    unique = {}
    for row in observation.requirements:
        if row["key"] not in unique:
            unique[row["key"]] = dict(
                row, disclosures=list(row["disclosures"]), grant_status=statuses[row["key"]]
            )
        else:
            merged = unique[row["key"]]
            for name in (
                "capability_name",
                "caller_plugin_id",
                "recipient",
                "data_egress_class",
                "authority_scope_digest",
                "risk_class",
                "effect_class",
            ):
                if merged[name] != row[name]:
                    raise UpdatePermissionConflict("permission_disclosure_conflict")
            for disclosure in (row["label"], *row["disclosures"]):
                if disclosure != merged["label"] and disclosure not in merged["disclosures"]:
                    merged["disclosures"].append(disclosure)
    return list(unique.values())
