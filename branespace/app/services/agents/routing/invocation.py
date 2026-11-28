"""One admitted selection, with revocable custody and an exact optional classifier."""

from __future__ import annotations

import json
from contextlib import nullcontext
from dataclasses import dataclass, replace
from threading import current_thread
from time import monotonic_ns
from uuid import UUID, uuid4, uuid5

from branespace.app.services.agents.routing_profiles.authority import (
    require_routing_profile_authority,
)
from branespace.app.services.extensions.runtime import runtime_admission_unavailable_reason
from branespace.app.services.governance.capabilities.invocation_preflights.queries import (
    decide_capability_invocation_command,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_snapshot
from branespace.app.services.models.inference.bound_invocations import (
    _invoke_presealed_structured_model_inference,
    _preseal_model_inference_child,
)
from branespace.kernel.domain.agents.routing.contract import (
    ProfileRoutingRequest,
    ProfileRoutingResponse,
    validate_profile_routing_classifier_prompt,
    validate_profile_routing_response_for_request,
)
from branespace.kernel.domain.capabilities.capability_routing import CapabilityRouteRequest
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy

from .inspection import RouterBinding, inspect_router_binding


@dataclass(frozen=True, slots=True)
class RoutingInvocationResult:
    state: str
    target_alias: str | None = None
    reason_code: str | None = None
    router_invocation_id: str | None = None
    classifier_invocation_id: str | None = None


def classifier_invocation_id(invocation_id: str) -> str:
    """A planned child can be joined to its canonical model events after a crash."""
    return str(uuid5(UUID(invocation_id), "classifier"))


class _RoutingStopped(RuntimeError):
    pass


def invoke_profile_route(
    *,
    app_home,
    mounted_runtime,
    storage_provider: ConversationStorageProvider,
    profile,
    task_text_blocks,
    context_source,
    previous_target_alias,
    attachments,
    deadline_ns,
    cancellation,
    invocation_id,
    plugin_source_roots=(),
    vault=None,
    _binding=None,
) -> RoutingInvocationResult:
    """The caller owns reservation and settlement; this owner never dispatches a target."""
    context = None
    try:
        UUID(invocation_id)
        if type(deadline_ns) is not int or mounted_runtime is None:
            raise ValueError
        binding = (
            _binding
            if _binding is not None
            else inspect_router_binding(
                app_home,
                profile.document.router_provider_id,
                plugin_source_roots,
                mounted_runtime,
                storage_provider=storage_provider,
            )
        )
        if _binding is not None and (
            type(binding) is not RouterBinding
            or binding.storage_provider is not storage_provider
            or binding.provider_id != profile.document.router_provider_id
            or binding.home != app_home
            or binding.source_roots != tuple(plugin_source_roots)
        ):
            raise ValueError("Routing binding selection changed.")
        memory_aliases = getattr(
            getattr(context_source, "context_owner", None), "memory_candidate_aliases", ()
        )
        request = ProfileRoutingRequest(
            {
                "schema_version": 1,
                "task_text": "\n\n".join(task_text_blocks),
                "history_handle": uuid4().hex,
                "task_handle": uuid4().hex,
                "candidates": [
                    {
                        "alias": item.alias,
                        "label": "Saves and recalls memories"
                        if item.alias in memory_aliases
                        else "Run profile",
                        "description": item.description,
                    }
                    for item in profile.document.candidates
                ],
                "attachments": list(attachments),
                "previous_alias": previous_target_alias or "",
            }
        )
        with mounted_runtime.open_operation_scope() as scope:
            context = _RoutingContext(
                home=app_home,
                roots=plugin_source_roots,
                mounted=mounted_runtime,
                profile=profile,
                binding=binding,
                storage_provider=storage_provider,
                request=request,
                context_source=context_source,
                deadline=deadline_ns,
                cancellation=cancellation,
                invocation_id=invocation_id,
                vault=vault,
                scope=scope,
            )
            try:
                _wait_for_entry_authority(context)
                raw = scope._run_while_active(
                    lambda: binding.route._handler_callable(request, context=context)
                )
                context.require_current()
                if context.failure is not None:
                    raise _RoutingStopped
                response = (
                    raw if type(raw) is ProfileRoutingResponse else ProfileRoutingResponse(raw)
                )
                validate_profile_routing_response_for_request(request, response)
                return RoutingInvocationResult(
                    state=response.outcome,
                    target_alias=response.target_alias or None,
                    router_invocation_id=invocation_id,
                    classifier_invocation_id=context.child_id if context.used else None,
                )
            finally:
                context.close()
    except Exception:
        if (
            context is not None
            and context.failure is not None
            and context.failure[0] == "outcome_unknown"
        ):
            state, reason = context.failure
        elif cancellation.is_set():
            state, reason = "cancelled", "routing_cancelled"
        elif context is not None and context.failure is not None:
            state, reason = context.failure
        elif monotonic_ns() >= deadline_ns:
            state, reason = "outcome_unknown", "routing_deadline"
        else:
            state, reason = "failed", "routing_unavailable"
        return RoutingInvocationResult(
            state=state,
            reason_code=reason,
            router_invocation_id=invocation_id,
            classifier_invocation_id=(
                context.child_id if context is not None and context.used else None
            ),
        )


def _wait_for_entry_authority(context: _RoutingContext) -> None:
    """Retry only the host's read before the routing plugin receives the request."""
    while True:
        try:
            context.require_current()
        except ScopedPermissionGrantReadError as error:
            # The joined grant reader preserves the lease refusal as its cause.
            if not isinstance(error.__cause__, TransactionAdmissionBusy):
                raise
        except TransactionAdmissionBusy:
            pass
        else:
            context._live()
            return

        # A full admission queue can refuse immediately. Yield between reads
        # and stay within this same attempt's cancellation and time budget.
        remaining = max(0, context.deadline - monotonic_ns()) / 1_000_000_000
        if context.cancellation.wait(min(0.1, remaining)):
            context._fail("cancelled", "routing_cancelled")
        if monotonic_ns() >= context.deadline:
            context._fail("failed", "routing_storage_busy")


class _RoutingContext:
    def __init__(
        self,
        *,
        home,
        roots,
        mounted,
        profile,
        binding,
        storage_provider,
        request,
        context_source,
        deadline,
        cancellation,
        invocation_id,
        vault,
        scope,
    ):
        self.home, self.roots, self.mounted = home, roots, mounted
        self.profile, self.binding, self.request = profile, binding, request
        self.storage_provider = storage_provider
        self.context_source = context_source
        self.deadline, self.cancellation, self.scope = deadline, cancellation, scope
        self.child_id, self.vault = classifier_invocation_id(invocation_id), vault
        self.owner = current_thread()
        self.active, self.used, self.failure = True, False, None
        self.phase = "preparing"
        self._graph_observations = None
        from branespace.app.services.agents.routing.context import RoutingContextOwner
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        source_owner = getattr(context_source, "context_owner", None)
        publication = binding.runtime._publication_metadata
        if (
            type(source_owner) is RoutingContextOwner
            and publication is not None
            and source_owner.storage_provider is storage_provider
            and publication.storage_provider is storage_provider
        ):
            observed = source_owner.prompt_observations
            if observed is None:
                observed = PreparationObservations(
                    provider=storage_provider,
                    history=publication.history,
                    require_local=self._live,
                    runtime_cursor=publication.cursor,
                )
            elif (
                type(observed) is not PreparationObservations
                or observed.provider is not storage_provider
                or observed.history != publication.history
            ):
                raise ValueError("Routing history observation belongs to another owner.")
            try:
                self.context_source = replace(
                    context_source,
                    context_owner=replace(source_owner, prompt_observations=observed),
                )
            except BaseException:
                observed.close()
                raise
            self._graph_observations = observed

    def _live(self):
        if not self.active or current_thread() is not self.owner:
            self._fail("failed", "routing_context_expired")
        if self.failure is not None:
            raise _RoutingStopped("Routing context is unavailable.")
        self.scope.ensure_active()
        if self.cancellation.is_set():
            self._fail("cancelled", "routing_cancelled")
        if monotonic_ns() >= self.deadline:
            self._fail(
                "outcome_unknown" if self.phase == "dispatching" else "failed", "routing_deadline"
            )

    def _fail(self, state, reason):
        if self.failure is None or state == "outcome_unknown":
            self.failure = (state, reason)
        raise _RoutingStopped("Routing context is unavailable.")

    @property
    def plugin_settings(self):
        self._live()
        return self.binding.plugin_settings

    @property
    def classifier_available(self):
        self._live()
        return self.binding.classifier is not None

    def require_current(self, context_request=None, *, storage_session=None):
        self._live()
        binding = self.binding
        if (
            runtime_admission_unavailable_reason(
                binding.runtime, caller_plugin_id=binding.plugin_id
            )
            is not None
        ):
            self._fail("failed", "routing_runtime_changed")
        from .context import RoutingContextOwner, read_routing_context_current

        context_facts = NotImplemented
        source_owner = getattr(self.context_source, "context_owner", None)
        if (
            type(source_owner) is RoutingContextOwner
            and source_owner.profile == self.profile
            and source_owner.binding is binding
            and source_owner.storage_provider is self.storage_provider
            and binding.home == self.home
            and binding.source_roots == tuple(self.roots)
        ):
            request = context_request
            if request is None:
                from branespace.app.services.agents.routing_profiles.authority import (
                    routing_profile_grant_requests,
                )
                from branespace.kernel.ports.governance.authority_storage import (
                    RuntimeAuthorityRequest,
                )
                from branespace.kernel.ports.models.currentness import ContextCurrentnessRequest

                publication = binding.runtime._publication_metadata
                if publication is None:
                    self._fail("failed", "routing_runtime_changed")
                grants = routing_profile_grant_requests(record=self.profile, binding=binding)
                request = ContextCurrentnessRequest(
                    str(uuid4()),
                    RuntimeAuthorityRequest(
                        publication.history,
                        (publication.cursor,),
                        (binding.plugin_id,),
                        tuple(value.grant for _, value, _, _ in grants),
                        include_identity=True,
                    ),
                    source_owner.principal,
                    source_owner.conversation_id,
                    source_owner.currentness_selector(),
                    fresh_authority=True,
                )
            context_facts = read_routing_context_current(
                owner=source_owner,
                binding=binding,
                request=request,
                storage_session=storage_session,
                changes=self._fail,
            )
            self._live()
        if context_facts is NotImplemented:
            with (
                runtime_authority_snapshot(
                    home=self.home,
                    runtime_loading_result=binding.runtime,
                    storage_provider=self.storage_provider,
                )
                if storage_session is None
                else nullcontext(storage_session)
            ) as session:
                session.require_coherent_read()
                binding.require_runtime_current(self.home, self.roots, storage_session=session)
                if session.routing_profiles.get(self.profile.profile_id) != self.profile:
                    self._fail("failed", "routing_profile_changed")
                settings = session.settings.get(plugin_id=binding.plugin_id)
                if (None if settings is None else settings.revision) != binding.settings_revision:
                    self._fail("failed", "routing_settings_changed")
                binding.require_session_current(session)
                require_routing_profile_authority(
                    session.scoped_permissions, record=self.profile, binding=binding
                )
                context_facts = (
                    None
                    if context_request is None
                    else session.context_currentness_facts(context_request, scope=None)
                )
        # Dedicated host admission uses the original caller's exact disclosure
        # grant. Optional routing is not a dependency of ordinary conversations.
        decision = CapabilityRoutePolicy(binding.runtime.active_capabilities).decide(
            CapabilityRouteRequest(capability_name="profile.route", provider_id=binding.provider_id)
        )
        command = decide_capability_invocation_command(command_origin=LOCAL_HTTP_COMMAND_ORIGIN)
        if decision.selected_provider is None or not command.allowed:
            self._fail("failed", "routing_authority_denied")
        return context_facts if context_request is not None else None

    def invoke_bound_classifier(self, prompt, /, *, layout=None, max_output_tokens=None):
        try:
            self._live()
            if self.used:
                self._fail("failed", "routing_classifier_already_used")
            # Consume the single attempt before validating its arguments. A plugin
            # cannot catch a malformed request and use that to retry classifier egress.
            self.used = True
            validate_profile_routing_classifier_prompt(prompt)
            if type(layout) is not tuple or layout != (
                self.request.history_handle,
                self.request.task_handle,
            ):
                self._fail("failed", "routing_classifier_invalid")
            if max_output_tokens is not None and (
                type(max_output_tokens) is not int or max_output_tokens <= 0
            ):
                self._fail("failed", "routing_classifier_invalid")
            classifier = self.binding.classifier
            if classifier is None:
                self._fail("failed", "routing_classifier_unavailable")
            route = classifier.route
            child = _preseal_model_inference_child(
                caller_activation=self.binding.route._activation,
                provider=route._provider,
                provider_activation=route._activation,
                provider_contract=route._sidecar,
                authority_scope=classifier.authority_scope,
                loading_result=self.binding.runtime,
                app_home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                storage_provider=self.storage_provider,
            )
            result = _invoke_presealed_structured_model_inference(
                app_home=self.home,
                plugin_source_roots=self.roots,
                child=child,
                text_inputs=(prompt,),
                result_schema_canonical_json=_result_schema(self.request),
                max_result_bytes=2_048,
                # Omission leaves generation defaults with the model provider.
                # The small admitted decision remains bounded independently.
                max_output_tokens=max_output_tokens,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=self.vault,
                pre_provider_revalidation=self._revalidate_for_model,
                pre_provider_read_revalidation=self._revalidate_model_in_read,
                invocation_id=self.child_id,
                on_provider_entry=lambda: setattr(self, "phase", "dispatching"),
                prepare_context=lambda prepared: self._prepare_context(prepared, prompt, layout),
            )
            self.phase = "settled"
            if result.invocation_state != "succeeded" or result.response is None:
                self._fail(
                    "outcome_unknown" if result.invocation_state == "outcome_unknown" else "failed",
                    "routing_classifier_" + result.invocation_state,
                )
            self.require_current()
            response = ProfileRoutingResponse(result.response.value)
            validate_profile_routing_response_for_request(self.request, response)
            return response
        except Exception:
            if self.failure is None:
                self.failure = ("failed", "routing_classifier_invalid")
            raise _RoutingStopped("Routing classifier is unavailable.") from None

    def _prepare_context(self, prepared, instructions, handles):
        from branespace.app.services.agents.routing.layout import RoutingContextLayout
        from branespace.app.services.models.context.composition import prepare_conversation_request
        from branespace.kernel.domain.model_context.compaction import (
            CompactionOutcomeUnknown,
            InitialContextProgressBusy,
        )
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommittedCleanupError,
            TransactionOutcomeUnknownError,
        )

        try:
            layout = RoutingContextLayout.capture(
                source=self.context_source,
                request=self.request,
                layout=handles,
                instructions=instructions,
                payload=prepared.request_envelope.payload,
            )
            return prepare_conversation_request(
                layout=layout,
                home=self.home,
                roots=self.roots,
                runtime=self.binding.runtime,
                request=prepared.request_envelope,
                model_scope=self.binding.classifier.authority_scope,
                require_model_current=self._revalidate_for_model,
                read_model_context_current=self._read_context_current,
                read_model_context_dispatch=self._read_context_current,
                vault=self.vault,
            )
        except (
            CompactionOutcomeUnknown,
            TransactionOutcomeUnknownError,
            TransactionCommittedCleanupError,
        ):
            self._fail("outcome_unknown", "routing_context_outcome_unknown")
        except InitialContextProgressBusy:
            self._fail("failed", "routing_storage_busy")

    def _read_context_current(self, request):
        from branespace.app.services.agents.routing.context import read_routing_context_current

        self._live()
        if getattr(self.require_current, "__func__", None) is not _ROUTING_CURRENT:
            return self.require_current(request)
        source, binding, profile = self.context_source, self.binding, self.profile
        if (
            runtime_admission_unavailable_reason(
                binding.runtime, caller_plugin_id=binding.plugin_id
            )
            is not None
        ):
            self._fail("failed", "routing_runtime_changed")
        owner = None if source is None else source.context_owner
        if owner is not None and owner.profile != self.profile:
            self._fail("failed", "routing_profile_changed")
        facts = read_routing_context_current(owner=owner, binding=binding, request=request)
        if facts is NotImplemented:
            return self.require_current(request)
        self._live()
        if (
            self.context_source is not source
            or self.binding is not binding
            or self.profile is not profile
        ):
            self._fail("failed", "routing_context_expired")
        decision = CapabilityRoutePolicy(binding.runtime.active_capabilities).decide(
            CapabilityRouteRequest(capability_name="profile.route", provider_id=binding.provider_id)
        )
        command = decide_capability_invocation_command(command_origin=LOCAL_HTTP_COMMAND_ORIGIN)
        if decision.selected_provider is None or not command.allowed:
            self._fail("failed", "routing_authority_denied")
        return facts

    def _revalidate_for_model(self):
        try:
            self.require_current()
        except Exception:
            return "unavailable"
        return None

    def _revalidate_model_in_read(self, session):
        try:
            self.require_current(storage_session=session)
        except Exception:
            return "unavailable"
        return None

    def close(self):
        if self._graph_observations is not None:
            self._graph_observations.close()
        self.active = False
        self.request = None
        self.context_source = None
        self.vault = None


_ROUTING_CURRENT = _RoutingContext.require_current


def _result_schema(request):
    return json.dumps(
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "schema_version": {"type": "integer", "enum": [1]},
                "outcome": {"type": "string", "enum": ["selected", "uncertain"]},
                "target_alias": {
                    "type": "string",
                    "enum": [""] + [c["alias"] for c in request.candidates],
                },
            },
            "required": ["schema_version", "outcome", "target_alias"],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
