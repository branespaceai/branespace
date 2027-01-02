"""Current Profile permissions through their existing transport-neutral owners."""

from branespace.app.services.agents.runs.core.model_authority import (
    grant_agent_run_model_authority,
    inspect_agent_run_model_authority,
)
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_revision
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    sequential_preset_family,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

from .permission_contracts import (
    PermissionObservation,
    UpdatePermissionConflict,
    read_states,
    requirement,
)


def reviewed_destination_replacements(entries, receipts, context):
    """Only link function-tool saves offered to this presenter in the same review."""
    replacements = {}
    for receipt in receipts:
        identity = receipt["profile_id"]
        previous, revision = receipt["previous_revision"], receipt["revision"]
        entry = entries.get(f"agent_profile:{identity}")
        if entry is None or identity in replacements or revision == previous:
            raise UpdatePermissionConflict("reviewed_routing_destination_changed")
        item, observation, reason = entry
        offered = reason in {"profile_binding_changed", "profile_catalog_expired"} or (
            reason == "review_required"
            and context.get("computer_allowance") is not None
            and context.get("delegation_lifetime_seconds") is not None
        )
        if (
            not offered
            or observation is not None
            or item.target.family != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
            or item.target.profile_revision != previous
        ):
            raise UpdatePermissionConflict("destination_not_reviewed_for_renewal")
        replacements[identity] = previous, revision
    return replacements


