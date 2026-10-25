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
    document = record.document
    if (reason := compaction_configuration_error(runtime, document)) is not None:
        raise ContextBudgetError(reason)
    _, activation = compaction_binding(
        runtime, document.compaction_provider_id, document.compaction_provider_plugin_id
    )
    settings = session.settings.get(plugin_id=activation.plugin_id)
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
        provider_id,
        plugin_id,
        command_origin,
        require_current,
        profile_record,
        require_profile_current=None,
        vault=None,
    ):
        self.home, self.roots, self.runtime, self.storage = home, roots, runtime, storage_provider
        self.caller, self.provider_id, self.plugin_id = caller_plugin_id, provider_id, plugin_id
        self.origin, self._outer, self.vault = command_origin, require_current, vault
        self.handler, self.activation = compaction_binding(runtime, provider_id, plugin_id)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            selection = read_compaction_selection(
                session=session, runtime=runtime, record=profile_record
            )
        self.authority = selection.authority
        self._profile_current = require_profile_current
        self._settings = self._read_settings()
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
        self.require_current()

    def _read_settings(self):
        self._outer()
        publication = self.runtime._publication_metadata
        if (
            publication is None
            or publication.home != self.home
            or publication.storage_provider is not self.storage
        ):
            raise ContextBudgetError("compaction runtime publication unavailable")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            changes = session.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
            if changes.invalidate_all or changes.changed_keys:
                raise ContextBudgetError("compaction runtime changed")
            value = session.settings.get(plugin_id=self.plugin_id)
        if value is not None and value.manifest_digest != self.activation.manifest_digest:
            raise ContextBudgetError("compaction settings activation changed")
        return value

    def require_current(self):
        if self._read_settings() != self._settings:
            raise ContextBudgetError("compaction settings changed")
        if (
            runtime_admission_unavailable_reason(self.runtime, caller_plugin_id=self.caller)
            is not None
            or not self.runtime.active_capabilities.has_plugin(self.caller)
            or not self.runtime.active_capabilities.plugin_requires(
                self.caller, CONTEXT_COMPACT_CAPABILITY
            )
        ):
            raise ContextBudgetError("compaction capability unavailable")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.require_in_session(session)
        return True

    def require_in_session(self, session, *, scope=None):
        """Revalidate exact retention authority inside the source transaction."""
        session.require_coherent_read()
        if self._profile_current is not None:
            self._profile_current(session, scope=scope)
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
        self.require_current()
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
        self.require_current()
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
