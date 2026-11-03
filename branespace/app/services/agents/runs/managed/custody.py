"""Personal-node custody and one-shot orchestration for a managed model turn."""

import hashlib
import json
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)
from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.governance.identity.contexts import read_active_context
from branespace.app.services.governance.identity.storage import (
    capture_origin_storage,
    origin_identity_session,
    origin_storage_scope,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    node_bearer_for_target,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    ManagedAgentRunOrigin,
    OriginAttemptAssignment,
    OriginAttemptPreparation,
    OriginCredentialReference,
    OriginCustodyError,
    OriginModelDispatchObservation,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.agent_runs.origin_custody import OriginAttemptCustodyRegistry
from branespace.kernel.services.branes.service import BraneRegistryService

from .client import ManagedExecutionClient
from .contracts import validate_attachment_recipient
from .origin import invoke_managed_origin_engine
from .wire import decode_facts


class LocalOriginCustodyUnavailable(RuntimeError):
    """Durable custody must be inspected; this error never authorizes retry."""


@contextmanager
def _session(home, *, storage_provider=None, expected_history=None, admission=None, readonly=False):
    try:
        with (
            origin_storage_scope(home, storage_provider) as provider,
            origin_identity_session(
                provider, readonly=readonly, expected_history=expected_history
            ) as (session, identity, _history, scope),
        ):
            if admission is not None:
                admission(identity.principal_id, session, scope)
            registry = OriginAttemptCustodyRegistry(
                attempts=session.origin_attempts,
                registry=BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session,
                ),
                events=session.events,
                transactions=session,
            )
            yield identity.principal_id, session.origin_attempts, registry, scope
    except ConversationStorageError, CoreStorageUnavailable:
        raise LocalOriginCustodyUnavailable("Personal origin custody is unavailable.") from None


def _capture_storage(home, storage_provider=None):
    if storage_provider is None:
        raise ConversationStorageError("Origin execution requires its owning selected storage.")
    provider = storage_provider
    with origin_identity_session(provider, readonly=True) as (_session, _identity, history, _scope):
        pass
    return provider, history


def _reference(prepared):
    return OriginCredentialReference(
        prepared.registration.credential_id,
        prepared.registration.verifier_digest,
        prepared.secret_ref,
    )