class ProfilePermissions:
    def __init__(self, inspection, router_reviews):
        self.inspection, self.routers = inspection, router_reviews

    @staticmethod
    def can_renew_router(item):
        return (
            item.owner_kind == "routing_profile"
            and item.state == "profile_review"
            and "profile_binding_changed" in item.reason_codes
        )

    def observe(self, item, context, surface, *, actionable=False, renewal_revision=None):
        if item.owner_kind == "routing_profile":
            if self.can_renew_router(item):
                renewal_revision = renewal_revision or new_preset_revision()
            return self._router(item, surface, renewal_revision)
        storage = self.inspection.storage_provider
        with storage.session(readonly=True) as session, session.read_snapshot():
            store = (
                session.presets
                if item.owner_kind == "basic_profile"
                else session.agent_profile_presets
            )
            record = store.get(item.owner_id)
        if record is None or record.revision != item.target.profile_revision:
            raise ValueError("profile_revision_changed")
        if (
            item.owner_kind == "agent_profile"
            and sequential_preset_family(record.document)
            == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            return self._function(record, context, surface, actionable=actionable)
        return self._model(record, native=item.owner_kind == "agent_profile")

    def _model(self, record, *, native):
        selection = self.inspection.model_authority_selection(record, native=native)
        values = dict(
            storage_provider=self.inspection.storage_provider,
            home=self.inspection.home,
            runtime_snapshot=self.inspection.mounted,
            plugin_source_roots=self.inspection.roots,
            command_origin="local.http",
            **selection,
        )
        result = inspect_agent_run_model_authority(**values)
        rows, grants = [], []
        for row in result.review.required_grants:
            grant = ScopedPermissionGrant(
                row.caller_plugin_id,
                row.capability_name,
                row.risk_class,
                row.authority_scope_schema_id,
                row.authority_scope_digest,
            )
            grants.append(grant)
            recipient = " · ".join(
                value for value in (row.provider_plugin_id, row.provider_id, row.model_id) if value
            )
            rows.append(
                requirement(
                    grant,
                    role=row.kind,
                    recipient=recipient or result.agent_provider_plugin_id,
                    egress=row.data_egress_class,
                )
            )
        commitment = (
            record,
            selection,
            result.binding_digest,
            result.review.compaction_configuration_revision,
            tuple(rows),
        )
        states = read_states(self.inspection.storage_provider, grants)
        # A retained pre-restore occurrence is still reviewable but cannot authorize use.
        for row, effective, grant in zip(
            result.review.required_grants, result.required_grants, grants, strict=True
        ):
            record_state, revision = states[grant]
            if (
                effective.state != row.state
                or revision != row.grant_revision
                or ("missing" if record_state is None else record_state.status.value) != row.state
            ):
                raise ValueError("profile_grants_changed")
        # The owner will compare this exact fresh review inside its grant transaction.
        return PermissionObservation(commitment, tuple(rows), states, ("model", values, result))

    def _function(self, record, context, surface, *, actionable):
        owner = self.inspection.reviews
        method = owner.inspect if actionable else owner.inspect_status
        review = method(
            **surface,
            preset_id=record.preset_id,
            expected_revision=record.revision,
            computer_allowance=context.get("computer_allowance"),
            delegation_lifetime_seconds=context.get("delegation_lifetime_seconds"),
        )
        rows = []
        memory = {row.role: row for row in review.inspection.requirements}
        tools = {
            binding.payload["binding_id"]: binding.payload["public_name"]
            for binding in record.document.function_tool_bindings.bindings
        }
        for row in review.inspection.requirements:
            detail = tools.get(row.tool_binding_id)
            disclosures = []
            if row.role == "conversation_context" and record.document.memory_mode == "bound":
                disclosures.append(
                    f"Recall from Memory scope {record.document.memory_scope_id} may send retained memories, "
                    "including memories retained after this review, to the selected model. Each flow also "
                    "requires matching profile context permission."
                )
                for role, description in (
                    ("memory_retention", "Candidate memories for retention decisions"),
                    (
                        "memory_embedding",
                        "Retained memories and future recall queries for embedding",
                    ),
                ):
                    selected = memory.get(role)
                    if selected is not None:
                        disclosures.append(
                            f"{description}: {selected.destination}; data sharing: {selected.data_egress_class}."
                        )
            if row.grant.capability_name == "computer.execute":
                detail = (
                    f"{review.computer_allowance} actions; "
                    f"{review.delegation_lifetime_seconds} seconds; {review.computer_display_label}"
                )
            rows.append(
                requirement(
                    row.grant,
                    role=row.role,
                    recipient=row.destination,
                    egress=row.data_egress_class,
                    detail=detail,
                    effect=row.effect_class,
                    authentication=row.authentication_class,
                    approval=row.operation_approval_class,
                    disclosures=disclosures,
                )
            )
        grants = tuple(row.grant for row in review.inspection.requirements)
        states = read_states(self.inspection.storage_provider, grants)
        # Detect a revision change between owner inspection and detached state capture.
        for row in review.inspection.requirements:
            state, revision = states[row.grant]
            if (
                revision != row.grant_revision
                or ("missing" if state is None else state.status.value) != row.grant_status
            ):
                raise ValueError("profile_grants_changed")
        commitment = (
            record,
            review.inspection.binding_digest,
            review.inspection.compaction_configuration_revision,
            review.computer_selection_id,
            review.computer_resource_reference,
            review.computer_allowance,
            review.delegation_lifetime_seconds,
            tuple(rows),
        )
        return PermissionObservation(commitment, tuple(rows), states, ("function", review))

    def _router(self, item, surface, renewal_revision):
        review = self.routers.inspect(
            profile_id=item.owner_id,
            expected_revision=item.target.profile_revision,
            renewal_revision=renewal_revision,
            **surface,
        )
        rows = []
        for (role, request, destination, egress), profile in zip(
            review.requests, review.request_profiles, strict=True
        ):
            recent = (
                role == "context_compaction" and request.authority_scope.get("strategy") == "recent"
            )
            disclosures = []
            if role == "routing_disclosure":
                if review.previous is not None:
                    disclosures.append(
                        "Save the reviewed routing configuration and renew its access."
                    )
                    if (
                        review.previous.document.router_runtime_artifact_revision
                        != review.record.document.router_runtime_artifact_revision
                    ):
                        disclosures.append(f"Use the updated routing provider {destination}.")
                saved = (review.previous or review.record).document
                for old, target in zip(saved.candidates, review.destinations, strict=True):
                    if target.resolved is None:
                        raise ValueError("routing_destination_unavailable")
                    doc = target.resolved.record.document
                    label = (
                        "Update"
                        if old.preset_revision != target.candidate.preset_revision
                        else "Destination"
                    )
                    fallback = " (fallback)" if old.alias == saved.fallback_alias else ""
                    disclosures.append(
                        f"{label} {doc.display_name}{fallback} · {doc.model_id} · {doc.model_provider_id}"
                    )
            if recent:
                disclosures.append(
                    f"Use up to {review.record.document.recent_context_tokens} recent tokens for routing. "
                    "Older context is omitted without a summarization model call."
                )
            rows.append(
                requirement(
                    request.grant,
                    role="recent_context" if recent else role,
                    recipient=destination,
                    egress=egress,
                    detail=profile[1],
                    disclosures=disclosures,
                )
            )
        rows = tuple(rows)
        states = {
            request.grant: state
            for (_, request, _, _), state in zip(review.requests, review.states, strict=True)
        }
        commitment = (
            review.previous,
            review.record,
            review.requests,
            review.destinations,
            review.configurations,
            review.request_profiles,
            rows,
        )
        return PermissionObservation(commitment, rows, states, ("router", review), renewal_revision)

    def authorize(self, observation, idempotency_key, surface, *, require_review_current):
        kind, *values = observation.action
        if kind == "model":
            arguments, result = values
            compaction = next(
                (
                    row.authority_scope_digest
                    for row in result.review.required_grants
                    if row.kind == "context_compaction"
                ),
                None,
            )
            committed = grant_agent_run_model_authority(
                **arguments,
                actor_id="local.node.operator",
                expected_review=result.review,
                expected_compaction_scope_digest=compaction,
                require_review_current=require_review_current,
            )
            return {
                ScopedPermissionGrant(
                    row.caller_plugin_id,
                    row.capability_name,
                    row.risk_class,
                    row.authority_scope_schema_id,
                    row.authority_scope_digest,
                ): (row.state, row.grant_revision)
                for row in committed.review.required_grants
            }
        elif kind == "function":
            review = values[0]
            result = self.inspection.reviews.authorize_all(
                **surface,
                preset_id=review.inspection.preset_id,
                expected_preset_revision=review.inspection.preset_revision,
                grant_requirements_snapshot_id=review.inspection.grant_requirements_snapshot_id,
                idempotency_key=idempotency_key,
                require_review_current=require_review_current,
            )
            return {
                grant: ("missing" if record is None else record.status.value, revision)
                for grant, record, revision in result.grant_states
            }
        elif kind == "router":
            review = values[0]
            states = self.routers.authorize(
                **surface,
                profile_id=review.record.profile_id,
                expected_revision=(review.previous or review.record).revision,
                review_id=review.review_id,
                idempotency_key=idempotency_key,
                return_grant_states=True,
                require_review_current=require_review_current,
            )
            return {
                grant: ("missing" if record is None else record.status.value, revision)
                for grant, record, revision in states
            }
        else:
            raise ValueError("unsupported_profile_owner")

    def release(self, observation, surface):
        if observation.action[0] == "function":
            self.inspection.reviews.release_review(
                **surface,
                grant_requirements_snapshot_id=observation.action[
                    1
                ].inspection.grant_requirements_snapshot_id,
            )
