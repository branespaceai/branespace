"""Closed evidence codecs; parsing confers no execution or canonical authority."""

import contextlib
import copy
import json
import socket
import ssl
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.managed import issuer_transport
from branespace.app.services.agents.runs.core.context import BoundModelControllerSnapshot
from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.core.model_child import (
    _model_started_payload,
    incomplete_attempt,
)
from branespace.app.services.agents.runs.managed import client as execution_transport
from branespace.app.services.agents.runs.managed.client import (
    ManagedExecutionClient,
    ManagedExecutionClientError,
)
from branespace.app.services.agents.runs.managed.contracts import (
    ManagedModelDispatch,
    OriginEngineResult,
)
from branespace.app.services.agents.runs.managed.operation import MANAGED_MODEL_EVIDENCE_CONTRACT
from branespace.app.services.agents.runs.managed.wire import (
    MAX_MANAGED_WIRE_BYTES,
    ManagedWireError,
    decode_attempt,
    decode_dispatch,
    decode_engine_result,
    decode_facts,
    decode_model_result,
    decode_request,
    encode_attempt,
    encode_dispatch,
    encode_engine_result,
    encode_facts,
    encode_model_result,
    encode_request,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialTarget,
    admit_local_node_operator,
    prepare_node_credential,
)
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    OriginAttemptCustody,
    OriginAttemptPreparation,
    OriginCredentialReference,
    OriginCustodyError,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.runs.lifecycle.test_storage_phases import (
    child_context,
    child_intent,
    child_result,
    identifier,
    origin,
)
from tests.integration.governance.managed_access.test_native_tls import _certificate
from tests.support.agents.runs.bindings import prepared_binding
from tests.support.secrets.recording_vault import RecordingReadWriteVault


def wire_client(attribution, *, service_origin="https://managed.invalid", ca_file=None):
    """Actual credential/vault values; tests replace only acknowledged transport."""
    vault = NamespaceSecretVaultRegistry({"os": RecordingReadWriteVault()})
    operator = admit_local_node_operator(
        actor_id="local.node.operator", action="prepare", command_origin="local.cli"
    )
    scope = NodeAuthorityScope(
        attribution.store_id,
        attribution.history_id,
        attribution.context_id,
        PrincipalScope(attribution.principal_id, attribution.private_space_id),
    )
    attempt = PriorAttemptBinding(
        scope,
        attribution.node_id,
        attribution.operation_id,
        attribution.attempt_id,
        attribution.origin_generation_id,
        MANAGED_MODEL_EVIDENCE_CONTRACT,
    )
    credentials = tuple(
        prepare_node_credential(
            vault=vault,
            operator=operator,
            target=NodeCredentialTarget(service_origin, scope, purpose, binding),
        )
        for purpose, binding in (("new_work", None), ("prior_attempt_evidence", attempt))
    )
    return ManagedExecutionClient(
        vault=vault,
        node_credential=credentials[0],
        evidence_credential=credentials[1],
        node_id=attribution.node_id,
        node_revision=1,
        new_work_guard=lambda: None,
        ca_file=ca_file,
    )


class _WireResponse:
    headers = {"content-type": "application/json"}

    def __init__(self, status, body):
        self.status_code, self.content = status, body


