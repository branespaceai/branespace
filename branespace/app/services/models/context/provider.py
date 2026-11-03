"""Exact admitted compaction capability and settings for a saved Profile."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from branespace.app.services.extensions.runtime import runtime_admission_unavailable_reason
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocations.membrane import (
    _invoke_provider_handler_membrane,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.model_context.authority import ContextCompactionAuthorityScope
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionOutcomeUnknown
from branespace.kernel.domain.model_context.contracts import (
    CONTEXT_COMPACT_CAPABILITY,
    CONTEXT_COMPACT_CONTRACT,
    CONTEXT_COMPACT_DIGEST,
    CONTEXT_COMPACT_STEWARD,
)
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope


def compaction_binding(runtime, provider_id, plugin_id):
    """Only an active exact contract counts as a selectable compaction role."""
    providers = tuple(
        item
        for item in runtime.active_capabilities.descriptors_for(CONTEXT_COMPACT_CAPABILITY)
        if item.provider_id == provider_id and item.provider_plugin_id == plugin_id
    )
    handlers = tuple(
        item
        for item in runtime.provider_handlers
        if item.provider_id == provider_id
        and item.provider_plugin_id == plugin_id
        and item.capability_name == CONTEXT_COMPACT_CAPABILITY
    )
    contracts = tuple(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_id == provider_id
        and item.provider_plugin_id == plugin_id
        and item.capability_name == CONTEXT_COMPACT_CAPABILITY
    )
    activations = tuple(
        item for item in runtime.activated_manifest_digests if item.plugin_id == plugin_id
    )
    if any(len(items) != 1 for items in (providers, handlers, contracts, activations)):
        raise ContextBudgetError("selected compaction provider unavailable")
    contract, activation = contracts[0], activations[0]
    if (
        providers[0].risk_class.value != "high"
        or not handlers[0].accepts_context
        or (contract.steward_plugin_id, contract.contract_id, contract.contract_digest)
        != (CONTEXT_COMPACT_STEWARD, CONTEXT_COMPACT_CONTRACT, CONTEXT_COMPACT_DIGEST)
        or (contract.activated_manifest_digest, contract.runtime_artifact_revision)
        != (activation.manifest_digest, activation.runtime_artifact_revision)
    ):
        raise ContextBudgetError("selected compaction contract unavailable")
    return handlers[0], activation


@dataclass(frozen=True)
class CompactionSelection:
    authority: ContextCompactionAuthorityScope
    summary_authority: ModelInferenceAuthorityScope
    settings: object
    configuration_revision: str


def compaction_configuration_error(runtime, profile):
    """Configuration readiness only; credentials, model limits and grants remain live checks."""
    if profile.compaction_provider_id is None:
        return "Choose a context compaction provider in this Profile."
    try:
        compaction_binding(
            runtime, profile.compaction_provider_id, profile.compaction_provider_plugin_id
        )
    except ContextBudgetError:
        return "The selected context compaction provider is unavailable."
    if not runtime.active_capabilities.plugin_requires(
        profile.agent_provider_plugin_id, CONTEXT_COMPACT_CAPABILITY
    ):
        return "The selected engine does not support context compaction. Update or choose another engine."
    handlers = tuple(
        item
        for item in runtime.provider_handlers
        if item.capability_name == "model.infer"
        and item.provider_id == profile.model_provider_id
        and item.provider_plugin_id == profile.model_provider_plugin_id
    )
    if len(handlers) != 1 or not callable(handlers[0].model_request_preparer):
        return "The selected model provider cannot prepare model-aware context. Update or choose another provider."
    return None


def read_compaction_selection(*, session, runtime, record):
    """Read reviewable authority without granting it or performing model effects."""
    if (reason := compaction_configuration_error(runtime, record.document)) is not None:
        raise ContextBudgetError(reason)
    _, activation = compaction_binding(
        runtime, record.document.compaction_provider_id,
        record.document.compaction_provider_plugin_id,
    )
    return compaction_selection_from_settings(
        runtime=runtime, record=record, settings=session.settings.get(plugin_id=activation.plugin_id),
    )


def compaction_selection_from_settings(*, runtime, record, settings):
    """Reconstruct the same exact host binding from detached settings facts."""
    document = record.document
    if (reason := compaction_configuration_error(runtime, document)) is not None:
        raise ContextBudgetError(reason)
    _, activation = compaction_binding(
        runtime, document.compaction_provider_id, document.compaction_provider_plugin_id
    )
    if settings is not None and settings.manifest_digest != activation.manifest_digest:
        raise ContextBudgetError("compaction settings activation changed")
    configuration = sha256(
        native_request_bytes(
            {
                "manifest": activation.manifest_digest,
                "runtime": activation.runtime_artifact_revision,
                "settings": {} if settings is None else settings.settings,
            }
        )
    ).hexdigest()
    provider_revision = sha256(
        native_request_bytes(
            {
                "manifest": activation.manifest_digest,
                "runtime": activation.runtime_artifact_revision,
            }
        )
    ).hexdigest()
    authorities = tuple(
        item
        for item in runtime.model_inference_authorities
        if (item.provider_id, item.provider_plugin_id)
        == (document.model_provider_id, document.model_provider_plugin_id)
    )
    if len(authorities) != 1:
        raise ContextBudgetError("summary model authority unavailable")
    model = authorities[0]
    summary = ModelInferenceAuthorityScope.from_parts(
        provider_id=document.model_provider_id,
        provider_plugin_id=document.model_provider_plugin_id,
        model_id=document.model_id,
        provider_class=model.provider_class,
        data_egress_class=model.data_egress_class,
        connection_type_id=model.connection_type_id,
    )
    return CompactionSelection(
        ContextCompactionAuthorityScope(
            record.preset_id,
            record.revision,
            document.compaction_provider_id,
            document.compaction_provider_plugin_id,
            provider_revision,
            summary.schema_id,
            summary.digest,
            getattr(
                document,
                "context_source_policy",
                "canonical_messages_and_settled_tool_exchanges.v1",
            ),
            getattr(document, "context_strategy", "compact"),
        ),
        summary,
        settings,
        configuration,
    )


class BoundCompactionProvider:
    def __init__(
        self,
        *,
        home,
        roots,
        runtime,
        storage_provider,
        caller_plugin_id,
        command_origin,
        read_model_current,
        context_owner,
        vault=None,
    ):
        self.home, self.roots, self.runtime, self.storage = home, roots, runtime, storage_provider
        self.caller, self.origin, self.vault = caller_plugin_id, command_origin, vault
        self._model_current = read_model_current
        self._context_owner = context_owner
        if context_owner.storage_provider is not storage_provider:
            raise ContextBudgetError("compaction storage owner changed")
        with (
            self.storage.phase_session(readonly=True) as phase,
            phase.admitted_read() as (session, _),
        ):
            # The Context owner selects and validates the Profile once in the
            # same snapshot as compactor settings, publication and exact grant.
            self.profile_record = context_owner.require_in_session(session)
            document = self.profile_record.document
            if document.compaction_provider_id is None:
                raise ContextBudgetError("select a context compaction provider in this Profile")
            self.provider_id = document.compaction_provider_id
            self.plugin_id = document.compaction_provider_plugin_id
            self.handler, self.activation = compaction_binding(runtime, self.provider_id, self.plugin_id)
            selection = read_compaction_selection(
                session=session, runtime=runtime, record=self.profile_record
            )
            self.authority, self._settings = selection.authority, selection.settings
            self._require_runtime_in_session(session)
            self._require_capability_current()
            self._require_grant_in_session(session)
        self.settings = {} if self._settings is None else self._settings.settings
        self.configuration_revision = sha256(
            native_request_bytes(
                {
                    "manifest": self.activation.manifest_digest,
                    "runtime": self.activation.runtime_artifact_revision,
                    "settings": self.settings,
                }
            )
        ).hexdigest()
        if selection.configuration_revision != self.configuration_revision:
            raise ContextBudgetError("compaction configuration changed")

    def _require_runtime_in_session(self, session):
        session.require_coherent_read()
        publication = self.runtime._publication_metadata
        if (
            publication is None
            or publication.home != self.home
            or publication.storage_provider is not self.storage
        ):
            raise ContextBudgetError("compaction runtime publication unavailable")
        changes = session.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
        if changes.invalidate_all or changes.changed_keys:
            raise ContextBudgetError("compaction runtime changed")

    def _require_capability_current(self):
        if (
            runtime_admission_unavailable_reason(self.runtime, caller_plugin_id=self.caller)
            is not None
            or not self.runtime.active_capabilities.has_plugin(self.caller)
            or not self.runtime.active_capabilities.plugin_requires(self.caller, CONTEXT_COMPACT_CAPABILITY)
        ):
            raise ContextBudgetError("compaction capability unavailable")

    def _context_request(self, owner, *, acquisition_id=None):
        from branespace.app.services.agents.routing.context import RoutingContextOwner
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
        from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
        from branespace.kernel.ports.models.currentness import ContextCurrentnessRequest

        publication = self._current_publication()
        cursors, plugins = [publication.cursor], [self.plugin_id]
        selector = ScopedPermissionGrant(
            self.caller, CONTEXT_COMPACT_CAPABILITY, RiskClass.HIGH,
            self.authority.schema_id, self.authority.digest,
        )
        grants = [selector]
        if type(owner) is RoutingContextOwner:
            route_publication = owner.binding.runtime._publication_metadata
            if (
                route_publication is None
                or route_publication.storage_provider is not self.storage
                or route_publication.home != self.home
                or route_publication.history != publication.history
            ):
                raise ContextBudgetError("routing context publication changed")
            cursors.append(route_publication.cursor)
            plugins.append(owner.binding.plugin_id)
            selection = compaction_selection_from_settings(
                runtime=self.runtime, record=owner.compaction_record(), settings=self._settings,
            )
            grants.extend(item[1].grant for item in owner.currentness_grants(selection))
        request = ContextCurrentnessRequest(
            str(uuid4()) if acquisition_id is None else acquisition_id,
            RuntimeAuthorityRequest(
                publication.history, tuple(dict.fromkeys(cursors)), tuple(dict.fromkeys(plugins)),
                tuple(dict.fromkeys(grants)), include_identity=True,
            ),
            owner.principal, owner.conversation_id, owner.currentness_selector(),
        )
        return publication, request

    def require_current(self):
        """One explicit fact contract for every model-context consumer.

        The model owner runs its real participant callbacks and may include this
        Context request in its final acquisition. A returned None requests a
        separate acquisition; it never means permission was granted.
        """
        owner = self._context_owner
        publication, request = self._context_request(owner)
        facts = self._model_current(request)
        current_publication, current_request = self._context_request(
            self._context_owner, acquisition_id=request.acquisition_id,
        )
        if (self._context_owner is not owner or current_publication is not publication
                or current_request != request):
            raise ContextBudgetError("context currentness selectors changed")
        if facts is None:
            facts = self.storage.context_currentness_facts(request)
        return self.require_facts(facts, request=request, publication=publication)

    def require_facts(self, facts, *, request, publication):
        """Apply current Context policy to its owner's detached facts."""
        from branespace.app.services.agents.routing.context import RoutingContextOwner
        from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts

        owner = self._context_owner
        if (
            type(facts) is not ContextCurrentnessFacts
            or facts.request != request or facts.authority.request != request.authority
            or self._current_publication() is not publication
            or len(facts.authority.runtime_changes) != len(request.authority.runtime_cursors)
            or any(item.invalidate_all or item.changed_keys for item in facts.authority.runtime_changes)
            or len({item.cursor for item in facts.authority.runtime_changes}) != 1
            or tuple(item[0] for item in facts.authority.settings) != request.authority.settings_plugin_ids
            or tuple(item.selector for item in facts.authority.scoped_grants) != request.authority.scoped_grants
            or facts.authority.permissions is not None
        ):
            raise ContextBudgetError("context currentness facts changed")
        settings = dict(facts.authority.settings)[self.plugin_id]
        if settings != self._settings:
            raise ContextBudgetError("compaction settings changed")
        self._require_capability_current()
        record = owner.require_closed_facts(facts)
        selected = compaction_selection_from_settings(
            runtime=self.runtime, record=record, settings=settings,
        )
        if selected.authority != self.authority:
            raise ContextBudgetError("compaction Profile authority changed")
        if type(owner) is RoutingContextOwner:
            owner.require_compaction_grants(facts, selected)
        _require_scoped_context_grant(facts.authority, request.authority.scoped_grants[0], self.authority.payload)
        return True

    def _current_publication(self):
        publication = self.runtime._publication_metadata
        if (
            publication is None or publication.home != self.home
            or publication.storage_provider is not self.storage or publication.history is None
        ):
            raise ContextBudgetError("compaction runtime publication unavailable")
        return publication

    def require_in_session(self, session, *, scope):
        """Admit current Context authority once in the effect's original writer."""
        owner = self._context_owner
        publication, request = self._context_request(owner)
        facts = session.context_currentness_facts(request, scope=scope)
        current_publication, current_request = self._context_request(
            self._context_owner, acquisition_id=request.acquisition_id,
        )
        if (self._context_owner is not owner or current_publication is not publication
                or current_request != request):
            raise ContextBudgetError("context writer selectors changed")
        return self.require_facts(facts, request=request, publication=publication)

    def _require_grant_in_session(self, session):
        grant, _ = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=self.caller,
            capability_name=CONTEXT_COMPACT_CAPABILITY,
            risk_class="high",
            authority_scope_schema_id=self.authority.schema_id,
            authority_scope_digest=self.authority.digest,
        )
        if (
            grant is None
            or grant.status is not ScopedPermissionGrantStatus.ACTIVE
            or grant.authority_scope != self.authority.payload
        ):
            raise ContextBudgetError("exact Profile compaction authority required")
        return True

    def invoke(self, payload, operation):
        """Dispatch for CompactionOperation.run, which owns entry/return authority.

        The membrane's provider callbacks retain their own fresh guards. This
        adapter only constructs the envelope and decodes the returned value;
        another check here would duplicate the enclosing operation's boundary.
        """
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id=str(uuid4()),
            command_name="kernel.capability.invoke",
            command_origin=self.origin,
            caller_plugin_id=self.caller,
            capability_name=CONTEXT_COMPACT_CAPABILITY,
            requested_provider_id=self.provider_id,
            selected_provider_id=self.provider_id,
            selected_provider_plugin_id=self.plugin_id,
            selected_capability_name=CONTEXT_COMPACT_CAPABILITY,
            selected_risk_class="high",
            payload=payload,
        )
        preparation = CapabilityInvocationEnvelopePreparationResult(
            app_home=self.home,
            command_name=envelope.command_name,
            command_origin=self.origin,
            command_allowed=True,
            command_reason="admitted parent context preparation",
            caller_plugin_id=self.caller,
            capability_name=CONTEXT_COMPACT_CAPABILITY,
            requested_provider_id=self.provider_id,
            preparation_state="ready",
            preparation_reason="exact compaction capability admitted",
            payload_error=None,
            preflight=None,
            request_envelope=envelope,
        )
        result = _invoke_provider_handler_membrane(
            preparation=preparation,
            request_envelope=envelope,
            handler_ref=self.handler,
            plugin_source_roots=self.roots,
            vault=self.vault,
            storage_provider=self.storage,
            compaction_context=operation,
            operation_authority_guard=self.require_current,
        )
        if result.invocation_state == "outcome_unknown":
            raise CompactionOutcomeUnknown("compaction outcome unknown")
        if result.invocation_state != "succeeded" or result.response_envelope is None:
            raise ContextBudgetError("compaction provider failed")
        value = result.response_envelope.data
        if (
            not isinstance(value, Mapping)
            or set(value) != {"units"}
            or not isinstance(value["units"], Sequence)
            or isinstance(value["units"], str | bytes)
        ):
            raise ContextBudgetError("invalid_compaction_result")
        return {"units": list(value["units"])}


def _require_scoped_context_grant(authority, selector, payload):
    """Exact raw grant evidence is checked anew at each context boundary."""
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

    values = tuple(item for item in authority.scoped_grants if item.selector == selector)
    if len(values) != 1 or type(values[0]) is not RuntimeScopedGrantFacts:
        raise ContextBudgetError("context grant evidence unavailable")
    value = values[0]
    record = value.record
    if (
        record is None or record.status is not ScopedPermissionGrantStatus.ACTIVE
        or type(value.event_revision) is not int or value.event_revision <= 0
        or any(getattr(record, key) != getattr(selector, key) for key in (
            "caller_plugin_id", "capability_name", "risk_class", "authority_scope_schema_id",
            "authority_scope_digest",
        ))
        or canonical_json_bytes(record.authority_scope) != canonical_json_bytes(payload)
    ):
        raise ContextBudgetError("exact Profile compaction authority required")