class LocalOriginAttempt:
    """Only non-secret references and acknowledged fact identities are durable."""

    def __init__(
        self,
        *,
        home,
        preparation,
        vault,
        node_credential,
        evidence_credential,
        storage_provider=None,
    ):
        provider, self._owned_storage = capture_origin_storage(home, storage_provider)
        try:
            provider, history = _capture_storage(home, provider)
            confirmed = True
            for prepared in (node_credential, evidence_credential):
                try:
                    node_bearer_for_target(
                        vault=vault, prepared=prepared, target=prepared.registration.target
                    )
                except Exception:
                    confirmed = False
            self._record_new(
                home=home,
                preparation=preparation,
                vault_confirmed=confirmed,
                storage_provider=provider,
                expected_history=history,
                admission=None,
            )
            if not confirmed:
                raise LocalOriginCustodyUnavailable(
                    "Origin vault custody is unconfirmed; retained references require inspection."
                )
        except BaseException as error:
            if self._owned_storage is not None:
                close_selected_storage(self._owned_storage, error=error)
            raise

    def close(self):
        if self._owned_storage is not None:
            self._owned_storage.close()
            self._owned_storage = None

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    @classmethod
    def _before_vault(cls, *, home, preparation, storage_provider, expected_history, admission):
        """Only the trusted send preparation callback creates this live object."""
        value = cls.__new__(cls)
        value._owned_storage = None
        value._record_new(
            home=home,
            preparation=preparation,
            vault_confirmed=False,
            storage_provider=storage_provider,
            expected_history=expected_history,
            admission=admission,
        )
        return value

    def _record_new(
        self, *, home, preparation, vault_confirmed, storage_provider, expected_history, admission
    ):
        self.home = Path(home)
        self._storage_provider = storage_provider
        self._expected_history, self._admission = expected_history, admission
        self._submission_claimed = False
        with _session(
            self.home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            admission=admission,
        ) as (
            principal,
            store,
            registry,
            scope,
        ):
            if (
                store.find_operation(preparation.binding.operation_id, local_principal_id=principal)
                is not None
            ):
                raise LocalOriginCustodyUnavailable(
                    "Origin operation already has custody; inspect it without submitting again."
                )
            record = registry.record_prepared(
                preparation,
                local_principal_id=principal,
                vault_confirmed=vault_confirmed,
                actor_id=principal,
                scope=scope,
            )
        self.record = record

    def _claim_submission(self):
        if (
            self._submission_claimed
            or not self.record.vault_confirmed
            or self.record.assignment is not None
            or self.record.unknown_phases
            or self.record.engine_entered
            or self.record.custody_state != "unresolved"
        ):
            raise LocalOriginCustodyUnavailable(
                "Origin attempt already has custody; never replay it."
            )
        self._submission_claimed = True

    def change(self, method, *values, **kwargs):
        admission = (
            self._admission
            if method
            in {"mark_engine_entered", "mark_model_start_requested", "mark_model_effect_entered"}
            else None
        )
        with _session(
            self.home,
            storage_provider=self._storage_provider,
            expected_history=self._expected_history,
            admission=admission,
        ) as (principal, _store, registry, scope):
            record = getattr(registry, method)(
                self.record.custody_id,
                *values,
                local_principal_id=principal,
                expected_revision=self.record.revision,
                actor_id=principal,
                scope=scope,
                **kwargs,
            )
        self.record = record
        return record

    def assign(self, response):
        value = response["assignment"]
        facts = decode_facts(value["facts"])
        assignment = OriginAttemptAssignment(
            ManagedAgentRunOrigin.from_payload(facts.initiator.payload["managed"]),
            value["job_id"],
            value["run_id"],
            value["move_id"],
            facts.binding.digest,
            facts.authority_scope.digest,
            facts.model_authority_scope.digest,
            value["accepted_event_id"],
            value["accepted_event_sequence"],
            value["retained_authority_id"],
            value["retained_authority_revision"],
        )
        return self.change("assign", assignment)

    def dispatch(self, value):
        return self.change(
            "record_model_dispatch",
            OriginModelDispatchObservation(
                value.child_model_invocation_id,
                value.intent_event.id,
                value.intent_event.sequence,
                value.started_event.id,
                value.started_event.sequence,
                value.retained_authority_id,
                value.retained_authority_revision,
            ),
        )

    def unknown(self, phase):
        self.change("observe_unknown", phase)


def _preserve_unknown(custody, phase, error):
    """Losing local observation cannot turn uncertain remote work into failure."""
    try:
        custody.unknown(phase)
        return True
    except Exception:
        error.add_note("Origin uncertainty recording is unconfirmed.")
        return False


class _CustodiedCallbacks:
    def __init__(self, custody, client):
        self.custody, self.client = custody, client

    def begin_model(self, request):
        self.custody.change("mark_model_start_requested", request.invocation_id)
        try:
            dispatch = self.client.begin_model(request)
        except TransactionOutcomeUnknownError as error:
            _preserve_unknown(self.custody, "model_start", error)
            raise
        self.custody.dispatch(dispatch)
        return dispatch

    def finish_model(self, dispatch, result):
        try:
            return self.client.finish_model(dispatch, result)
        except TransactionOutcomeUnknownError as error:
            _preserve_unknown(self.custody, "evidence", error)
            raise