class ManagedWireTests(unittest.TestCase):
    def setUp(self):
        self.origin = origin()
        self.facts = replace(
            prepared_binding().facts, initiator=AgentRunInitiator.for_managed_origin(self.origin)
        )
        self.context = child_context(self.facts)
        self.result = child_result(self.context)
        lifecycle = AgentRunLifecycle(identifier(), identifier(), identifier())
        self.intent = Event(
            1,
            identifier(),
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            self.context.caller_plugin_id,
            AGENT_RUN_EVENT_SOURCE,
            child_intent(self.facts, lifecycle, self.origin.operation_id, self.context),
            "2026-10-05T12:00:00Z",
        )
        self.started = Event(
            2,
            identifier(),
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
            self.context.caller_plugin_id,
            MODEL_INVOCATION_EVENT_SOURCE,
            _model_started_payload(self.context),
            "2026-10-05T12:00:00Z",
        )
        self.dispatch = ManagedModelDispatch(
            self.context.invocation_id, self.intent, self.started, identifier(), 1
        )
        self.attempt = incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=self.context.invocation_id,
            intent_event=self.intent,
            started_event=self.started,
        )
        self.client = wire_client(self.origin)
        self.assignment = {
            "facts": encode_facts(self.facts),
            "job_id": lifecycle.job_id,
            "run_id": lifecycle.run_id,
            "move_id": lifecycle.move_id,
            "accepted_event_id": identifier(),
            "accepted_event_sequence": 1,
            "request": {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "goal"}],
                "metadata": {},
            },
            "retained_authority_id": self.dispatch.retained_authority_id,
            "retained_authority_revision": 1,
        }

    def test_roundtrip_preserves_inert_identity_and_uncertain_evidence(self):
        for value, encode, decode in (
            (self.facts, encode_facts, decode_facts),
            (self.dispatch, encode_dispatch, decode_dispatch),
            (self.result.request_envelope, encode_request, decode_request),
            (self.attempt, encode_attempt, decode_attempt),
            (
                OriginEngineResult(
                    None, True, BoundModelControllerSnapshot(1, False, self.attempt)
                ),
                encode_engine_result,
                decode_engine_result,
            ),
        ):
            with self.subTest(type=type(value).__name__):
                wire = json.loads(json.dumps(encode(value)))
                self.assertEqual(decode(wire), value)
        restored = decode_attempt(encode_attempt(self.attempt))
        self.assertEqual(restored.intent_event, self.intent)
        self.assertEqual(restored.started_event, self.started)

    def test_model_result_omits_process_state_and_bounds_provider_errors(self):
        value = replace(
            self.result,
            app_home=Path("/private/local/path"),
            preparation=object(),
            invocation_state="provider_failed",
            invocation_reason="private failure",
            provider_error_type="PrivateSDKError",
            provider_error_reason="private credential hint",
            response_error="private response",
        )
        encoded = encode_model_result(value)
        serialized = json.dumps(encoded)
        for secret in (
            "/private/local/path",
            "private failure",
            "PrivateSDKError",
            "private credential hint",
            "private response",
        ):
            self.assertNotIn(secret, serialized)
        self.assertNotIn("app_home", encoded)
        self.assertNotIn("preparation", encoded)
        restored = decode_model_result(encoded)
        self.assertIsNone(restored.app_home)
        self.assertIsNone(restored.preparation)
        self.assertEqual(restored.provider_error_reason, "provider_failed")
        self.assertIsNone(restored.response_envelope)
        restored = decode_model_result(encode_model_result(self.result))
        self.assertEqual(restored.request_envelope, self.result.request_envelope)
        self.assertEqual(restored.response_envelope, self.result.response_envelope)

    def test_exact_fields_boolean_integer_and_native_objects_reject(self):
        encoded = encode_engine_result(
            OriginEngineResult(None, True, BoundModelControllerSnapshot(1, False, self.attempt))
        )
        changes = [dict(encoded, preparation={}), dict(encoded, provider_failed=1)]
        for field, value in (
            ("callback_attempt_count", True),
            ("cardinality_violated", 0),
            ("conversation_history_read", 1),
            ("conversation_history_message_ids", ["foreign"]),
        ):
            candidate = copy.deepcopy(encoded)
            candidate["snapshot"][field] = value
            changes.append(candidate)
        for candidate in changes:
            with self.assertRaises(ManagedWireError):
                decode_engine_result(candidate)
        with self.assertRaises(ManagedWireError):
            decode_engine_result(
                OriginEngineResult(None, True, BoundModelControllerSnapshot(0, False, None))
            )
        with self.assertRaises(ManagedWireError):
            decode_dispatch(dict(encode_dispatch(self.dispatch), retained_authority_revision=True))

    def test_result_or_request_identity_substitution_is_rejected(self):
        base = encode_model_result(self.result)
        for field in ("invocation_id", "provider_id", "provider_plugin_id", "capability_name"):
            candidate = copy.deepcopy(base)
            candidate["response_envelope"][field] = identifier()
            with self.assertRaises(ManagedWireError):
                decode_model_result(candidate)
        for changes in (
            {"selected_risk_class": "low"},
            {"requested_provider_id": None},
            {"command_origin": "local.cli"},
            {"invocation_id": "not-uuid"},
        ):
            with self.assertRaises(ManagedWireError):
                decode_request(dict(encode_request(self.result.request_envelope), **changes))
        with self.assertRaises(ManagedWireError):
            decode_facts(dict(encode_facts(self.facts), model_authority_scope={}))

    def test_metadata_error_and_oversized_body_rejections_do_not_echo_input(self):
        sentinel = "sensitive-value-must-not-escape"
        candidate = dict(encode_model_result(self.result), invocation_reason=sentinel)
        with self.assertRaises(ManagedWireError) as caught:
            decode_model_result(candidate)
        self.assertNotIn(sentinel, str(caught.exception))
        candidate = encode_request(self.result.request_envelope)
        candidate["payload"]["input"][0]["text"] = "x" * MAX_MANAGED_WIRE_BYTES
        with self.assertRaises(ManagedWireError):
            decode_request(candidate)

    def test_invalid_model_body_remains_typed_evidence_for_owner_classification(self):
        invalid = replace(
            self.result,
            response_envelope=replace(self.result.response_envelope, data={"schema_version": 99}),
        )
        restored = decode_model_result(encode_model_result(invalid))
        self.assertEqual(restored.invocation_state, "succeeded")
        self.assertEqual(restored.response_envelope.data, {"schema_version": 99})
        # Model owner must turn this into response_invalid; codec cannot invent
        # a terminal fact or confuse transport validation with model success.

    def test_malformed_assignment_acknowledgement_retains_unknown(self):
        valid = dict(
            turn_id=self.origin.turn_id,
            state="running",
            revision=2,
            duplicate=False,
            assignment=self.assignment,
        )
        changes = [dict(valid, extra=True), dict(valid, state="completed")]
        for field, value in (
            ("job_id", "not-uuid"),
            ("accepted_event_sequence", True),
            ("retained_authority_revision", True),
        ):
            candidate = copy.deepcopy(valid)
            candidate["assignment"][field] = value
            changes.append(candidate)
        for candidate in changes:
            with (
                self.subTest(candidate=candidate.keys()),
                patch.object(self.client, "_exchange", return_value=candidate),
            ):
                with self.assertRaises(TransactionCommitOutcomeUnknownError):
                    self.client.submit(
                        conversation_id=identifier(),
                        preset_id="preset",
                        preset_revision="1",
                        text_blocks=("goal",),
                        idempotency_key=identifier(),
                    )
                self.assertIsNone(self.client.assignment)

    def test_malformed_start_or_completion_acknowledgement_retains_unknown(self):
        self.client.assignment = self.assignment
        for candidate in (
            {},
            dict(encode_dispatch(self.dispatch), retained_authority_id=identifier()),
        ):
            with (
                patch.object(self.client, "_exchange", return_value=candidate),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
            ):
                self.client.begin_model(self.result.request_envelope)
        result = OriginEngineResult(None, True, BoundModelControllerSnapshot(0, False, None))
        for candidate in (
            {},
            {"turn_id": identifier(), "state": "completed", "revision": 3},
            {"turn_id": self.origin.turn_id, "state": "completed", "revision": True},
        ):
            with (
                patch.object(self.client, "_exchange", return_value=candidate),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
            ):
                self.client.complete(result)

    def test_post_mutation_5xx_and_bad_json_are_unknown_and_known_denial_is_preserved(self):
        for status, body in (
            (503, b'{"detail":"unavailable"}'),
            (500, b"{}"),
            (200, b"{bad"),
            (200, b'{"x":1,"x":2}'),
        ):

            def received(*args, status=status, body=body, **kwargs):
                return self.client._response(_WireResponse(status, body), mutating=True)

            with (
                patch.object(self.client, "_request", side_effect=received),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
            ):
                self.client._exchange("/model/start", {}, new_work=True)

        def denied(*args, **kwargs):
            return self.client._response(
                _WireResponse(401, b'{"detail":"authentication_required"}'), mutating=True
            )

        with patch.object(self.client, "_request", side_effect=denied):
            with self.assertRaises(ManagedExecutionClientError) as caught:
                self.client._exchange("/model/start", {}, new_work=True)
            self.assertEqual(caught.exception.code, "authentication_required")

    def test_settlement_requires_full_immutable_assignment_and_credential_receipt(self):
        acknowledged = dict(
            turn_id=self.origin.turn_id,
            state="running",
            revision=2,
            duplicate=False,
            assignment=copy.deepcopy(self.assignment),
        )
        with patch.object(self.client, "_exchange", return_value=acknowledged):
            self.client.submit(
                conversation_id=identifier(),
                preset_id="preset",
                preset_revision="1",
                text_blocks=("goal",),
                idempotency_key=identifier(),
            )
        summary = {"turn_id": self.origin.turn_id, "state": "failed", "revision": 3}
        result = OriginEngineResult(None, True, BoundModelControllerSnapshot(0, False, None))
        with patch.object(self.client, "_exchange", return_value=summary):
            returned = self.client.complete(result)
        references = tuple(
            OriginCredentialReference(
                credential.registration.credential_id,
                credential.registration.verifier_digest,
                credential.secret_ref,
            )
            for credential in (self.client.node_credential, self.client.evidence_credential)
        )
        preparation = OriginAttemptPreparation(
            identifier(),
            1,
            self.client.target.service_origin,
            self.client.evidence_credential.registration.target.attempt,
            references[0],
            references[1],
            "sha256:" + "f" * 64,
        )
        accepted = self.client._accepted_assignment
        custody = OriginAttemptCustody(
            custody_id=identifier(),
            context_relation_id=identifier(),
            local_principal_id=identifier(),
            preparation=preparation,
            assignment=accepted,
            dispatch=None,
            vault_confirmed=True,
            engine_entered=True,
            model_effect_entered=False,
            model_start_child_id=None,
            unknown_phases=(),
            custody_state="unresolved",
            revision=2,
            prepared_event_id=identifier(),
            source_event_id=identifier(),
        )
        self.client.require_disposition(custody, disposition="settled", scope=None)

        for field, value in (
            ("run_id", identifier()),
            ("move_id", identifier()),
            ("binding_digest", "sha256:" + "a" * 64),
            ("agent_authority_scope_digest", "sha256:" + "b" * 64),
            ("model_authority_scope_digest", "sha256:" + "c" * 64),
            ("accepted_event_id", identifier()),
            ("accepted_event_sequence", accepted.accepted_event_sequence + 1),
            ("retained_authority_revision", accepted.retained_authority_revision + 1),
        ):
            altered = replace(custody, assignment=replace(accepted, **{field: value}))
            with self.subTest(field=field), self.assertRaises(OriginCustodyError):
                self.client.require_disposition(altered, disposition="settled", scope=None)
        altered = replace(
            custody,
            preparation=replace(
                preparation,
                evidence_credential=replace(references[1], verifier_digest="0" * 64),
            ),
        )
        with self.assertRaises(OriginCustodyError):
            self.client.require_disposition(altered, disposition="settled", scope=None)
        # Mutable consumer-facing values cannot rewrite the privately retained
        # assignment or completion proof.
        acknowledged["assignment"]["run_id"] = identifier()
        returned.update(turn_id=identifier(), state="outcome_unknown", revision=999)
        self.client.require_disposition(custody, disposition="settled", scope=None)


