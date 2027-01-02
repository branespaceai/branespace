"""Compose exact current semantic permissions without indexing or model calls."""

from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)

from .permission_contracts import PermissionObservation, requirement


class RelevancePermissions:
    def __init__(self, maintenance, query):
        self.maintenance, self.query = maintenance, query

    def observe(self, item, context, surface, *, actionable=False):
        source = item.target.source_plugin_id
        if item.owner_kind == "conversation_relevance":
            arguments = dict(
                focus_session_id=item.target.focus_session_id,
                focus_turn_id=item.target.focus_turn_id,
                caller_coordinate="local.http",
            )
            owner = self.query
            route = next(
                row for row in owner.inspect(**arguments).routes if row.source_plugin_id == source
            )
            scope = route.authority_scope
            if scope is None:
                raise ValueError("relevance_scope_unavailable")
            grant = ScopedPermissionGrant(
                scope.payload["caller"]["plugin_id"],
                RELEVANCE_QUERY_CAPABILITY_NAME,
                RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
                scope.schema_id,
                scope.digest,
            )
            row = requirement(
                grant,
                role="conversation_relevance",
                recipient=route.destination_id,
                egress=route.data_egress_class,
                detail=item.display_name,
            )
            method = owner.grant
        else:
            owner = self.maintenance
            route = next(
                row
                for row in owner.inspect(source_plugin_ids=frozenset({source})).routes
                if row.source_plugin_id == source
            )
            arguments = {}
            configuration = owner.configuration_state(route)
            arguments["expected_configuration_state"] = configuration
            if route.embedding_permission is not None:
                permission = route.embedding_permission
                scope = permission.authority_scope
                grant = ScopedPermissionGrant(
                    permission.caller_plugin_id,
                    MODEL_EMBED_CAPABILITY_NAME,
                    MODEL_EMBED_REQUIRED_RISK_CLASS,
                    scope.schema_id,
                    scope.digest,
                )
                payload = scope.payload
                recipient = " · ".join(
                    (payload["provider"]["provider_id"], payload["model"]["model_id"])
                )
                row = requirement(
                    grant,
                    role="embedding",
                    recipient=recipient,
                    egress=payload["data_egress"]["class"],
                    detail=f"{item.display_name}; indexing permissions may need a further review",
                )
                arguments["embedding_binding_digest"] = permission.binding_digest
                method = owner.grant_embedding
            else:
                scope = route.authority_scope
                if scope is None:
                    raise ValueError("relevance_scope_unavailable")
                grant = scope.grant
                recipient = f"{route.destination_id} · {scope.embedding_provider_id} · {scope.embedding_model_id}"
                row = requirement(
                    grant,
                    role="semantic_indexing",
                    recipient=recipient,
                    egress=scope.embedding_data_egress_class,
                    detail=item.display_name,
                )
                method = owner.grant
        arguments.update(
            source_plugin_id=source, authority_scope_digest=scope.digest, authorize_exact_scope=True
        )
        state = owner.read_grant_state(grant)
        # A retained raw grant may no longer be effective for the inspected route.
        active = state[0] is not None and state[0].status.value == "active"
        if active != (route.matching_active_grant == grant):
            raise ValueError("relevance_grants_changed")
        commitment = (item.target, scope, arguments, row)
        return PermissionObservation(commitment, (row,), {grant: state}, (method, arguments, state))

    def authorize(self, observation, idempotency_key, surface, *, require_review_current):
        method, arguments, state = observation.action
        _, (record, revision) = method(
            **arguments,
            expected_grant_state=state,
            return_grant_state=True,
            require_review_current=require_review_current,
        )
        return {
            grant: ("missing" if record is None else record.status.value, revision)
            for grant in observation.states
        }