def invoke_custodied_managed_turn(
    *,
    home,
    context,
    vault,
    node_credential,
    evidence_credential,
    node_id,
    node_revision,
    mounted_runtime,
    plugin_source_roots,
    conversation_id,
    preset_id,
    preset_revision,
    text_blocks,
    idempotency_key,
    attachments=(),
    attachment_egress_confirmed=False,
    attachment_recipient_digest=None,
    storage_provider=None,
):
    """One explicit invocation. A retry requires an independent future workflow.

    This keeps personal context/credential custody locally while all canonical
    conversations, turns and execution ledgers remain at the selected service.
    """

    if storage_provider is None:
        provider, owned = capture_origin_storage(home)
        try:
            result = invoke_custodied_managed_turn(
                home=home,
                context=context,
                vault=vault,
                node_credential=node_credential,
                evidence_credential=evidence_credential,
                node_id=node_id,
                node_revision=node_revision,
                mounted_runtime=mounted_runtime,
                plugin_source_roots=plugin_source_roots,
                conversation_id=conversation_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                text_blocks=text_blocks,
                idempotency_key=idempotency_key,
                attachments=attachments,
                attachment_egress_confirmed=attachment_egress_confirmed,
                attachment_recipient_digest=attachment_recipient_digest,
                storage_provider=provider,
            )
        except BaseException as error:
            close_selected_storage(owned, error=error)
            raise
        try:
            owned.close()
        except Exception:
            report_storage_cleanup_failure()
        return result

    provider, history = _capture_storage(home, storage_provider)

    def guard():
        read_active_context(
            home=home,
            storage_provider=provider,
            expected_history=history,
            context_id=context.context_id,
            expected_revision=context.revision,
            expected_configuration_digest=context.configuration.digest,
            expected_remote_scope=context.remote_scope,
        )

    guard()
    target = evidence_credential.registration.target
    if (
        target.service_origin != context.configuration.service_origin
        or target.authority_scope.store_id != context.configuration.store_id
        or target.authority_scope.history_id != context.configuration.history_id
        or target.authority_scope.context_id != context.configuration.context_id
        or target.authority_scope.principal_scope != context.remote_scope
        or target.attempt.node_id != node_id
    ):
        raise OriginCustodyError("Origin execution differs from the joined context.")
    request = _turn_request(
        conversation_id=conversation_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        text_blocks=text_blocks,
        idempotency_key=idempotency_key,
        attachments=attachments,
        attachment_egress_confirmed=attachment_egress_confirmed,
        attachment_recipient_digest=attachment_recipient_digest,
    )
    digest = _request_digest(request)
    preparation = OriginAttemptPreparation(
        context.context_id,
        context.revision,
        target.service_origin,
        target.attempt,
        _reference(node_credential),
        _reference(evidence_credential),
        digest,
    )
    custody = LocalOriginAttempt(
        home=home,
        preparation=preparation,
        vault=vault,
        node_credential=node_credential,
        evidence_credential=evidence_credential,
        storage_provider=provider,
    )
    return _invoke_new_custodied_turn(
        custody=custody,
        home=home,
        context=context,
        vault=vault,
        node_credential=node_credential,
        evidence_credential=evidence_credential,
        node_id=node_id,
        node_revision=node_revision,
        mounted_runtime=mounted_runtime,
        plugin_source_roots=plugin_source_roots,
        request=request,
        guard=guard,
    )


def _turn_request(
    *,
    conversation_id,
    preset_id,
    preset_revision,
    text_blocks,
    idempotency_key,
    attachments=(),
    attachment_egress_confirmed=False,
    attachment_recipient_digest=None,
):
    """Capture exact selectors and consent in custody, never material bytes."""
    selected = validate_agent_session_turn_attachments(
        attachments, attachment_egress_confirmed=attachment_egress_confirmed
    )
    validate_attachment_recipient(selected, attachment_recipient_digest)
    request = {
        "conversation_id": conversation_id,
        "preset_id": preset_id,
        "preset_revision": preset_revision,
        "text_blocks": list(text_blocks),
        "idempotency_key": idempotency_key,
    }
    if selected:
        request.update(
            attachments=[asdict(item) for item in selected],
            attachment_egress_confirmed=attachment_egress_confirmed,
            attachment_recipient_digest=attachment_recipient_digest,
        )
    return request


def _request_digest(request):
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    )


