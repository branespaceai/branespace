"""Relate a router's reviewed access to destination versions saved by this review."""

from dataclasses import replace

from branespace.app.services.agents.tools.preparation.selection import tool_selection_metadata
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.routing.disclosure import RoutingProfileDisclosureScope
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope

from .errors import RoutingProfileConflict


def _require(condition):
    if not condition:
        raise RoutingProfileConflict("reviewed_routing_destination_changed")


def _tool_choices(document):
    selections = (
        tool_selection_metadata(value.payload) for value in document.function_tool_bindings.bindings
    )
    return tuple((row["selection_key"], row["tool_scope_digest"]) for row in selections)


def require_reviewed_router(before, current, replacements):
    """Only substitute confirmed revision coordinates in the exact configuration and grants."""
    _require(
        current.previous == (before.previous or before.record)
        and before.configurations == current.configurations
        and before.request_profiles == current.request_profiles
    )
    candidates, matched = [], set()
    for old, new in zip(before.destinations, current.destinations, strict=True):
        candidate = old.candidate
        replacement = replacements.get(candidate.preset_id)
        if (
            replacement is None
            or candidate.family != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            _require(old == new)
        else:
            previous, revision = replacement
            _require(old.resolved is not None and new.resolved is not None)
            _require(
                (candidate.preset_revision, new.candidate.preset_revision) == (previous, revision)
            )
            prior, saved = old.resolved.record.document, new.resolved.record.document
            _require(replace(saved, function_tool_bindings=prior.function_tool_bindings) == prior)
            _require(_tool_choices(prior) == _tool_choices(saved))
            candidate = replace(candidate, preset_revision=revision)
            matched.add(candidate.preset_id)
        candidates.append(candidate)
    _require(matched == replacements.keys())
    _require(
        replace(before.record.document, candidates=tuple(candidates)) == current.record.document
    )

    revisions = {(key, old): new for key, (old, new) in replacements.items()}
    revisions[before.record.profile_id, before.record.revision] = current.record.revision
    for old, new in zip(before.requests, current.requests, strict=True):
        role, request, recipient, egress = old
        new_role, fresh, new_recipient, new_egress = new
        _require((role, recipient, egress) == (new_role, new_recipient, new_egress))
        if request == fresh:
            continue
        scope = request.authority_scope
        if role == "routing_disclosure":
            classifier = scope["classifier_scope"]
            expected = RoutingProfileDisclosureScope.from_profile(
                current.record,
                classifier_scope=None
                if classifier is None
                else ModelInferenceAuthorityScope.from_payload(classifier),
            ).payload
        elif (
            role == "context_compaction"
            and request.grant.authority_scope_schema_id == "context.compact.authority_scope.v1"
        ):
            key = (scope["preset_id"], scope["preset_revision"])
            _require(key in revisions)
            expected = dict(scope, preset_revision=revisions[key])
        else:
            raise RoutingProfileConflict("reviewed_routing_permission_changed")
        _require(expected == fresh.authority_scope)
        _require(
            replace(request.grant, authority_scope_digest=fresh.grant.authority_scope_digest)
            == fresh.grant
        )