class ManagedExecutionTransportTests(unittest.TestCase):
    """Real TLS wire limits and ownership, independent of canonical execution tests."""

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.certificate, key = _certificate(self.directory)
        self.origin = origin()
        self.posts = []
        self.get_delay = self.post_delay = 0
        self.foreign_workspace = False
        self.supported_contracts = [execution_transport.MANAGED_EXECUTION_CONTRACT]
        self.response_payload = {"received": True}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_arguments):
                pass

            def respond(self, payload):
                body = json.dumps(payload, separators=(",", ":")).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):
                if self.headers.get("Authorization") is not None:
                    raise AssertionError("Public deployment received a credential.")
                time.sleep(owner.get_delay)
                self.respond(
                    {
                        "store_id": identifier()
                        if owner.foreign_workspace
                        else owner.origin.store_id,
                        "history_id": owner.origin.history_id,
                        "supported_contracts": owner.supported_contracts,
                    }
                )

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                owner.posts.append((self.path, body))
                time.sleep(owner.post_delay)
                self.respond(owner.response_payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        trust.load_cert_chain(self.certificate, key)
        self.server.socket = trust.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.client = wire_client(
            self.origin,
            service_origin=f"https://127.0.0.1:{self.server.server_port}",
            ca_file=str(self.certificate),
        )

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())

    @contextlib.contextmanager
    def children(self):
        original, children = issuer_transport.subprocess.Popen, []

        def spawn(*arguments, **options):
            process = original(*arguments, **options)
            children.append(process)
            return process

        try:
            with patch.object(issuer_transport.subprocess, "Popen", side_effect=spawn):
                yield children
        finally:
            live = [child for child in children if child.poll() is None]
            for child in live:
                child.kill()
                child.wait(timeout=2)
            self.assertFalse(live, "The caller must reap every request before returning.")
            self.assertTrue(all(child.stdin.closed and child.stdout.closed for child in children))

    def exchange(self, payload=None):
        return self.client._exchange("/model/evidence", payload or {}, new_work=False)

    def test_real_tls_preserves_large_typed_wire_bodies_and_closed_profile_limits(self):
        facts = replace(
            prepared_binding().facts, initiator=AgentRunInitiator.for_managed_origin(self.origin)
        )
        result = child_result(child_context(facts))
        result = replace(
            result,
            response_envelope=replace(
                result.response_envelope,
                data={"schema_version": 1, "output": [{"type": "text", "text": "x" * 190_000}]},
            ),
        )
        encoded = encode_model_result(result)
        self.assertEqual(decode_model_result(encoded).response_envelope, result.response_envelope)
        self.response_payload = encoded
        with self.children() as children:
            received = self.exchange(encoded)
        self.assertEqual(decode_model_result(received).response_envelope, result.response_envelope)
        self.assertGreater(len(self.posts[0][1]), 131_072)
        self.assertLess(len(self.posts[0][1]), 262_144)
        self.assertEqual(len(children), 2)
        self.assertEqual(json.loads(self.posts[0][1]), encoded)

        # Default metadata/issuer transport has not inherited execution's caps.
        transport = issuer_transport.BoundedHttpsTransport(
            validate_endpoint=lambda _url: None, ca_file=str(self.certificate), timeout_seconds=2
        )
        with transport, self.assertRaises(issuer_transport.ManagedHttpsError):
            transport.handle_request(
                execution_transport.httpx2.Request(
                    "POST", self.client.target.service_origin + "/oversize", json=encoded
                )
            )
        self.assertFalse(transport.dispatched)
        with self.assertRaises(issuer_transport.ManagedHttpsError):
            issuer_transport.BoundedHttpsTransport(
                validate_endpoint=lambda _url: None,
                ca_file=None,
                timeout_seconds=2,
                profile="unbounded",
            )

    def test_contextual_profile_carries_full_attachment_limit_and_preserves_control_limit(self):
        import base64

        from branespace.kernel.ports.governance.managed_access import (
            MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
            MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES,
        )

        self.supported_contracts.append(MANAGED_CONTEXTUAL_EXECUTION_CONTRACT)
        self.client._contextual = True
        material = base64.b64encode(b"x" * (16 * 1024 * 1024)).decode()
        self.response_payload = {"material": material}
        with self.children():
            response = self.exchange({"job_id": identifier(), "material": material})
        self.assertEqual(response, self.response_payload)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(json.loads(self.posts[0][1])["material"], material)
        with self.assertRaises(ManagedExecutionClientError):
            self.client._exchange("/turns", {"material": material}, new_work=True)
        with self.assertRaises(ManagedExecutionClientError):
            self.exchange(
                {"job_id": identifier(), "material": "x" * MAX_MANAGED_CONTEXTUAL_EXCHANGE_BYTES}
            )
        self.assertEqual(len(self.posts), 1)

    def test_execution_overflow_is_rejected_without_post_and_response_overflow_is_unknown(self):
        with self.children() as children, self.assertRaises(ManagedExecutionClientError) as caught:
            self.exchange({"text": "x" * 262_144})
        self.assertEqual(caught.exception.code, "invalid_request")
        self.assertEqual(children, [])
        self.assertEqual(self.posts, [])
        self.response_payload = {"text": "x" * 262_144}
        with self.children() as children, self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.exchange()
        self.assertEqual(len(children), 2)
        self.assertEqual(len(self.posts), 1)

    def test_foreign_deployment_and_expired_guard_never_disclose_or_post(self):
        self.foreign_workspace = True
        with (
            patch.object(
                self.client, "_bearer", side_effect=AssertionError("Unexpected vault read")
            ),
            self.children() as children,
            self.assertRaises(ManagedExecutionClientError) as caught,
        ):
            self.exchange()
        self.assertEqual(caught.exception.code, "workspace_changed")
        self.assertEqual(len(children), 1)
        self.foreign_workspace = False
        self.supported_contracts = [execution_transport.MANAGED_EXECUTION_CONTRACT]
        self.client.new_work_guard = lambda: time.sleep(0.4)
        with (
            patch.object(execution_transport, "_EXCHANGE_TIMEOUT_SECONDS", 0.3),
            self.children() as children,
            self.assertRaises(ManagedExecutionClientError) as caught,
        ):
            self.client._exchange("/model/start", {}, new_work=True)
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertEqual(len(children), 1)
        self.assertEqual(self.posts, [])

    def test_shared_deadline_after_received_post_is_unknown_without_retry(self):
        self.get_delay, self.post_delay = 0.35, 0.45
        started = time.monotonic()
        with (
            patch.object(execution_transport, "_EXCHANGE_TIMEOUT_SECONDS", 0.9),
            self.children() as children,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.exchange()
        self.assertLess(time.monotonic() - started, 1.6)
        self.assertEqual(len(children), 2)
        self.assertEqual(len(self.posts), 1)

    def test_stalled_dns_deadline_reaps_worker_without_post(self):
        wrapper, marker = self.directory / "resolver.py", self.directory / "resolver-entered"
        wrapper.write_text(
            "import runpy, socket, time\nfrom pathlib import Path\n"
            "def stalled(*args, **kwargs):\n"
            f"    Path({str(marker)!r}).write_text('entered')\n"
            "    time.sleep(5)\n"
            "socket.getaddrinfo = stalled\n"
            f"runpy.run_path({str(issuer_transport.ISSUER_WORKER_PATH)!r}, run_name='__main__')\n"
        )
        started = time.monotonic()
        with (
            patch.object(issuer_transport, "ISSUER_WORKER_PATH", wrapper),
            patch.object(execution_transport, "_EXCHANGE_TIMEOUT_SECONDS", 0.5),
            self.children() as children,
            self.assertRaises(ManagedExecutionClientError) as caught,
        ):
            self.exchange()
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertTrue(marker.exists())
        self.assertEqual(len(children), 1)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(self.posts, [])

    def test_stalled_tls_handshake_is_aborted_and_socket_worker_are_closed(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        self.addCleanup(listener.close)
        entered, closed = threading.Event(), threading.Event()

        def stalled():
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(3)
                while peer.recv(8192):
                    entered.set()
                closed.set()

        thread = threading.Thread(target=stalled, daemon=True)
        thread.start()
        self.client = wire_client(
            self.origin,
            service_origin=f"https://127.0.0.1:{listener.getsockname()[1]}",
            ca_file=str(self.certificate),
        )
        with (
            patch.object(execution_transport, "_EXCHANGE_TIMEOUT_SECONDS", 0.5),
            self.children() as children,
            self.assertRaises(ManagedExecutionClientError) as caught,
        ):
            self.exchange()
        self.assertEqual(caught.exception.code, "unavailable")
        self.assertTrue(entered.is_set())
        self.assertTrue(closed.wait(timeout=1))
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(children), 1)


class ContextualBodyAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_node_and_exact_attempt_are_checked_before_consuming_large_body(self):
        from types import SimpleNamespace

        from fastapi import HTTPException
        from starlette.requests import Request

        from branespace.kernel.ports.governance.managed_access import (
            MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
            ManagedEndpointError,
        )
        from branespace.surfaces.http.features.governance.managed_access.execution_routes import (
            _message,
        )

        reads, admissions = [], []

        async def receive():
            reads.append(True)
            raise AssertionError("An unauthenticated contextual body must not be read.")

        def deny(**message):
            admissions.append(message)
            raise ManagedEndpointError("authentication_required")

        for operation_kind in ("begin_model", "model_evidence"):
            job = identifier()
            headers = {
                "authorization": "Bearer " + "x" * 84,
                "branespace-contract": MANAGED_CONTEXTUAL_EXECUTION_CONTRACT,
                "branespace-store": identifier(),
                "branespace-history": identifier(),
                "branespace-job": job,
                "content-type": "application/json",
                "content-length": "20000000",
            }
            if operation_kind == "begin_model":
                headers["branespace-evidence-authorization"] = "Bearer " + "y" * 84
            request = Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/",
                    "query_string": b"",
                    "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
                    "app": SimpleNamespace(
                        state=SimpleNamespace(
                            managed_execution_endpoint=SimpleNamespace(check_contextual_body=deny)
                        )
                    ),
                },
                receive,
            )
            with self.assertRaises(HTTPException) as raised:
                await _message(
                    request, operation_kind, secondary_evidence=operation_kind == "begin_model"
                )
            self.assertEqual(raised.exception.status_code, 401)
            self.assertEqual(admissions[-1]["job_id"], job)
            self.assertEqual(admissions[-1]["operation_kind"], operation_kind)
        self.assertEqual(reads, [])
        self.assertEqual(len(admissions), 2)
