"""Private managed intent; promotion remains with the existing turn owner."""

import json
import time
from datetime import UTC, datetime

from branespace.app.services.agents.runs.managed.contracts import validate_attachment_recipient
from branespace.app.services.agents.runs.managed.runtime_contracts import (
    require_managed_runtime_contracts_current,
)
from branespace.app.services.agents.sessions.context.preset_selection import _selection_from_record
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    get_private_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_private_attachments
from branespace.app.services.governance.identity.enrolled_nodes import registry_for_session
from branespace.app.services.governance.managed_access.admission import execute_managed_human
from branespace.app.services.governance.managed_access.config import ManagedAuthenticationError
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialError,
    parse_node_bearer,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    require_current_preset,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
    require_uuid,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    MANAGED_INPUT_CONTENT_SCHEMA_ID,
    MAX_PENDING_INPUTS,
    MAX_STEERING_BYTES,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    ManagedIdentityDenied,
    NodeAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.governance.managed_access import (
    MANAGED_CONTEXTUAL_INPUT_CONTRACT,
    MANAGED_INPUT_CONTRACT,
    ManagedEndpointError,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy

_ACTIONS = ("enqueue", "edit", "reorder", "remove", "control", "promote", "hold")
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor("conversation.input." + action, ("managed.http",)) for action in _ACTIONS
    )
)


def _closed(value, names):
    if type(value) is not dict or set(value) != set(names.split()):
        raise ManagedEndpointError("invalid_request")
    return value


def _revision(value, *, zero=False):
    if type(value) is not int or not (0 if zero else 1) <= value < 2**63:
        raise ManagedEndpointError("invalid_request")
    return value


def _texts(value):
    if (
        type(value) is not list
        or not 1 <= len(value) <= 64
        or any(type(text) is not str or not text.strip() for text in value)
        or sum(len(text.encode("utf-8")) for text in value) > MAX_STEERING_BYTES
    ):
        raise ManagedEndpointError("invalid_request")
    return value


def managed_input_attachments(command):
    values = command.get("attachments", [])
    if type(values) is not list:
        raise ManagedEndpointError("invalid_request")
    try:
        attachments = validate_agent_session_turn_attachments(
            tuple(AgentSessionTurnAttachment(**item) for item in values),
            attachment_egress_confirmed=command.get("attachment_egress_confirmed", False),
        )
        if len({item.artifact_version_id for item in attachments}) != len(attachments):
            raise ValueError
        validate_attachment_recipient(attachments, command.get("attachment_recipient_digest"))
        return attachments
    except TypeError, ValueError:
        raise ManagedEndpointError("invalid_request") from None


def _command(value):
    contextual = type(value) is dict and "attachments" in value
    _closed(
        value,
        "preset_id preset_revision text_blocks"
        + (
            " attachments attachment_egress_confirmed attachment_recipient_digest"
            if contextual
            else ""
        ),
    )
    validate_preset_id(value["preset_id"])
    validate_preset_revision(value["preset_revision"])
    _texts(value["text_blocks"])
    attachments = managed_input_attachments(value)
    if contextual and not attachments:
        raise ManagedEndpointError("invalid_request")
    return value


def read_managed_input_command(content, fact):
    """Materialize exact service content only while its private permit is held."""
    try:
        raw = content.read(
            brane_id=fact.record.input_id,
            schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
            object_id=ObjectId(fact.record.command_object_id),
            max_bytes=131_072,
        )
        if raw is None:
            raise ValueError
        value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        _command(value)
        if canonical_json_bytes(value) != raw:
            raise ValueError
        return value
    except Exception:
        raise ManagedEndpointError("unavailable") from None


def _metadata(fact, capture):
    record = fact.record
    return {
        "input_id": record.input_id,
        "conversation_id": record.session_id,
        "revision": record.revision,
        "state": record.state,
        "position": record.position,
        "turn_id": record.turn_id,
        "reason": record.reason,
        "node_id": capture.node_id,
        "enrollment_event_id": capture.enrollment_event_id,
    }