def _invoke_new_custodied_turn(
    *,
    custody,
    home,
    context,
    vault,
    node_credential,
    evidence_credential,
    node_id,
    node_revision,
    mounted_runtime,
    plugin_source_roots,
    request,
    guard,
):
    """Consume only a freshly prepared live owner; no record reconstruction or resume."""
    if type(custody) is not LocalOriginAttempt:
        raise LocalOriginCustodyUnavailable("Origin custody owner is unavailable.")
    expected = OriginAttemptPreparation(
        context.context_id,
        context.revision,
        evidence_credential.registration.target.service_origin,
        evidence_credential.registration.target.attempt,
        _reference(node_credential),
        _reference(evidence_credential),
        _request_digest(request),
    )
    if custody.home != Path(home) or custody.record.preparation != expected:
        raise LocalOriginCustodyUnavailable("Origin custody differs from this exact request.")
    custody._claim_submission()
    guard()
    client = ManagedExecutionClient(
        vault=vault,
        node_credential=node_credential,
        evidence_credential=evidence_credential,
        node_id=node_id,
        node_revision=node_revision,
        new_work_guard=guard,
        ca_file=context.configuration.service_ca_file,
        contextual=bool(request.get("attachments")),
    )
    submission = dict(request)
    if "attachments" in submission:
        submission["attachments"] = tuple(
            AgentSessionTurnAttachment(**item) for item in submission["attachments"]
        )
    try:
        accepted = client.submit(**submission)
    except TransactionOutcomeUnknownError as error:
        _preserve_unknown(custody, "submission", error)
        raise
    if accepted["duplicate"]:
        custody.unknown("submission")
        raise LocalOriginCustodyUnavailable(
            "Existing central receipt requires inspection, not replay."
        )
    return _execute_assigned_turn(
        custody=custody,
        client=client,
        accepted=accepted,
        home=home,
        vault=vault,
        mounted_runtime=mounted_runtime,
        plugin_source_roots=plugin_source_roots,
        guard=guard,
    )


def _execute_assigned_turn(
    *, custody, client, accepted, home, vault, mounted_runtime, plugin_source_roots, guard
):
    """Finish one live claimed origin owner after exact response validation.

    The queue's human transport can supply the acknowledged assignment, but no
    durable record or repeated receipt can reconstruct this live execution owner.
    """
    if (
        type(custody) is not LocalOriginAttempt
        or not custody._submission_claimed
        or custody.record.assignment is not None
        or custody.record.engine_entered
        or custody.record.unknown_phases
        or custody.record.custody_state != "unresolved"
        or accepted.get("duplicate") is not False
        or client.assignment is not accepted.get("assignment")
        or client.evidence_credential.registration.target.attempt
        != custody.record.preparation.binding
    ):
        raise LocalOriginCustodyUnavailable("Origin assignment has no fresh execution owner.")
    custody.assign(accepted)
    custody.change("mark_engine_entered")
    assignment = accepted["assignment"]
    facts = decode_facts(assignment["facts"])
    result = invoke_managed_origin_engine(
        app_home=home,
        mounted_runtime=mounted_runtime,
        plugin_source_roots=plugin_source_roots,
        origin=custody.record.assignment.origin,
        facts=facts,
        lifecycle=AgentRunLifecycle(
            assignment["job_id"], assignment["run_id"], assignment["move_id"]
        ),
        request=(
            AgentRunContextualRequest
            if facts.execution_profile == AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
            else AgentRunRequest
        ).from_payload(assignment["request"]),
        callbacks=_CustodiedCallbacks(custody, client),
        vault=vault,
        new_work_guard=guard,
        before_model_effect=lambda: custody.change("mark_model_effect_entered"),
        storage_provider=custody._storage_provider,
    )
    try:
        summary = client.complete(result)
    except TransactionOutcomeUnknownError as error:
        _preserve_unknown(custody, "engine_result", error)
        raise
    if summary["state"] in {"completed", "failed"}:
        custody.change("settle", owner=client)
    else:
        error = TransactionOutcomeUnknownError("Managed execution outcome is unknown.")
        if not _preserve_unknown(custody, "engine_result", error):
            raise error from None
    return summary, custody.record
