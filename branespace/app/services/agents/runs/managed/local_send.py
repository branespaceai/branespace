"""Prepare one explicit local send before any evidence-vault or remote effect."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID, uuid4, uuid5

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)
from branespace.app.services.governance.identity.local_nodes import prepared_credential
from branespace.app.services.governance.identity.storage import capture_origin_storage
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialTarget,
    admit_local_node_operator,
    node_bearer_for_target,
    prepare_node_credential,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.runs.managed_execution import (
    OriginAttemptPreparation,
    OriginCustodyError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.managed_identity import (
    LocalManagedContext,
    LocalManagedNodeBinding,
    PriorAttemptBinding,
)

from .custody import (
    LocalOriginAttempt,
    LocalOriginCustodyUnavailable,
    _capture_storage,
    _invoke_new_custodied_turn,
    _reference,
    _request_digest,
    _session,
    _turn_request,
)
from .operation import MANAGED_MODEL_EVIDENCE_CONTRACT


@dataclass(frozen=True, repr=False)
class PreparedOriginInvocation:
    """Live references for one bounded owner, never a restart/replay permit."""

    custody: LocalOriginAttempt
    node_credential: object
    evidence_credential: object
    guard: Callable[[], None]


def inspect_managed_operation(*, home, context_id, operation_id, storage_provider=None):
    """Personal custody inspection remains available after leaving a context.

    This returns no remote resource and does not authenticate or resume work.
    The fixed-home inbound owner must project only bounded custody metadata.
    """

    def owned_context(principal, session, _scope):
        if session.managed_contexts.get(context_id, local_principal_id=principal) is None:
            raise LocalOriginCustodyUnavailable("Personal managed context was not found.")

    with _session(
        home, storage_provider=storage_provider, admission=owned_context, readonly=True
    ) as (principal, store, _registry, _scope):
        record = store.find_operation(operation_id, local_principal_id=principal)
        if record is not None and record.preparation.context_id != context_id:
            raise LocalOriginCustodyUnavailable("Origin operation belongs to another context.")
        return record


def send_managed_turn(
    *,
    home,
    context,
    node_binding,
    operation_id,
    idempotency_key,
    command_origin,
    conversation_id,
    preset_id,
    preset_revision,
    text_blocks,
    mounted_runtime,
    plugin_source_roots,
    vault,
    attachments=(),
    attachment_egress_confirmed=False,
    attachment_recipient_digest=None,
    storage_provider=None,
):
    """One fresh local intent; a known operation is inspection-only, never resume.

    The transport fixes command_origin. Context and node records are selectors
    until their complete canonical records are reread on the selected personal
    store. Only this invocation's newly committed custody object reaches Engine
    execution. A deterministic attempt UUID identifies, but authorizes nothing.
    """

    if storage_provider is None:
        provider, owned = capture_origin_storage(home)
        try:
            result = send_managed_turn(
                home=home,
                context=context,
                node_binding=node_binding,
                operation_id=operation_id,
                idempotency_key=idempotency_key,
                command_origin=command_origin,
                conversation_id=conversation_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                text_blocks=text_blocks,
                mounted_runtime=mounted_runtime,
                plugin_source_roots=plugin_source_roots,
                vault=vault,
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
    if command_origin not in (LOCAL_HTTP_COMMAND_ORIGIN, LOCAL_CLI_COMMAND_ORIGIN):
        raise OriginCustodyError("Managed send requires an admitted local origin.")
    if (
        type(context) is not LocalManagedContext
        or type(node_binding) is not LocalManagedNodeBinding
    ):
        raise OriginCustodyError("Managed send context or node selector is invalid.")
    try:
        if type(operation_id) is not str or str(UUID(operation_id)) != operation_id:
            raise ValueError
        if type(conversation_id) is not str or str(UUID(conversation_id)) != conversation_id:
            raise ValueError
        if idempotency_key != operation_id or type(text_blocks) is not tuple:
            raise ValueError
        validate_preset_id(preset_id)
        validate_preset_revision(preset_revision)
        AgentRunRequest.from_payload(
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": text} for text in text_blocks],
                "metadata": {},
            }
        )
    except Exception:
        raise OriginCustodyError("Managed send identity or text request is invalid.") from None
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
    prepared = _prepare_origin_invocation(
        home=home,
        context=context,
        node_binding=node_binding,
        operation_id=operation_id,
        command_origin=command_origin,
        request=request,
        vault=vault,
        storage_provider=storage_provider,
    )
    return _invoke_new_custodied_turn(
        custody=prepared.custody,
        home=home,
        context=context,
        vault=vault,
        node_credential=prepared.node_credential,
        evidence_credential=prepared.evidence_credential,
        node_id=node_binding.node_id,
        node_revision=node_binding.node_revision,
        mounted_runtime=mounted_runtime,
        plugin_source_roots=plugin_source_roots,
        request=request,
        guard=prepared.guard,
    )


def _prepare_origin_invocation(
    *,
    home,
    context,
    node_binding,
    operation_id,
    command_origin,
    request,
    vault,
    storage_provider=None,
):
    """Shared custody preparation for the direct and exact queue owners.

    Each consumer validates its closed request first. This owner rereads canonical
    personal context/node facts and records references before any vault effect.
    """
    if (
        command_origin not in (LOCAL_HTTP_COMMAND_ORIGIN, LOCAL_CLI_COMMAND_ORIGIN)
        or type(context) is not LocalManagedContext
        or type(node_binding) is not LocalManagedNodeBinding
        or type(operation_id) is not str
        or str(UUID(operation_id)) != operation_id
    ):
        raise OriginCustodyError("Origin preparation requires an admitted exact local request.")
    request_digest = _request_digest(request)
    provider, expected_history = _capture_storage(home, storage_provider)

    def admit(principal, session, _scope):
        current_context = session.managed_contexts.get(
            context.context_id, local_principal_id=principal
        )
        current_node = session.local_node_bindings.get(
            node_binding.binding_id, local_principal_id=principal
        )
        if (
            current_context != context
            or context.state != "active"
            or current_node != node_binding
            or node_binding.state != "active"
            or not node_binding.vault_confirmed
            or node_binding.context_id != context.context_id
            or node_binding.context_revision != context.revision
            or node_binding.configuration_digest != context.configuration.digest
        ):
            raise LocalOriginCustodyUnavailable("Managed send context or node admission changed.")
        # Construction validates that this reference is exactly target-bound.
        prepared_credential(current_node)

    def guard():
        with _session(
            home,
            storage_provider=provider,
            expected_history=expected_history,
            admission=admit,
            readonly=True,
        ):
            pass

    with _session(
        home,
        storage_provider=provider,
        expected_history=expected_history,
        admission=admit,
        readonly=True,
    ) as (
        principal,
        store,
        _registry,
        _scope,
    ):
        if store.find_operation(operation_id, local_principal_id=principal) is not None:
            raise LocalOriginCustodyUnavailable("Origin operation already has custody; inspect it.")
    node_credential = prepared_credential(node_binding)
    node_bearer_for_target(
        vault=vault, prepared=node_credential, target=node_credential.registration.target
    )
    attempt = PriorAttemptBinding(
        node_binding.manifest.authority_scope,
        node_binding.node_id,
        operation_id,
        str(uuid5(UUID(operation_id), "branespace.managed-text-attempt.v1")),
        str(uuid4()),
        MANAGED_MODEL_EVIDENCE_CONTRACT,
    )
    target = NodeCredentialTarget(
        context.configuration.service_origin,
        attempt.authority_scope,
        "prior_attempt_evidence",
        attempt,
    )
    custody = None

    def persist(prepared):
        nonlocal custody
        custody = LocalOriginAttempt._before_vault(
            home=home,
            preparation=OriginAttemptPreparation(
                context.context_id,
                context.revision,
                target.service_origin,
                attempt,
                _reference(node_credential),
                _reference(prepared),
                request_digest,
            ),
            storage_provider=provider,
            expected_history=expected_history,
            admission=admit,
        )

    evidence = prepare_node_credential(
        vault=vault,
        target=target,
        operator=admit_local_node_operator(
            actor_id=principal, action="prepare_evidence", command_origin=command_origin
        ),
        persist_prepared=persist,
    )
    # prepare_node_credential returns only after exact vault readback. A failed
    # local confirmation commit stops here; no secret is regenerated or deleted.
    custody.change("confirm_vault")
    return PreparedOriginInvocation(custody, node_credential, evidence, guard)