def _control(value):
    return {
        "conversation_id": value.session_id,
        "revision": value.revision,
        "paused": value.paused,
        "reviewed_turn_id": value.reviewed_turn_id,
    }


class ManagedInputApplication:
    contextual_available = True

    def __init__(
        self,
        *,
        home,
        storage,
        namespace,
        authentication,
        contracts,
        service_origin,
        promote,
        clock=time.time,
    ):
        self.home, self.storage, self.namespace = home, storage, namespace
        self.authentication, self.contracts = authentication, contracts
        self.service_origin, self._promote, self.clock = service_origin, promote, clock

    def _execute(self, *, conversation_id, operation, action=None, **authority):
        contract = authority.get("contract")
        if contract not in (MANAGED_INPUT_CONTRACT, MANAGED_CONTEXTUAL_INPUT_CONTRACT):
            raise ManagedEndpointError("upgrade_required")

        def run(session, scope, membership, proof):
            require_uuid(conversation_id)
            conversation = get_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=membership.principal_scope,
                conversation_id=conversation_id,
            )
            if conversation is None:
                raise ManagedEndpointError("not_found")
            if action is not None:
                if conversation.archived:
                    raise ManagedEndpointError("conflict")
                _POLICY.require_allowed(
                    CommandRequest(
                        "conversation.input." + action,
                        "managed.http",
                        actor_id=membership.principal_scope.principal_id,
                    )
                )
            return operation(session, scope, membership, proof)

        try:
            return execute_managed_human(
                storage=self.storage,
                namespace=self.namespace,
                authentication=self.authentication,
                clock=self.clock,
                expected_contract=contract,
                operation=run,
                **authority,
            )
        except ManagedEndpointError:
            raise
        except ManagedAuthenticationError, NodeCredentialError, EnrolledNodeDenied:
            raise ManagedEndpointError("authentication_required") from None
        except ManagedIdentityDenied:
            raise ManagedEndpointError("membership_required") from None
        except TransactionOutcomeUnknownError:
            raise ManagedEndpointError("outcome_unknown") from None
        except PendingInputConflict, AgentSessionConflict:
            raise ManagedEndpointError("conflict") from None
        except Exception:
            raise ManagedEndpointError("unavailable") from None

    def _node(self, session, scope, membership, proof, payload, node_authorization):
        node_proof = parse_node_bearer((node_authorization,))
        require_uuid(payload["node_id"])
        node = registry_for_session(session).authenticate_new_work(
            payload["node_id"],
            authority_scope=NodeAuthorityScope(
                self.namespace.stamp.store_id,
                self.namespace.stamp.history_id,
                proof.context_id,
                membership.principal_scope,
            ),
            credential_id=node_proof.credential_id,
            presented_digest=node_proof.presented_digest,
            expected_revision=_revision(payload["node_revision"]),
            scope=scope,
        )
        return node, node_proof

    def _authority(self, membership, proof):
        return NodeAuthorityScope(
            self.namespace.stamp.store_id,
            self.namespace.stamp.history_id,
            proof.context_id,
            membership.principal_scope,
        )

    def _fact(self, session, scope, conversation_id, input_id):
        require_uuid(input_id)
        fact = session.pending_inputs.get(conversation_id, input_id, scope=scope)
        capture = session.pending_inputs.get_capture(conversation_id, input_id, scope=scope)
        if fact is None:
            raise ManagedEndpointError("not_found")
        if capture is None:
            raise ManagedEndpointError("unavailable")
        return fact, capture

    def list(self, *, conversation_id, **authority):
        def read(session, scope, _membership, _proof):
            self._reconcile(session, scope, conversation_id, self._authority(_membership, _proof))
            from branespace.app.services.agents.runs.managed.turns import require_managed_turn_facts
            from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin

            active = session.turns.active_for_conversation(conversation_id)
            if active is not None:
                event = session.events.get_event(active.accepted_event_id)
                origin = ManagedAgentRunOrigin.from_payload(event.payload["managed"])
                require_managed_turn_facts(
                    session,
                    active,
                    authority=NodeAuthorityScope(
                        self.namespace.stamp.store_id,
                        self.namespace.stamp.history_id,
                        _proof.context_id,
                        _membership.principal_scope,
                    ),
                    node_id=origin.node_id,
                )
            values = session.pending_inputs.list_active(conversation_id, scope=scope)
            if len(values) > MAX_PENDING_INPUTS:
                raise ManagedEndpointError("unavailable")
            items = []
            for fact in values:
                _, capture = self._fact(session, scope, conversation_id, fact.record.input_id)
                items.append(_metadata(fact, capture))
            return {
                "control": _control(session.pending_inputs.control(conversation_id, scope=scope)),
                "inputs": items,
                "active_turn_id": None if active is None else active.turn_id,
            }

        return self._execute(conversation_id=conversation_id, operation=read, **authority)

    def detail(self, *, conversation_id, input_id, **authority):
        def read(session, scope, _membership, _proof):
            self._reconcile(session, scope, conversation_id, self._authority(_membership, _proof))
            fact, capture = self._fact(session, scope, conversation_id, input_id)
            command = read_managed_input_command(session.structured_content, fact)
            if (
                command.get("attachments")
                and authority["contract"] != MANAGED_CONTEXTUAL_INPUT_CONTRACT
            ):
                raise ManagedEndpointError("upgrade_required")
            return {
                "input": _metadata(fact, capture),
                "command": command,
                "command_object_id": fact.record.command_object_id,
                "request_digest": fact.record.request_digest,
                "event_id": fact.event_id,
                "event_sequence": fact.event_sequence,
                "capture": {
                    **capture.payload(),
                    "source_event_id": capture.source_event_id,
                    "source_event_sequence": capture.source_event_sequence,
                },
            }

        return self._execute(conversation_id=conversation_id, operation=read, **authority)

    def _selection(self, session, scope, command, *, contextual=None):
        registered = require_managed_runtime_contracts_current(
            session,
            scope,
            self.contracts,
            contextual=bool(command.get("attachments")) if contextual is None else contextual,
        )
        record = require_current_preset(
            session.presets.get(command["preset_id"]),
            session.presets.latest_event(command["preset_id"]),
        )
        if (
            record.status is not AgentRunCompositionPresetStatus.ACTIVE
            or record.revision != command["preset_revision"]
        ):
            raise ManagedEndpointError("conflict")
        selection = _selection_from_record(record, model_id=None)
        for name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
        ):
            if getattr(selection, name) != getattr(registered, name):
                raise ManagedEndpointError("conflict")
        if selection.model_id != registered.selected_model_id:
            raise ManagedEndpointError("conflict")
        return registered

    def recipient(self, *, conversation_id, preset_id, preset_revision, **authority):
        """Inspect the current recipient under private human authority; grant nothing."""
        if authority.get("contract") != MANAGED_CONTEXTUAL_INPUT_CONTRACT:
            raise ManagedEndpointError("upgrade_required")

        def read(session, scope, _membership, _proof):
            validate_preset_id(preset_id)
            validate_preset_revision(preset_revision)
            selected = {"preset_id": preset_id, "preset_revision": preset_revision}
            facts = self._selection(session, scope, selected, contextual=True)
            return {
                "conversation_id": conversation_id,
                **selected,
                "model_authority_scope": to_json_compatible(facts.model_authority_scope.payload),
                "recipient_digest": facts.model_authority_scope.digest,
            }

        return self._execute(conversation_id=conversation_id, operation=read, **authority)

    def enqueue(self, *, conversation_id, payload, node_authorization, **authority):
        def create(session, scope, membership, proof):
            contextual = type(payload) is dict and "attachments" in payload
            _closed(
                payload,
                "input_id node_id node_revision preset_id preset_revision text_blocks"
                + (
                    " attachments attachment_egress_confirmed attachment_recipient_digest"
                    if contextual
                    else ""
                ),
            )
            if contextual and authority["contract"] != MANAGED_CONTEXTUAL_INPUT_CONTRACT:
                raise ManagedEndpointError("upgrade_required")
            require_uuid(payload["input_id"])
            command = _command(
                {
                    key: payload[key]
                    for key in ("preset_id", "preset_revision", "text_blocks")
                    + (
                        (
                            "attachments",
                            "attachment_egress_confirmed",
                            "attachment_recipient_digest",
                        )
                        if contextual
                        else ()
                    )
                }
            )
            node, _ = self._node(session, scope, membership, proof, payload, node_authorization)
            capture = ManagedPendingInputCapture(
                payload["input_id"],
                conversation_id,
                node.authority_scope,
                node.node_id,
                node.enrollment_event_id,
            )
            digest = ObjectId.from_bytes(
                canonical_json_bytes(
                    {
                        "command": command,
                        "capture": capture.payload(),
                    }
                )
            ).value
            previous = session.pending_inputs.get(conversation_id, payload["input_id"], scope=scope)
            if previous is not None:
                _, captured = self._fact(session, scope, conversation_id, payload["input_id"])
                if (
                    previous.record.request_digest != digest
                    or captured.payload() != capture.payload()
                ):
                    raise ManagedEndpointError("conflict")
                return {"input": _metadata(previous, captured), "duplicate": True}
            selected = self._selection(session, scope, command)
            if (
                contextual
                and command["attachment_recipient_digest"] != selected.model_authority_scope.digest
            ):
                raise ManagedEndpointError("conflict")
            require_private_attachments(
                self.home, session, membership.principal_scope, managed_input_attachments(command)
            )
            active = session.pending_inputs.list_active(conversation_id, scope=scope)
            if len(active) >= MAX_PENDING_INPUTS:
                raise ManagedEndpointError("conflict")
            raw = canonical_json_bytes(command)
            fact = session.pending_inputs.create(
                PendingInput(
                    payload["input_id"],
                    conversation_id,
                    "queue",
                    1,
                    "pending",
                    max((value.record.position for value in active), default=0) + 1,
                    ObjectId.from_bytes(raw).value,
                    digest,
                ),
                capture,
                scope=scope,
            )
            self._publish(session, scope, fact.record, raw)
            return {"input": _metadata(fact, capture), "duplicate": False}

        return self._execute(
            conversation_id=conversation_id, action="enqueue", operation=create, **authority
        )

    def _change(self, action, *, conversation_id, input_id, payload, **authority):
        def change(session, scope, _membership, _proof):
            fields = {
                "edit": "expected_revision text_blocks",
                "reorder": "expected_revision direction",
                "remove": "expected_revision",
            }[action]
            _closed(payload, fields)
            fact, capture = self._fact(session, scope, conversation_id, input_id)
            record = fact.record
            if record.revision != _revision(payload["expected_revision"]):
                raise ManagedEndpointError("conflict")
            if action == "remove" and record.state in {"pending", "held"}:
                updated = record.advance(state="removed")
            elif record.state != "pending":
                raise ManagedEndpointError("conflict")
            elif action == "edit":
                command = read_managed_input_command(session.structured_content, fact)
                command["text_blocks"] = _texts(payload["text_blocks"])
                raw = canonical_json_bytes(command)
                updated = record.advance(command_object_id=ObjectId.from_bytes(raw).value)
            elif action == "reorder":
                if payload["direction"] not in {"earlier", "later"}:
                    raise ManagedEndpointError("invalid_request")
                values = [
                    value
                    for value in session.pending_inputs.list_active(conversation_id, scope=scope)
                    if value.record.state == "pending"
                ]
                index = next(
                    index for index, value in enumerate(values) if value.record.input_id == input_id
                )
                adjacent = index + (-1 if payload["direction"] == "earlier" else 1)
                if not 0 <= adjacent < len(values):
                    raise ManagedEndpointError("conflict")
                other = values[adjacent]
                session.pending_inputs.update(
                    other.record.advance(position=record.position), previous=other, scope=scope
                )
                updated = record.advance(position=other.record.position)
            else:
                raise ManagedEndpointError("conflict")
            result = session.pending_inputs.update(updated, previous=fact, scope=scope)
            if action == "edit":
                self._publish(session, scope, result.record, raw)
            return {"input": _metadata(result, capture)}

        return self._execute(
            conversation_id=conversation_id, action=action, operation=change, **authority
        )

    def edit(self, **arguments):
        return self._change("edit", **arguments)

    @staticmethod
    def _publish(session, scope, record, raw):
        if len(raw) > 131_072:
            raise ManagedEndpointError("invalid_request")
        stored = session.structured_content.publish(
            brane_id=record.input_id,
            schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
            content=raw,
            scope=scope,
        )
        if stored.object_id.value != record.command_object_id:
            raise ManagedEndpointError("unavailable")

    def reorder(self, **arguments):
        return self._change("reorder", **arguments)

    def remove(self, **arguments):
        return self._change("remove", **arguments)

    def control(self, *, conversation_id, payload, node_authorization=None, **authority):
        def control(session, scope, membership, proof):
            latest = self._reconcile(
                session, scope, conversation_id, self._authority(membership, proof)
            )
            if type(payload) is not dict or type(payload.get("paused")) is not bool:
                raise ManagedEndpointError("invalid_request")
            paused = payload["paused"]
            _closed(
                payload, "expected_revision paused" + ("" if paused else " node_id node_revision")
            )
            node = None
            reviewed_turn_id = None
            if not paused:
                node, _ = self._node(session, scope, membership, proof, payload, node_authorization)
                active = session.pending_inputs.list_active(conversation_id, scope=scope)
                if any(fact.record.state in {"held", "dispatching"} for fact in active):
                    raise ManagedEndpointError("conflict")
                head = next((fact for fact in active if fact.record.state == "pending"), None)
                if head is not None:
                    fact = head
                    _, capture = self._fact(session, scope, conversation_id, fact.record.input_id)
                    if (
                        capture.node_id != node.node_id
                        or capture.enrollment_event_id != node.enrollment_event_id
                    ):
                        raise ManagedEndpointError("conflict")
                if latest is not None and latest.state in {
                    "failed",
                    "cancelled",
                    "outcome_unknown",
                }:
                    reviewed_turn_id = latest.turn_id
            elif node_authorization is not None:
                raise ManagedEndpointError("invalid_request")
            value = session.pending_inputs.set_control(
                conversation_id,
                expected_revision=_revision(payload["expected_revision"], zero=True),
                paused=paused,
                reviewed_turn_id=reviewed_turn_id,
                principal_scope=membership.principal_scope,
                scope=scope,
            )
            return {
                "control": _control(value),
                "node": None
                if node is None
                else {
                    "node_id": node.node_id,
                    "node_revision": node.revision,
                    "enrollment_event_id": node.enrollment_event_id,
                },
            }

        return self._execute(
            conversation_id=conversation_id, action="control", operation=control, **authority
        )

    def _reconcile(self, session, scope, conversation_id, authority):
        from branespace.app.services.agents.runs.managed.queue import require_managed_input_turn
        from branespace.app.services.agents.runs.managed.turns import require_managed_turn_facts
        from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin

        latest = session.turns.latest_for_conversation(conversation_id)
        if latest is not None:
            event = session.events.get_event(latest.accepted_event_id)
            origin = ManagedAgentRunOrigin.from_payload(event.payload["managed"])
            require_managed_turn_facts(session, latest, authority=authority, node_id=origin.node_id)
            control = session.pending_inputs.control(conversation_id, scope=scope)
            if latest.state in {"failed", "cancelled", "outcome_unknown"} and (
                control.reviewed_turn_id != latest.turn_id
                or control.source_event_sequence is None
                or control.source_event_sequence <= latest.latest_event_sequence
            ):
                self._pause(session, scope, conversation_id, authority.principal_scope)

        for fact in session.pending_inputs.list_active(conversation_id, scope=scope):
            if fact.record.state != "running":
                continue
            _, capture = self._fact(session, scope, conversation_id, fact.record.input_id)
            turn = require_managed_input_turn(session, fact, capture)
            if turn.state not in {"completed", "failed", "cancelled", "outcome_unknown"}:
                continue
            succeeded = turn.state == "completed"
            session.pending_inputs.update(
                fact.record.advance(
                    state="completed" if succeeded else "held",
                    reason=None if succeeded else "turn_" + turn.state,
                ),
                previous=fact,
                scope=scope,
            )
            if not succeeded:
                self._pause(session, scope, conversation_id, authority.principal_scope)
        return latest

    @staticmethod
    def _pause(session, scope, conversation_id, principal_scope):
        control = session.pending_inputs.control(conversation_id, scope=scope)
        if not control.paused:
            session.pending_inputs.set_control(
                conversation_id,
                expected_revision=control.revision,
                paused=True,
                principal_scope=principal_scope,
                scope=scope,
            )

    def hold(self, *, conversation_id, input_id, payload, node_authorization, **authority):
        def hold(session, scope, membership, proof):
            _closed(payload, "expected_revision reason node_id node_revision")
            if payload["reason"] not in {"prepared_refused", "acceptance_unknown"}:
                raise ManagedEndpointError("invalid_request")
            node, _ = self._node(session, scope, membership, proof, payload, node_authorization)
            fact, capture = self._fact(session, scope, conversation_id, input_id)
            if (
                fact.record.revision != _revision(payload["expected_revision"])
                or fact.record.state != "pending"
                or capture.node_id != node.node_id
                or capture.enrollment_event_id != node.enrollment_event_id
            ):
                raise ManagedEndpointError("conflict")
            value = session.pending_inputs.update(
                fact.record.advance(state="held", reason=payload["reason"]),
                previous=fact,
                scope=scope,
            )
            self._pause(session, scope, conversation_id, membership.principal_scope)
            return {"input": _metadata(value, capture)}

        return self._execute(
            conversation_id=conversation_id, action="hold", operation=hold, **authority
        )

    def promote(self, *, conversation_id, input_id, payload, node_authorization, **authority):
        def promote(session, scope, membership, proof):
            _closed(
                payload,
                "expected_revision expected_control_revision node_id node_revision "
                "origin_generation_id operation_id attempt_id evidence_credential_id evidence_verifier_digest",
            )
            _node, node_proof = self._node(
                session, scope, membership, proof, payload, node_authorization
            )
            result = self._promote(
                session=session,
                scope=scope,
                runtime=self.namespace,
                app_home=self.home,
                contracts=self.contracts,
                contextual=authority["contract"] == MANAGED_CONTEXTUAL_INPUT_CONTRACT,
                service_origin=self.service_origin,
                principal_scope=membership.principal_scope,
                node_proof=node_proof,
                conversation_id=conversation_id,
                input_id=input_id,
                payload=payload,
                now=datetime.fromtimestamp(self.clock(), UTC),
            )
            capture = session.pending_inputs.get_capture(conversation_id, input_id, scope=scope)
            if capture is None:
                raise ManagedEndpointError("unavailable")
            return {"input": _metadata(result["input"], capture), "accepted": result["accepted"]}

        return self._execute(
            conversation_id=conversation_id, action="promote", operation=promote, **authority
        )
