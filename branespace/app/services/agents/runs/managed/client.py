"""Exact-target node transport; every uncertain exchange remains non-retryable."""

import json
import ssl
import time
from dataclasses import asdict
from uuid import UUID

import httpx2

from branespace.app.runtime.desktop.tls import client_ca_file
from branespace.app.runtime.managed.client import (
    _ERROR_STATUSES,
    DeploymentDescriptor,
    _nonfinite,
    _object,
)
from branespace.app.runtime.managed.issuer_transport import BoundedHttpsTransport
from branespace.app.services.governance.managed_access.node_credentials import (
    node_bearer_for_target,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    ManagedAgentRunOrigin,
    OriginAttemptAssignment,
    OriginCredentialReference,
    OriginCustodyError,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    validate_agent_session_turn_attachments,
)
from branespace.kernel.ports.governance.managed_access import (
    MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
    MANAGED_EXECUTION_CONTRACT,
    MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError

from .contracts import validate_attachment_recipient
from .wire import (
    decode_attempt,
    decode_dispatch,
    decode_facts,
    encode_dispatch,
    encode_engine_result,
    encode_model_result,
    encode_request,
)

_EXCHANGE_TIMEOUT_SECONDS = 10.0
_MAX_EXCHANGE_BYTES = 262_144


class ManagedExecutionClientError(RuntimeError):
    def __init__(self, code):
        if code not in _ERROR_STATUSES:
            raise ValueError("Unsupported execution transport failure.")
        self.code = code
        super().__init__(code)


class ManagedExecutionClient:
    """Synchronous Engine callbacks backed by owned, bounded HTTPS exchanges.

    The trusted local composition supplies the canonical context guard and
    durable attempt custody. This object alone creates neither enrollment nor
    restart-safe authority. Human OIDC credentials never enter this client.
    """

    def __init__(
        self,
        *,
        vault,
        node_credential,
        evidence_credential,
        node_id,
        node_revision,
        new_work_guard,
        ca_file=None,
        contextual=False,
    ):
        node_target = node_credential.registration.target
        evidence_target = evidence_credential.registration.target
        if (
            node_target.purpose != "new_work"
            or evidence_target.purpose != "prior_attempt_evidence"
            or node_target.service_origin != evidence_target.service_origin
            or node_target.authority_scope != evidence_target.authority_scope
            or evidence_target.attempt.node_id != node_id
            or type(node_revision) is not int
            or node_revision < 1
            or not callable(new_work_guard)
            or type(contextual) is not bool
        ):
            raise ManagedExecutionClientError("invalid_request")
        self.vault = vault
        self.node_credential, self.evidence_credential = node_credential, evidence_credential
        self.node_id, self.node_revision = node_id, node_revision
        self.target, self.new_work_guard = node_target, new_work_guard
        self.assignment = None
        self._completion = None
        self._accepted_assignment = None
        self._ca_file = ca_file
        self._contextual = contextual
        try:
            trust = ssl.create_default_context(cafile=client_ca_file(ca_file))
            trust.minimum_version = ssl.TLSVersion.TLSv1_2
        except Exception:
            raise ManagedExecutionClientError("unavailable") from None

    def submit(
        self,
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
        self.new_work_guard()
        attachments = validate_agent_session_turn_attachments(
            attachments, attachment_egress_confirmed=attachment_egress_confirmed
        )
        if bool(attachments) != self._contextual:
            raise ManagedExecutionClientError("invalid_request")
        validate_attachment_recipient(attachments, attachment_recipient_digest)
        registration = self.evidence_credential.registration
        attempt = registration.target.attempt
        payload = {
            "node_id": self.node_id,
            "node_revision": self.node_revision,
            "origin_generation_id": attempt.origin_generation,
            "operation_id": attempt.operation_id,
            "attempt_id": attempt.attempt_id,
            "conversation_id": conversation_id,
            "preset_id": preset_id,
            "preset_revision": preset_revision,
            "text_blocks": list(text_blocks),
            "idempotency_key": idempotency_key,
            "evidence_credential_id": registration.credential_id,
            "evidence_verifier_digest": registration.verifier_digest,
        }
        if self._contextual:
            payload.update(
                attachments=[asdict(item) for item in attachments],
                attachment_egress_confirmed=attachment_egress_confirmed,
                attachment_recipient_digest=attachment_recipient_digest,
            )
        value = self._exchange("/turns", payload, new_work=True)
        return self.admit_assignment(
            value,
            text_blocks=tuple(text_blocks),
            attachments=attachments,
            attachment_recipient_digest=attachment_recipient_digest,
        )

    def admit_assignment(
        self, value, *, text_blocks, attachments=(), attachment_recipient_digest=None
    ):
        """Validate an acknowledged exact assignment before any Engine invocation.

        Queue promotion uses the separate human proof owner for acceptance. Its
        response enters this same node/attempt validator without copying that
        human credential into the execution client.
        """
        if self.assignment is not None or self._accepted_assignment is not None:
            _unknown()
        self.assignment = _decode_ack(
            self._decode_assignment,
            value,
            tuple(text_blocks),
            tuple(attachments),
            attachment_recipient_digest,
        )
        if self.assignment is not None:
            self._accepted_assignment = _decode_ack(_assignment_metadata, self.assignment)
        return value

    def _decode_assignment(self, value, text_blocks, attachments=(), recipient_digest=None):
        attempt = self.evidence_credential.registration.target.attempt
        if set(value) != {"turn_id", "state", "revision", "duplicate", "assignment"}:
            raise ValueError
        _summary(value, expected_turn=None, assignment=True)
        if type(value.get("duplicate")) is not bool:
            raise ManagedExecutionClientError("outcome_unknown")
        if value["duplicate"]:
            if value.get("assignment") is not None:
                raise ManagedExecutionClientError("outcome_unknown")
            return None
        if value["state"] != "running":
            raise ValueError
        assignment = value["assignment"]
        if type(assignment) is not dict or set(assignment) != {
            "facts",
            "job_id",
            "run_id",
            "move_id",
            "accepted_event_id",
            "accepted_event_sequence",
            "request",
            "retained_authority_id",
            "retained_authority_revision",
        }:
            raise ValueError
        for name in ("job_id", "run_id", "move_id", "accepted_event_id", "retained_authority_id"):
            if type(assignment[name]) is not str or str(UUID(assignment[name])) != assignment[name]:
                raise ValueError
        for name in ("accepted_event_sequence", "retained_authority_revision"):
            if type(assignment[name]) is not int or assignment[name] < 1:
                raise ValueError
        facts = decode_facts(assignment["facts"])
        validate_attachment_recipient(attachments, recipient_digest)
        if attachments and recipient_digest != facts.model_authority_scope.digest:
            raise ManagedExecutionClientError("outcome_unknown")
        expected_profile = (
            AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
            if self._contextual
            else AGENT_RUN_EXECUTION_PROFILE
        )
        if facts.execution_profile != expected_profile:
            raise ManagedExecutionClientError("outcome_unknown")
        origin = ManagedAgentRunOrigin.from_payload(facts.initiator.payload["managed"])
        expected = attempt.authority_scope
        parsed = (AgentRunContextualRequest if self._contextual else AgentRunRequest).from_payload(
            assignment["request"]
        )
        if self._contextual:
            material = tuple(parsed.payload["attachments"])
            if len(material) != len(attachments) or any(
                item.position != index
                or any(
                    block.get(key) != value
                    for key, value in asdict(item).items()
                    if key != "position"
                )
                for index, (item, block) in enumerate(zip(attachments, material, strict=True), 1)
            ):
                raise ManagedExecutionClientError("outcome_unknown")
        if (
            (
                origin.store_id,
                origin.history_id,
                origin.context_id,
                origin.principal_id,
                origin.private_space_id,
                origin.node_id,
                origin.operation_id,
                origin.attempt_id,
                origin.origin_generation_id,
            )
            != (
                expected.store_id,
                expected.history_id,
                expected.context_id,
                expected.principal_scope.principal_id,
                expected.principal_scope.private_space_id,
                attempt.node_id,
                attempt.operation_id,
                attempt.attempt_id,
                attempt.origin_generation,
            )
            or origin.turn_id != value["turn_id"]
            or parsed.text_goals != tuple(text_blocks)
        ):
            raise ManagedExecutionClientError("outcome_unknown")
        return assignment

    def begin_model(self, request):
        self.new_work_guard()
        assignment = self._assigned()
        dispatch = _decode_ack(
            decode_dispatch,
            self._exchange(
                "/model/start",
                {
                    "job_id": assignment["job_id"],
                    "node_revision": self.node_revision,
                    "retained_authority_id": assignment["retained_authority_id"],
                    "retained_authority_revision": assignment["retained_authority_revision"],
                    "request": encode_request(request, contextual=self._contextual),
                },
                new_work=True,
                additional_evidence=True,
            ),
        )

        if (dispatch.retained_authority_id, dispatch.retained_authority_revision) != (
            assignment["retained_authority_id"],
            assignment["retained_authority_revision"],
        ):
            _unknown()
        return dispatch

    def finish_model(self, dispatch, result):
        return _decode_ack(
            decode_attempt,
            self._exchange(
                "/model/evidence",
                {
                    "job_id": self._assigned()["job_id"],
                    "dispatch": encode_dispatch(dispatch),
                    "result": encode_model_result(result, contextual=self._contextual),
                },
                new_work=False,
            ),
        )

    def complete(self, result):
        assignment = self._assigned()
        value = self._exchange(
            "/complete",
            {
                "job_id": assignment["job_id"],
                "retained_authority_id": assignment["retained_authority_id"],
                "retained_authority_revision": assignment["retained_authority_revision"],
                "result": encode_engine_result(result),
            },
            new_work=False,
        )

        expected = assignment["facts"]["initiator"]["managed"]["turn_id"]
        summary = _decode_ack(_summary, value, expected, False)
        # Private immutable evidence captured only after the authenticated,
        # exact-target exchange and response validation. Returning a mutable
        # summary to the caller cannot change this settlement proof.
        self._completion = (summary["turn_id"], summary["state"], summary["revision"])
        return summary

    def require_disposition(self, custody, *, disposition, scope):
        """Owner proof for local custody; a supplied status string is insufficient."""
        del scope  # The registry owns and validates the active local transaction.
        assignment = custody.assignment
        prepared = custody.preparation
        if (
            disposition != "settled"
            or assignment is None
            or self._completion is None
            or self._completion[0] != assignment.origin.turn_id
            or self._completion[1] not in {"completed", "failed"}
            or assignment != self._accepted_assignment
            or prepared.binding != self.evidence_credential.registration.target.attempt
            or prepared.service_origin != self.target.service_origin
            or prepared.evidence_credential
            != OriginCredentialReference(
                self.evidence_credential.registration.credential_id,
                self.evidence_credential.registration.verifier_digest,
                self.evidence_credential.secret_ref,
            )
        ):
            raise OriginCustodyError("No exact authenticated service settlement is available.")

    def _assigned(self):
        if self.assignment is None:
            raise ManagedExecutionClientError("unavailable")
        return self.assignment

    def _bearer(self, prepared):
        return node_bearer_for_target(
            vault=self.vault, prepared=prepared, target=prepared.registration.target
        ).reveal()

    def _exchange(self, path, payload, *, new_work, additional_evidence=False):
        try:
            return self._request(
                path, payload, new_work=new_work, additional_evidence=additional_evidence
            )
        except ManagedExecutionClientError as error:
            if error.code == "outcome_unknown":
                _unknown()
            raise
        except TransactionCommitOutcomeUnknownError:
            raise
        except Exception:
            _unknown()

    def _request(self, path, payload, *, new_work, additional_evidence):
        mutation_transport = None
        deadline = time.monotonic() + _EXCHANGE_TIMEOUT_SECONDS
        try:
            encoded = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
            maximum = (
                MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES if self._contextual else _MAX_EXCHANGE_BYTES
            )
            if len(encoded) > (
                maximum if path in ("/model/start", "/model/evidence") else _MAX_EXCHANGE_BYTES
            ):
                raise ManagedExecutionClientError("invalid_request")
            # Verify public store identity before disclosing a purpose-bound
            # credential to a restored or replaced service at the same URL.
            public_url = self.target.service_origin + "/api/managed/v1/deployment"
            candidate = DeploymentDescriptor.model_validate(
                self._response(
                    self._send(self._transport(public_url, deadline), "GET", public_url),
                    mutating=False,
                )
            )
            scope = self.target.authority_scope
            if (candidate.store_id, candidate.history_id) != (scope.store_id, scope.history_id):
                raise ManagedExecutionClientError("workspace_changed")
            contract = (
                MANAGED_CONTEXTUAL_EXECUTION_CONTRACT
                if self._contextual
                else MANAGED_EXECUTION_CONTRACT
            )
            if contract not in candidate.supported_contracts:
                raise ManagedExecutionClientError("upgrade_required")
            if new_work:
                self.new_work_guard()
            prepared = self.node_credential if new_work else self.evidence_credential
            headers = {
                "Authorization": self._bearer(prepared),
                "Branespace-Store": scope.store_id,
                "Branespace-History": scope.history_id,
                "Branespace-Contract": contract,
                "Content-Type": "application/json",
            }
            if additional_evidence:
                headers["Branespace-Evidence-Authorization"] = self._bearer(
                    self.evidence_credential
                )
            if self._contextual and path in ("/model/start", "/model/evidence"):
                headers["Branespace-Job"] = payload["job_id"]
            # Guard/vault time belongs to the same exchange budget. A public
            # GET's dispatch never counts as dispatch of the mutating request.
            url = self.target.service_origin + "/api/managed/v1/execution" + path
            mutation_transport = self._transport(
                url, deadline, profile="contextual_execution" if self._contextual else "execution"
            )
            return self._response(
                self._send(mutation_transport, "POST", url, headers=headers, content=encoded),
                mutating=True,
                maximum_bytes=maximum,
            )
        except ManagedExecutionClientError:
            raise
        except Exception:
            if mutation_transport is not None and mutation_transport.dispatched:
                raise TransactionCommitOutcomeUnknownError(
                    "Managed execution exchange outcome is unknown; inspect custody."
                ) from None
            raise ManagedExecutionClientError("unavailable") from None

    def _transport(self, expected_url, deadline, *, profile="default"):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ManagedExecutionClientError("unavailable")

        def validate(url):
            if url != expected_url:
                raise ManagedExecutionClientError("invalid_request")

        return BoundedHttpsTransport(
            validate_endpoint=validate,
            ca_file=self._ca_file,
            timeout_seconds=remaining,
            profile=profile,
        )

    @staticmethod
    def _send(transport, method, url, **arguments):
        with httpx2.Client(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        ) as client:
            return client.request(method, url, **arguments)

    @staticmethod
    def _response(response, *, mutating, maximum_bytes=_MAX_EXCHANGE_BYTES):
        fallback = "outcome_unknown" if mutating else "unavailable"
        if (
            response.headers.get("content-encoding", "identity") != "identity"
            or response.headers.get("content-type", "").split(";", 1)[0] != "application/json"
        ):
            raise ManagedExecutionClientError(fallback)
        content = response.content
        if len(content) > maximum_bytes:
            raise ManagedExecutionClientError(fallback)
        value = json.loads(content, object_pairs_hook=_object, parse_constant=_nonfinite)
        if type(value) is not dict:
            raise ManagedExecutionClientError(fallback)
        if response.status_code != 200:
            code = value.get("detail")
            if (
                set(value) == {"detail"}
                and code in _ERROR_STATUSES
                and _ERROR_STATUSES[code] == response.status_code
                and response.status_code < 500
            ):
                raise ManagedExecutionClientError(code)
            raise ManagedExecutionClientError(fallback)
        return value


def _unknown():
    raise TransactionCommitOutcomeUnknownError(
        "Managed execution acknowledgement is uncertain; inspect retained custody."
    ) from None


def _assignment_metadata(value):
    facts = decode_facts(value["facts"])
    return OriginAttemptAssignment(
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


def _decode_ack(decoder, *values):
    try:
        return decoder(*values)
    except Exception:
        _unknown()


def _summary(value, expected_turn, assignment=False):
    if not assignment and set(value) != {"turn_id", "state", "revision"}:
        raise ValueError
    if (
        type(value["turn_id"]) is not str
        or str(UUID(value["turn_id"])) != value["turn_id"]
        or (expected_turn is not None and value["turn_id"] != expected_turn)
        or type(value["revision"]) is not int
        or value["revision"] < 1
        or value["state"]
        not in (
            {"running", "completed", "failed", "outcome_unknown", "cancelled"}
            if assignment
            else {"completed", "failed", "outcome_unknown"}
        )
    ):
        raise ValueError
    return value
