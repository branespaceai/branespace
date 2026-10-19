"""Transaction-owning composition for the closed origin execution surface."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from branespace.app.services.agents.sessions.personal.artifacts import (
    read_private_attachment_blocks,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialError,
    NodeCredentialRegistration,
    NodeCredentialTarget,
    parse_node_bearer,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    PriorAttemptBinding,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.governance.managed_access import (
    MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
    MANAGED_EXECUTION_CONTRACT,
    ManagedEndpointError,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .completion import complete_managed_engine_in_transaction
from .model import begin_model_in_transaction, finish_model_in_transaction
from .operation import MANAGED_MODEL_EVIDENCE_CONTRACT
from .runtime_contracts import RegisteredManagedContracts, require_managed_runtime_contracts_current
from .turns import accept_managed_turn_in_transaction, node_registry
from .wire import (
    decode_dispatch,
    decode_engine_result,
    decode_model_result,
    decode_request,
    encode_attempt,
    encode_dispatch,
    encode_facts,
)


def _object(value, names):
    if type(value) is not dict or set(value) != set(names.split()):
        raise ManagedEndpointError("invalid_request")
    return value


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ManagedEndpointError("invalid_request")
    return value


def _revision(value):
    if type(value) is not int or value < 1:
        raise ManagedEndpointError("invalid_request")
    return value


def _turn_summary(turn):
    return {"turn_id": turn.turn_id, "state": turn.state, "revision": turn.revision}


class ManagedExecutionApplication:
    """One explicitly selected, registered model-only profile.

    Registration is obtained from the actual selected runtime loader. Each new
    operation revalidates its canonical publication under the writer gate. An
    old publication may still validate historical evidence, never new effects.
    """

    def __init__(self, *, home, storage, namespace, service_origin, contracts, clock=None):
        if contracts is not None and (
            type(contracts) is not RegisteredManagedContracts
            or contracts.publication.storage_provider is not storage
            or contracts.publication.home != resolve_home(Path(home))
        ):
            raise ValueError("Managed runtime publication must match the selected service.")
        self.home, self.storage, self.namespace = Path(home), storage, namespace
        self.service_origin, self.contracts = service_origin, contracts
        # Recovery composition may omit present-day plugin registration. Only
        # exact retained evidence remains available; new-work currentness fails.
        self.clock = clock or (lambda: datetime.now(UTC))

    @property
    def contextual_available(self):
        # Protocol support also retains late evidence when today's runtime is unavailable.
        return True

    def check_contextual_body(
        self, *, job_id, operation_kind, evidence_authorization=None, **authority
    ):
        """Authenticate the exact attempt before allocating a large request body.

        This gives no continuing admission: the complete operation rechecks all
        relevant current authority after body intake under its own transaction.
        """
        from .model import _require_target
        from .operation import read_managed_operation

        if authority["contract"] != MANAGED_CONTEXTUAL_EXECUTION_CONTRACT or operation_kind not in (
            "begin_model",
            "model_evidence",
        ):
            raise ManagedEndpointError("invalid_request")

        def operation(session, scope, proof):
            owned = read_managed_operation(session, scope, job_id=_uuid(job_id))
            _require_target(
                self.namespace, session, scope, owned, new_work=operation_kind == "begin_model"
            )
            if not owned.turn.attachments:
                raise ManagedEndpointError("invalid_request")
            registry = node_registry(session)
            evidence = proof
            if operation_kind == "begin_model":
                node = session.enrolled_nodes.get_node(owned.origin.node_id, scope=scope)
                if node is None:
                    raise EnrolledNodeDenied("Node authority is unavailable.")
                registry.authenticate_new_work(
                    node.node_id,
                    authority_scope=owned.authority,
                    credential_id=proof.credential_id,
                    presented_digest=proof.presented_digest,
                    expected_revision=node.revision,
                    scope=scope,
                )
                evidence = _proof(evidence_authorization)
            candidates = tuple(
                item
                for item in session.enrolled_nodes.list_attempts_for_operation(
                    owned.origin.operation_id, scope=scope
                )
                if item.credential_id == evidence.credential_id
                and item.binding == owned.attempt_binding
            )
            if len(candidates) != 1:
                raise EnrolledNodeDenied("Exact evidence custody is unavailable.")
            retained = candidates[0]
            registry.authenticate_prior_attempt(
                retained.authority_id,
                binding=owned.attempt_binding,
                credential_id=evidence.credential_id,
                presented_digest=evidence.presented_digest,
                expected_revision=retained.revision,
                scope=scope,
            )

        self._execute(operation, **authority)

    def node_proof(self, *, payload, **authority):
        def operation(session, scope, proof):
            body = _object(payload, "node_id node_revision challenge")
            node = session.enrolled_nodes.get_node(_uuid(body["node_id"]), scope=scope)
            if node is None:
                raise EnrolledNodeDenied("Node authority is unavailable.")
            stamp = self.namespace.stamp
            if (node.authority_scope.store_id, node.authority_scope.history_id) != (
                stamp.store_id,
                stamp.history_id,
            ):
                raise EnrolledNodeDenied("Node authority belongs to another history.")
            node = node_registry(session).authenticate_new_work(
                node.node_id,
                authority_scope=node.authority_scope,
                credential_id=proof.credential_id,
                presented_digest=proof.presented_digest,
                expected_revision=_revision(body["node_revision"]),
                scope=scope,
            )
            return {
                "schema_version": 1,
                "service_origin": self.service_origin,
                **node.authority_scope.payload(),
                "service_generation": self.namespace.stamp.generation,
                "node_id": node.node_id,
                "node_revision": node.revision,
                "credential_id": node.credential_id,
                "purpose": "new_work",
                "challenge": _uuid(body["challenge"]),
            }

        return self._execute(operation, **authority)

    def submit(self, *, payload, **authority):
        contextual = authority["contract"] == MANAGED_CONTEXTUAL_EXECUTION_CONTRACT

        def operation(session, scope, proof):
            body = _object(
                payload,
                "node_id node_revision origin_generation_id operation_id attempt_id "
                "conversation_id preset_id preset_revision text_blocks idempotency_key "
                "evidence_credential_id evidence_verifier_digest"
                + (
                    " attachments attachment_egress_confirmed attachment_recipient_digest"
                    if contextual
                    else ""
                ),
            )
            node = session.enrolled_nodes.get_node(_uuid(body["node_id"]), scope=scope)
            if node is None:
                raise EnrolledNodeDenied("Node authority is unavailable.")
            registered = require_managed_runtime_contracts_current(
                session, scope, self.contracts, contextual=contextual
            )
            attachments = ()
            if contextual:
                if type(body["attachments"]) is not list or not 1 <= len(body["attachments"]) <= 8:
                    raise ManagedEndpointError("invalid_request")
                attachments = tuple(
                    AgentSessionTurnAttachment(**item) for item in body["attachments"]
                )
            generation = _uuid(body["origin_generation_id"])
            operation_id, attempt_id = _uuid(body["operation_id"]), _uuid(body["attempt_id"])
            binding = PriorAttemptBinding(
                node.authority_scope,
                node.node_id,
                operation_id,
                attempt_id,
                generation,
                MANAGED_MODEL_EVIDENCE_CONTRACT,
            )
            evidence = NodeCredentialRegistration(
                _uuid(body["evidence_credential_id"]),
                body["evidence_verifier_digest"],
                NodeCredentialTarget(
                    self.service_origin, node.authority_scope, "prior_attempt_evidence", binding
                ),
            )
            texts = body["text_blocks"]
            if type(texts) is not list or not texts or any(type(text) is not str for text in texts):
                raise ManagedEndpointError("invalid_request")
            request = AgentRunRequest.from_payload(
                {
                    "schema_version": 1,
                    "metadata": {},
                    "goal": [{"type": "text", "text": text} for text in texts],
                }
            )
            accepted = accept_managed_turn_in_transaction(
                session=session,
                scope=scope,
                runtime=self.namespace,
                app_home=self.home,
                registered=registered,
                authority=node.authority_scope,
                node_id=node.node_id,
                node_revision=_revision(body["node_revision"]),
                credential_id=proof.credential_id,
                credential_digest=proof.presented_digest,
                origin_generation_id=generation,
                operation_id=operation_id,
                attempt_id=attempt_id,
                evidence_registration=evidence,
                service_origin=self.service_origin,
                conversation_id=_uuid(body["conversation_id"]),
                preset_id=body["preset_id"],
                preset_revision=body["preset_revision"],
                text_blocks=tuple(texts),
                idempotency_key=body["idempotency_key"],
                now=self.clock(),
                attachments=attachments,
                attachment_egress_confirmed=body.get("attachment_egress_confirmed", False),
                attachment_recipient_digest=body.get("attachment_recipient_digest"),
            )
            assignment = None
            if not accepted.duplicate:
                if contextual:
                    request = AgentRunContextualRequest.from_payload(
                        {
                            **to_json_compatible(request.payload),
                            "attachments": list(
                                read_private_attachment_blocks(
                                    home=self.home,
                                    storage=session,
                                    principal_scope=node.authority_scope.principal_scope,
                                    record=accepted.turn,
                                )
                            ),
                        }
                    )
                assignment = {
                    "facts": encode_facts(accepted.facts),
                    "job_id": accepted.lifecycle.job_id,
                    "run_id": accepted.lifecycle.run_id,
                    "move_id": accepted.lifecycle.move_id,
                    "accepted_event_id": accepted.turn.accepted_event_id,
                    "accepted_event_sequence": accepted.turn.accepted_event_sequence,
                    "request": to_json_compatible(request.payload),
                    "retained_authority_id": accepted.retained_authority_id,
                    "retained_authority_revision": accepted.retained_authority_revision,
                }
            return {
                **_turn_summary(accepted.turn),
                "duplicate": accepted.duplicate,
                "assignment": assignment,
            }

        return self._execute(operation, **authority)

    def begin_model(self, *, payload, evidence_authorization, **authority):
        contextual = authority["contract"] == MANAGED_CONTEXTUAL_EXECUTION_CONTRACT
        evidence_proof = _proof(evidence_authorization)

        def operation(session, scope, proof):
            body = _object(
                payload,
                "job_id node_revision retained_authority_id retained_authority_revision request",
            )
            registered = require_managed_runtime_contracts_current(
                session, scope, self.contracts, contextual=contextual
            )
            value = begin_model_in_transaction(
                session=session,
                scope=scope,
                namespace=self.namespace,
                job_id=_uuid(body["job_id"]),
                request=decode_request(body["request"], contextual=contextual),
                registered_current=registered,
                node_revision=_revision(body["node_revision"]),
                node_proof=proof,
                evidence_proof=evidence_proof,
                retained_authority_id=_uuid(body["retained_authority_id"]),
                retained_authority_revision=_revision(body["retained_authority_revision"]),
                app_home=self.home,
            )
            return encode_dispatch(value)

        return self._execute(operation, **authority)

    def model_evidence(self, *, payload, **authority):
        contextual = authority["contract"] == MANAGED_CONTEXTUAL_EXECUTION_CONTRACT

        def operation(session, scope, proof):
            body = _object(payload, "job_id dispatch result")
            return encode_attempt(
                finish_model_in_transaction(
                    session=session,
                    scope=scope,
                    namespace=self.namespace,
                    job_id=_uuid(body["job_id"]),
                    dispatch=decode_dispatch(body["dispatch"]),
                    result=decode_model_result(body["result"], contextual=contextual),
                    evidence_proof=proof,
                )
            )

        return self._execute(operation, **authority)

    def complete(self, *, payload, **authority):
        def operation(session, scope, proof):
            body = _object(
                payload, "job_id retained_authority_id retained_authority_revision result"
            )
            turn = complete_managed_engine_in_transaction(
                session=session,
                scope=scope,
                namespace=self.namespace,
                app_home=self.home,
                job_id=_uuid(body["job_id"]),
                retained_authority_id=_uuid(body["retained_authority_id"]),
                retained_authority_revision=_revision(body["retained_authority_revision"]),
                evidence_proof=proof,
                result=decode_engine_result(body["result"]),
                now=self.clock(),
            )
            return _turn_summary(turn)

        return self._execute(operation, **authority)

    def _execute(self, operation, *, authorization, contract, store_id, history_id):
        if contract not in (MANAGED_EXECUTION_CONTRACT, MANAGED_CONTEXTUAL_EXECUTION_CONTRACT):
            raise ManagedEndpointError("upgrade_required")
        proof = _proof(authorization)
        try:
            with (
                self.storage.session() as session,
                self.namespace.admission(session),
                session.transactions.transaction() as scope,
            ):
                session.require_participants(scope)
                self.namespace.validate_transaction(session, scope)
                stamp = self.namespace.stamp
                if (store_id, history_id) != (stamp.store_id, stamp.history_id):
                    raise ManagedEndpointError("workspace_changed")
                result = operation(session, scope, proof)
            # The result is released only after the actual commit acknowledges.
            return result
        except ManagedEndpointError:
            raise
        except EnrolledNodeDenied:
            raise ManagedEndpointError("authentication_required") from None
        except TransactionOutcomeUnknownError:
            raise ManagedEndpointError("outcome_unknown") from None
        except Exception:
            # Provider, storage and validation errors never disclose secrets or
            # private data through endpoint error strings.
            raise ManagedEndpointError("unavailable") from None


def _proof(value):
    try:
        return parse_node_bearer((value,))
    except NodeCredentialError:
        raise ManagedEndpointError("authentication_required") from None
