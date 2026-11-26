"""Serial MCP effects through exact Run authority and durable intent.

The gateway owns MCP and HTTPS. This host owns one-call context custody, strict
destination admission, approval/journal joins, and result publication. It does
not retry, expose a vault, launch a worker, or close an uncertain Run.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager, suppress
from threading import Event, current_thread
from typing import Any

from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    diagnostic_elapsed,
    diagnostic_monotonic,
    report_run_failure,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.local import (
    ToolInvocationOutcomeUnknown,
    ToolOAuthPreparationUnavailable,
)
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
    ToolSettlementAuthorityUnavailable,
)
from branespace.app.services.agents.tools.execution.provider_entry import (
    provider_binding_after_revalidation,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolUnavailable,
)
from branespace.app.services.governance.connections.execution.credentials import (
    MCP_NORMALIZED_TOOL_RESPONSE_LIMIT,
    create_tool_bearer_custody,
    release_prepared_bearer,
)
from branespace.app.services.governance.connections.network.policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.execution.exchange import ModelToolResultFrame
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    ToolHandle,
    ToolInvocationResult,
    ToolObservation,
    ToolProposalHandle,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import MAX_RESULT_BYTES, tool_timestamp
from branespace.kernel.domain.tools.remote.invocation import (
    McpToolInvokeRequest,
    McpToolInvokeResponse,
    validate_mcp_tool_invoke_response_for_request,
)


class RemoteToolExecutionUnavailable(RuntimeError):
    """Fixed failure without a remote settlement claim."""


class RemoteToolSettlementUnavailable(RuntimeError):
    """Known response publication was not acknowledged; inspect, never replay."""


class _InvokeContext:
    __slots__ = (
        "_owner",
        "_prepared",
        "_scope",
        "_seal",
        "_pin",
        "_schema",
        "_commitment",
        "_cutoff",
        "_thread",
        "_open",
        "_attempted",
        "_acknowledged",
        "_poisoned",
        "_admission_failed",
        "_provider_open",
        "_bearer",
        "_raw_admission",
        "_invocation_id",
        "_provider_finished",
        "_cleanup_finished",
        "_settled",
        "_observations",
    )

    def __init__(self, owner, prepared, scope, seal, pin, cutoff, commitment):
        self._owner, self._prepared, self._scope = owner, prepared, scope
        self._seal, self._pin, self._cutoff = seal, pin, cutoff
        self._schema = AgentToolArgumentsSchema.from_canonical_json(
            prepared.binding.payload["arguments_schema_canonical_json"]
        )
        self._commitment, self._thread = commitment, current_thread()
        self._open, self._attempted, self._acknowledged, self._poisoned = True, False, False, False
        self._admission_failed = False
        self._provider_open, self._bearer, self._raw_admission = True, None, None
        self._invocation_id = None
        self._provider_finished = self._cleanup_finished = self._settled = False
        admission = owner._admission
        if admission._prompt_observations is None:
            raise RemoteToolExecutionUnavailable("remote_tool_context_unavailable")
        self._observations = admission._prompt_observations

    def _require_local(self, *, provider=False):
        # Affinity precedes locks. No joined callback thread can borrow this call.
        if (
            current_thread() is not self._thread
            or not self._open
            or provider
            and not self._provider_open
            or self._poisoned
            or self._owner._closed.is_set()
            or self._owner._live is not self
            or self._prepared._catalog._closed.is_set()
            or self._prepared._catalog._authority._closed
            or time.monotonic_ns() >= self._cutoff
        ):
            raise RemoteToolExecutionUnavailable("remote_tool_context_unavailable")
        self._scope._run_while_active(lambda: None)

    def _require_live(self, *, provider=False):
        self._require_local(provider=provider)
        if self._owner._deadline(self._seal, self._cutoff) <= time.monotonic_ns():
            raise RemoteToolExecutionUnavailable("remote_tool_context_unavailable")

    @property
    def endpoint_projection(self):
        self._require_live(provider=True)
        return self._pin.projection

    def require_arguments_schema(self):
        self._require_live(provider=True)
        return self._schema

    def mark_dispatch_started(self, request_commitment_digest):
        try:
            self._require_live(provider=True)
            if self._attempted:
                raise ValueError
            self._attempted = True
            if (
                type(request_commitment_digest) is not str
                or request_commitment_digest != self._commitment
            ):
                raise ValueError
            cutoff = self._scope._run_while_active(lambda: self._owner._mark(self))
            if type(cutoff) is not int or not time.monotonic_ns() < cutoff <= self._cutoff:
                raise ValueError
            self._cutoff, self._acknowledged = cutoff, True
            return cutoff
        except Exception:
            self._poisoned = True
            raise RemoteToolExecutionUnavailable("remote_tool_dispatch_unavailable") from None

    def require_secret(self, requirement_name):
        try:
            self._require_live(provider=True)
            if self._bearer is None:
                prepared = release_prepared_bearer(self, requirement_name=requirement_name)
                if prepared is not NotImplemented:
                    return prepared
                self._bearer = create_tool_bearer_custody(self)
            return self._bearer.release_static_bearer(requirement_name)
        except Exception:
            return self._unavailable()

    def require_oauth_access_token(self):
        try:
            self._require_live(provider=True)
            if self._bearer is None:
                prepared = release_prepared_bearer(self)
                if prepared is not NotImplemented:
                    return prepared
                self._bearer = create_tool_bearer_custody(self)
            return self._bearer.release_oauth_access_token()
        except Exception:
            return self._unavailable()

    def admit_bearer_response(self, bounded_response_bytes):
        try:
            self._require_live(provider=True)
            if self._bearer is None:
                raise ValueError
            self._raw_admission = self._bearer.admit_raw(bounded_response_bytes)
            return self._raw_admission
        except Exception:
            return self._unavailable()

    def _admit_normalized(self, payload):
        self._require_live()
        if (
            self._prepared.binding.payload["authentication_class"] == "none"
            or not self._acknowledged
        ):
            return None
        if self._bearer is None:
            return self._unavailable()
        return self._bearer.admit_normalized(
            canonical_json_bytes(
                bounded_json_value(
                    payload, maximum_bytes=MCP_NORMALIZED_TOOL_RESPONSE_LIMIT, maximum_depth=4
                )
            ),
            raw_admission=self._raw_admission,
        )

    @property
    def _reflection_blocked(self):
        return self._bearer is not None and self._bearer.reflection_blocked

    def _unavailable(self):
        self._poisoned = True
        raise RemoteToolExecutionUnavailable("remote_tool_credential_unavailable")

    def _close(self):
        self._open = self._provider_open = False
        if self._bearer is not None:
            self._bearer.close()
        self._raw_admission = None
        self._cleanup_finished = True

    def __repr__(self):
        return "<private remote tool operation context>"

    def __copy__(self):
        raise TypeError("remote_tool_context_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("remote_tool_context_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_tool_context_is_nonserializable")


class RemoteFunctionToolExecutor:
    def __init__(
        self,
        *,
        admission: FunctionToolRunAdmission,
        journal: FunctionToolInvocationJournal,
        custody: RunToolCustody,
    ):
        if (
            type(admission) is not FunctionToolRunAdmission
            or type(journal) is not FunctionToolInvocationJournal
            or type(custody) is not RunToolCustody
            or len(admission._remote_tools)
            != sum(
                item.payload["source_class"] == "remote_mcp"
                for item in admission._bindings.bindings
            )
            or admission._requirements is None
            or journal._require_current != admission.require_current
            or journal._require_settlement_current
            not in {
                admission.require_current,
                admission.require_settlement_current,
            }
            or journal._storage is not admission._storage
            or journal._history != admission._history
            or journal._bindings != admission._bindings
            or (journal._run_id, journal._worker_generation, journal._model_scope)
            != (admission._run_id, admission._worker_generation, admission.model_scope)
        ):
            raise RemoteToolExecutionUnavailable("remote_tool_execution_binding_invalid")
        custody.require_run_binding(
            run_id=admission._run_id,
            worker_generation=admission._worker_generation,
            bindings=admission._bindings,
            model_scope=admission.model_scope,
        )
        self._admission, self._journal, self._custody = admission, journal, custody
        self._network = CatalogNetworkPolicy()
        self._thread, self._closed, self._busy, self._live = current_thread(), Event(), False, None
        self.reported_tool_error_invocation_id: str | None = None

    def invoke(
        self,
        *,
        proposal: ToolProposalHandle,
        tool: ToolHandle,
        arguments: Mapping[str, Any],
        approval: ToolOperationApproval,
        result_limit_bytes: int = MAX_RESULT_BYTES,
    ) -> ToolInvocationResult:
        if self._closed.is_set() or self._busy or current_thread() is not self._thread:
            raise RemoteToolExecutionUnavailable("remote_tool_execution_unavailable")
        self._busy = True
        invocation_id = report_home = None
        started = phase_started = diagnostic_monotonic()
        phase, provider_elapsed, provider_returned, reported = "preparation", 0.0, False, False
        response_code = None
        observation_lifetime = ExitStack()

        def report(error=None):
            nonlocal reported
            if reported:
                return
            reported = True
            with suppress(BaseException):
                now = diagnostic_monotonic()
                report_run_failure(
                    run_id=self._journal._run_id,
                    invocation_id=invocation_id,
                    stage="execution",
                    error=error,
                    tool_phase=phase,
                    elapsed_seconds=diagnostic_elapsed(started, now),
                    phase_seconds=diagnostic_elapsed(phase_started, now),
                    provider_call_inclusive_seconds=provider_elapsed,
                    provider_returned=provider_returned,
                    tool_response_code=response_code,
                )

        try:
            arguments = bounded_json_value(arguments)
            binding, commitment, model_move, model_call = self._custody.require_proposal(
                proposal,
                tool=tool,
                arguments=arguments,
            )
            if (
                type(approval) is not ToolOperationApproval
                or (
                    approval.payload["canonical_request_digest"],
                    approval.payload["source_model_move_id"],
                    approval.payload["proposal_id"],
                    approval.payload["saved_profile_tool_binding_digest"],
                )
                != (commitment, model_move, model_call, binding.digest)
                or binding.digest not in self._admission._remote_tools
            ):
                raise RemoteToolExecutionUnavailable("remote_tool_proposal_substituted")
            prepared = self._admission._remote_tools[binding.digest]
            observation_lifetime.enter_context(self._observe_invocation(prepared))
            value = binding.payload
            request = McpToolInvokeRequest(
                {
                    "schema_version": 1,
                    **{
                        key: value[key]
                        for key in (
                            "observed_catalog_digest",
                            "remote_tool_id",
                            "definition_digest",
                            "arguments_schema_digest",
                            "arguments_schema_canonical_json",
                        )
                    },
                    "arguments_canonical_json": canonical_json_bytes(arguments).decode("utf-8"),
                    "request_commitment_digest": commitment,
                }
            )
            seal = None
            if value["authentication_class"] == "oauth_bearer":
                from branespace.app.services.agents.tools.execution.provider_entry import (
                    reserve_with_current_credential,
                )
                from branespace.app.services.governance.authorizations.lifecycle.refresh import (
                    OAuthRefreshUnavailable,
                )

                prepared_reservation = NotImplemented
                readiness_error = None
                if (
                    getattr(self._refresh_before_reservation, "__func__", None)
                    is _REFRESH_BEFORE_RESERVATION
                ):
                    prepared_reservation = reserve_with_current_credential(
                        self._journal,
                        prepared,
                        self._admission,
                        approval,
                        arguments,
                        result_limit_bytes,
                    )
                if prepared_reservation is NotImplemented:
                    deadline = self._journal.preparation_deadline(approval)
                else:
                    seal, deadline, readiness_error = prepared_reservation
                if seal is None:
                    try:
                        if readiness_error is not None:
                            raise readiness_error
                        self._refresh_before_reservation(prepared, deadline)
                    except (OAuthRefreshUnavailable, ValueError) as error:
                        report_run_failure(
                            challenge_id=approval.payload["challenge_id"],
                            stage="credential_preparation",
                            error=error,
                        )
                        raise ToolOAuthPreparationUnavailable from None
            # Only this exact Run's concrete admission gate can consume approval.
            if seal is None:
                seal = self._journal.reserve(
                    approval=approval, arguments=arguments, result_limit_bytes=result_limit_bytes
                )
            invocation_id = self._journal.inspect(seal).reservation.payload["invocation_id"]
            report_home = prepared._catalog._authority._home
            context, entered = None, False
            try:
                phase, phase_started = "provider_admission", diagnostic_monotonic()
                with prepared._catalog._mounted.open_operation_scope() as scope:

                    def prepare():
                        item = provider_binding_after_revalidation(
                            self._journal, seal, prepared, self._admission
                        )
                        prepared._require_route_current()
                        cutoff = self._deadline(seal)
                        pin = self._network.prepare(
                            item.selection.endpoint_projection, deadline_ns=cutoff
                        )
                        return _InvokeContext(self, prepared, scope, seal, pin, cutoff, commitment)

                    context = scope._run_while_active(prepare)
                    self._live = context
                    envelope = self._envelope(context, request, approval)

                    def dispatch():
                        nonlocal entered, phase, phase_started, provider_elapsed, provider_returned
                        context._require_live()
                        prepared._require_route_current()
                        entered = True
                        phase, phase_started = "provider_call", diagnostic_monotonic()
                        try:
                            result = prepared._route._handler_callable(envelope, context)
                            provider_returned = True
                            return result
                        finally:
                            provider_elapsed = diagnostic_elapsed(phase_started)
                            # Revocation alone cannot prove that a running call ended.
                            context._provider_finished = True
                            context._provider_open = False

                    raw = scope._run_while_active(dispatch)
                    phase, phase_started = "response_validation", diagnostic_monotonic()
                    # Context access ends with the selected handler's synchronous call.
                    context._provider_open = False
                    if context._poisoned:
                        raise ValueError
                    admission = context._admit_normalized(
                        raw.data
                        if type(raw) is CapabilityInvocationResponseEnvelope
                        else raw.payload
                        if type(raw) is McpToolInvokeResponse
                        else raw
                    )
                    context._close()
                    result = self._response(raw, envelope, request)
                    response_code = result.get("failure_code", "succeeded")
                    if result["dispatch_evidence"] == "proven_no_bytes_sent":
                        self._journal.require_not_dispatched(seal)
                        if result["status"] != "failed" or context._acknowledged:
                            raise ValueError
                        phase, phase_started = "settlement", diagnostic_monotonic()
                        settled = self._no_effect(
                            seal, proposal, model_call, binding, diagnostic=result["failure_code"]
                        )
                        report()
                        return settled
                    if not context._acknowledged or self._journal.inspect(seal).dispatch is None:
                        raise ValueError
                    if result["status"] == "failed":
                        # A correlated error explains the stop. It cannot settle a remote effect.
                        if response_code in {"tool_failed", "tool_rejected"}:
                            self.reported_tool_error_invocation_id = invocation_id
                        self._unknown()
                    phase, phase_started = "settlement_currentness", diagnostic_monotonic()
                    # The settlement command below checks current authority in
                    # its own writer before any result can be published. Custom
                    # staging keeps the original checks on both sides of its callback.
                    checked_before_staging = not _original_result_staging(self)
                    scope._run_while_active(
                        lambda: (
                            self._require_current(context, settlement=True)
                            if checked_before_staging
                            else self._require_network_current(context)
                        )
                    )
                    phase, phase_started = "response_validation", diagnostic_monotonic()
                    frame = self._result_frame(
                        result, model_call, binding.definition.payload["tool_alias"]
                    )
                    size = sum(
                        len(frame.payload[key].encode("utf-8"))
                        for key in ("text_content", "canonical_json_content")
                        if key in frame.payload
                    )
                    if size > result_limit_bytes:
                        raise ValueError
                    observation = self._observation(model_call, binding, succeeded=True)
                    phase, phase_started = "settlement", diagnostic_monotonic()
                    settled = self._settle(
                        seal,
                        proposal,
                        observation,
                        frame,
                        size,
                        response_admission_digest=admission,
                        authority_checked_before_staging=checked_before_staging,
                    )
                    context._settled = True
                    return settled
            except (ToolInvocationOutcomeUnknown, RemoteToolSettlementUnavailable) as error:
                report(error)
                raise
            except BaseException as error:
                report(error)
                try:
                    self._journal.require_not_dispatched(seal)
                except Exception:
                    self._unknown(
                        "credential_reflection_blocked"
                        if context is not None and context._reflection_blocked
                        else "tool_invocation_outcome_unknown"
                    )
                if entered and not context._admission_failed:
                    self._close_custody()
                    raise RemoteToolExecutionUnavailable(
                        "remote_tool_response_integrity_failure"
                    ) from None
                return self._no_effect(seal, proposal, model_call, binding)
            finally:
                if context is not None:
                    if self._closed.is_set():
                        # Unknown outcomes retire execution custody. Recovery
                        # must acquire its own complete fresh closure evidence.
                        observation_lifetime.close()
                    self._finish_credential_custody(context)
                self._live = None
        except (ToolInvocationOutcomeUnknown, RemoteToolSettlementUnavailable) as error:
            report(error)
            # Reporting cannot replace the original effect uncertainty. Read only
            # this invocation; never re-enter provider or credential execution.
            if invocation_id is not None:
                with suppress(Exception):
                    from branespace.app.services.operational_failures.uncertainty import (
                        report_unknown_tool,
                    )

                    report_unknown_tool(
                        home=report_home,
                        invocation_id=invocation_id,
                        storage_provider=self._admission._storage.provider,
                        expected_history=self._admission._history,
                    )
            raise
        except BaseException as error:
            report(error)
            raise
        finally:
            try:
                observation_lifetime.close()
            finally:
                self._busy = False

    @contextmanager
    def _observe_invocation(self, prepared):
        """One approved invocation, including settlement; never a person wait."""
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        admission = self._admission

        def require_local():
            if (
                current_thread() is not self._thread
                or not self._busy
                or self._closed.is_set()
                or prepared._catalog._closed.is_set()
                or prepared._catalog._authority._closed
            ):
                raise RemoteToolExecutionUnavailable("remote_tool_context_unavailable")

        observed = admission._prompt_observations
        if observed is not None:
            storage = admission._storage
            if (
                type(observed) is not PreparationObservations
                or storage._prompt_observations is not observed
                or observed.provider is not storage.provider
                or observed.history != admission._history
                or observed.history != storage.history
            ):
                raise RemoteToolExecutionUnavailable("remote_tool_context_unavailable")
            require_local()
            observed.require_open()
            try:
                yield
            except BaseException:
                observed.discard_prompt_facts()
                raise
            finally:
                if self._closed.is_set():
                    # The enclosing Run owns this lifetime. Unknown effect
                    # cleanup gets fresh facts without retiring that owner.
                    observed.discard_prompt_facts()
            return

        publication = prepared._route._runtime_snapshot._publication_metadata
        observed = PreparationObservations(
            provider=admission._storage.provider,
            history=admission._history,
            require_local=require_local,
            runtime_cursor=publication.cursor
            if publication is not None
            and publication.storage_provider is admission._storage.provider
            and publication.history == admission._history
            else None,
        )
        admission._prompt_observations = observed
        try:
            with admission._storage.observe_prompt(observed):
                yield
        finally:
            observed.close()
            admission._prompt_observations = None

    def _finish_credential_custody(self, context):
        # Cleanup cannot settle a remote effect or replace the original outcome.
        # A failed local write keeps the existing use fence for explicit recovery.
        try:
            context._close()
            if (
                context._settled
                or context._reflection_blocked
                or not context._provider_finished
                or not context._attempted
                or context._prepared.binding.payload["authentication_class"] != "oauth_bearer"
            ):
                return
            with self._journal._transaction("remote_tool_credential_closure") as phase:
                record = self._journal._read_record(context._invocation_id, phase=phase)
                if record is None:
                    raise ValueError
                if record.dispatch is None or record.settlement is not None:
                    return

                def require_closed(current):
                    if (
                        current != record
                        or current.reservation.payload["invocation_id"] != context._invocation_id
                        or current_thread() is not self._thread
                        or context._thread is not self._thread
                        or self._live is not context
                        or not self._busy
                        or not context._provider_finished
                        or not context._cleanup_finished
                        or context._open
                        or context._provider_open
                    ):
                        raise RemoteToolExecutionUnavailable("remote_tool_custody_not_closed")

                phase.session.tool_invocations.close_credential_custody(
                    scope=phase.scope,
                    expected=record,
                    closure_method="provider_call_ended",
                    require_evidence=require_closed,
                )
        except BaseException:
            # Never include credentials, provider exception prose or result content.
            with suppress(Exception):
                logging.getLogger(__name__).warning("remote_tool_custody_closure_unconfirmed")

    def _refresh_before_reservation(self, prepared, deadline):
        from branespace.app.services.governance.authorizations.lifecycle.refresh import (
            refresh_oauth_authorization,
        )
        from branespace.app.services.governance.connections.catalog.saved_observations import (
            _SavedBindingObservation,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
            POINTER_SCHEMA_ID,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            value_digest,
        )

        catalog = prepared._catalog
        with self._admission._storage.read("remote_tool_refresh_readiness") as phase:
            item = prepared._binding_observation(
                maintenance=True,
                admitted_run=True,
                _storage_session=phase.session,
                _prompt_observations=self._admission._prompt_observations,
            )
            # The saved catalog owner already checked the current OAuth operation,
            # recipient, source and credential in this read. Only a refresh needs
            # the pointer. Reservation and bearer release each admit their own use.
            if (
                type(item) is _SavedBindingObservation
                and item.ready_credential_expires_at_ms is not None
                and item.ready_credential_expires_at_ms > deadline + 60_000
            ):
                return
            oauth = catalog._authority._oauth(
                item.selection, maintenance=True, storage_session=phase.session
            )
        if oauth.snapshot.lifecycle.state == "refreshing" or (
            oauth.metadata.payload["refresh_available"]
            and oauth.metadata.payload["expires_at_epoch_ms"] <= deadline + 60000
        ):
            refreshed = refresh_oauth_authorization(
                home=catalog._authority._home,
                plugin_source_roots=catalog._authority._roots,
                mounted_runtime=catalog._mounted,
                connection_id=item.selection.connection_id,
                expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, oauth.snapshot.pointer),
                operation_deadline_epoch_ms=deadline,
                vault=catalog._vault,
                storage_provider=catalog._authority._provider,
            )
            if refreshed.lifecycle.state == "outcome_unknown" or refreshed.lease.unresolved:
                raise ToolOAuthPreparationUnavailable("authorization_reconciliation_required")
            if refreshed.lifecycle.state != "ready" or refreshed.pointer == oauth.snapshot.pointer:
                raise ValueError
        elif oauth.metadata.payload["expires_at_epoch_ms"] <= deadline + 60000:
            raise ValueError

    def _deadline(self, seal, cutoff=None):
        # The journal enforces both of its clocks. The transport also observes
        # real UTC and uses the same process monotonic clock as the gateway.
        anchor = time.monotonic_ns()
        record = self._journal.inspect(seal)
        utc_deadline = (
            int(tool_timestamp(record.reservation.payload["deadline"]).timestamp()) * 1_000_000_000
        )
        result = min(
            self._journal.operation_deadline_ns(seal),
            anchor + utc_deadline - time.time_ns(),
            anchor + 60_000_000_000,
            cutoff if cutoff is not None else anchor + 60_000_000_000,
        )
        if result <= time.monotonic_ns():
            raise RemoteToolExecutionUnavailable("remote_tool_deadline_expired")
        return result

    def _require_network_current(self, context):
        if self._closed.is_set() or context._prepared._catalog._closed.is_set():
            raise RemoteToolExecutionUnavailable("remote_tool_execution_closed")
        self._network.require_current(
            context._pin, deadline_ns=self._deadline(context._seal, context._cutoff)
        )

    def _require_current(self, context, *, settlement=False, bearer=False):
        self._require_network_current(context)
        # The sealed journal revalidates this exact selected source, leaf scope and grants.
        if bearer:
            self._journal.revalidate_bearer(context._seal, settlement=settlement)
        elif settlement:
            self._journal.revalidate_settlement(context._seal)
        else:
            self._journal.revalidate(context._seal)

    def _mark(self, context):
        try:
            # Dispatch marking performs the fresh journal/authority check in
            # the same writer as its durable marker. A separate readback here
            # would acquire and validate those identical facts twice.
            self._require_network_current(context)
            self._journal.mark_dispatch_started(context._seal)
        except (
            FunctionToolAdmissionError,
            RemoteFunctionToolUnavailable,
            RemoteNetworkPolicyUnavailable,
            RemoteToolExecutionUnavailable,
        ):
            # This flag is no dispatch proof. Settlement still requires a fresh
            # canonical read proving that the exact marker was not committed.
            context._admission_failed = True
            raise
        return self._deadline(context._seal, context._cutoff)

    def _envelope(self, context, request, approval):
        provider = context._prepared._route._provider
        record = self._journal.inspect(context._seal)
        context._invocation_id = record.reservation.payload["invocation_id"]
        return CapabilityInvocationRequestEnvelope(
            invocation_id=record.reservation.payload["invocation_id"],
            command_name="agent.run.tool_use",
            command_origin=approval.payload["presenter_origin"],
            caller_plugin_id=self._journal.caller_for(context._seal),
            capability_name="mcp.tool.invoke",
            requested_provider_id=provider.provider_id,
            selected_provider_id=provider.provider_id,
            selected_provider_plugin_id=provider.provider_plugin_id,
            selected_capability_name=provider.capability_name,
            selected_risk_class=provider.risk_class.value,
            payload=request.payload,
        )

    @staticmethod
    def _response(raw, envelope, request):
        if type(raw) is CapabilityInvocationResponseEnvelope:
            if (
                raw.invocation_id,
                raw.provider_id,
                raw.provider_plugin_id,
                raw.capability_name,
            ) != (
                envelope.invocation_id,
                envelope.selected_provider_id,
                envelope.selected_provider_plugin_id,
                envelope.selected_capability_name,
            ):
                raise ValueError
            raw = raw.data
        if type(raw) is McpToolInvokeResponse:
            raw = raw.payload
        return validate_mcp_tool_invoke_response_for_request(raw, request.payload)

    @staticmethod
    def _result_frame(result, model_call, alias):
        fields = {
            target: result[source]
            for source, target in (
                ("result_text", "text_content"),
                ("result_canonical_json", "canonical_json_content"),
            )
            if source in result
        }
        kind = (
            "text_and_canonical_json"
            if len(fields) == 2
            else "text"
            if "text_content" in fields
            else "canonical_json"
        )
        return ModelToolResultFrame(
            {
                "schema_version": 1,
                "model_call_id": model_call,
                "tool_alias": alias,
                "settlement": "succeeded",
                "content_class": kind,
                **fields,
            }
        )

    @staticmethod
    def _observation(model_call, binding, *, succeeded, diagnostic="dispatch_not_started"):
        return ToolObservation(
            {
                "schema_id": "agent.run.sequential.tool_observation.v1",
                "schema_version": 1,
                "model_call_id": model_call,
                "tool_alias": binding.definition.payload["tool_alias"],
                "settlement": "succeeded" if succeeded else "failed",
                "failure_kind": None if succeeded else "unavailable",
                "effect_certainty": "confirmed" if succeeded else "no_effect",
                "stage": "response" if succeeded else "connection",
                "recovery": "engine_may_replan" if succeeded else "tool_disabled_for_run",
                "diagnostic_code": None if succeeded else diagnostic,
            }
        )

    def _no_effect(self, seal, proposal, model_call, binding, diagnostic="dispatch_not_started"):
        self._journal.require_not_dispatched(seal)
        observation = self._observation(model_call, binding, succeeded=False, diagnostic=diagnostic)
        return self._settle(seal, proposal, observation, None, 0)

    def _settle(
        self,
        seal,
        proposal,
        observation,
        frame,
        size,
        *,
        response_admission_digest=None,
        authority_checked_before_staging=False,
    ):
        try:
            move_id = self._journal.inspect(seal).reservation.payload["move_id"]
            staged = self._custody.prepare_known_result(
                proposal,
                source_move_id=move_id,
                frame=frame if frame is not None else observation.to_model_frame(),
                response_admission_digest=response_admission_digest,
            )
            self._journal.settle(
                seal,
                observation=observation,
                result_bytes=size,
                response_admission_digest=response_admission_digest,
            )
            result, transcript = self._custody.publish_known_result(staged)
            return ToolInvocationResult(observation, result, transcript)
        except ToolSettlementAuthorityUnavailable:
            if authority_checked_before_staging:
                self._close_custody()
                raise RemoteToolSettlementUnavailable(
                    "remote_tool_settlement_unavailable"
                ) from None
            self._unknown()
        except BaseException:
            self._close_custody()
            raise RemoteToolSettlementUnavailable("remote_tool_settlement_unavailable") from None

    def _close_custody(self):
        self._closed.set()
        self._custody.close()
        self._journal.close()

    def _unknown(self, diagnostic="tool_invocation_outcome_unknown"):
        self._close_custody()
        raise ToolInvocationOutcomeUnknown(diagnostic) from None

    def close(self):
        # Revokes future context access immediately, including during a provider call.
        self._closed.set()

    def __repr__(self):
        return "<private remote function tool executor>"

    def __copy__(self):
        raise TypeError("remote_tool_executor_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("remote_tool_executor_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_tool_executor_is_nonserializable")


_REFRESH_BEFORE_RESERVATION = RemoteFunctionToolExecutor._refresh_before_reservation
_RESULT_STAGING = tuple(
    (name, getattr(RemoteFunctionToolExecutor, name))
    for name in ("_result_frame", "_observation", "_settle")
)
_CUSTODY_STAGING = tuple(
    (name, getattr(RunToolCustody, name)) for name in ("_check", "prepare_known_result")
)
_BEARER_IMPLEMENTATIONS = tuple(
    tuple((name, getattr(kind, name)) for name in names)
    for kind, names in (
        (
            _InvokeContext,
            ("_require_local", "_require_live", "require_secret", "require_oauth_access_token"),
        ),
        (RemoteFunctionToolExecutor, ("_require_network_current", "_require_current", "_deadline")),
    )
)


def _original_result_staging(executor):
    if (
        type(executor) is not RemoteFunctionToolExecutor
        or type(executor._custody) is not RunToolCustody
    ):
        return False
    for owner, implementations in (
        (executor, _RESULT_STAGING),
        (executor._custody, _CUSTODY_STAGING),
    ):
        for name, original in implementations:
            actual = getattr(owner, name)
            if getattr(actual, "__func__", actual) is not original:
                return False
            if (
                name not in ("_result_frame", "_observation")
                and getattr(actual, "__self__", None) is not owner
            ):
                return False
    return True
