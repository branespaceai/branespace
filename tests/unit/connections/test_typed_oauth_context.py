"""Typed context protocol with explicit journal/vault seams and the real wire/guard."""

import copy
import json
import pickle
import time
import unittest
from contextlib import contextmanager
from threading import Thread, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.oauth import resource_http as http
from branespace.app.services.agents.tools.execution import oauth_context as owner
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.governance.authorizations.custody import (
    resource as protected_resource_context,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    OAuthResourceAuthorization,
)
from branespace.kernel.domain.governance.credential_response_policy import (
    CredentialReflectionBlocked,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    ToolInvocationReservation,
    tool_invocation_dispatch_fact,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthEndpointProjection,
    protected_resource_request_commitment,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.resource_bindings import (
    oauth_endpoint_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    send_protected_resource_request,
)
from tests.contract.tools.agent.test_binding_authority import DIGEST, typed_binding_payload
from tests.contract.tools.agent.test_invocation_records import reservation_payload
from tests.contract.tools.agent.test_run_approvals import NOW
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

TOKEN = "fixture.typed.context.bearer"
ENDPOINT = "https://resource.example/api"


class TypedOAuthContextTests(unittest.TestCase):
    def setUp(self):
        value = typed_binding_payload() | {
            "authentication_class": "oauth_bearer",
            **dict.fromkeys(CONNECTION_COMMITMENT_FIELDS, DIGEST),
        }
        self.binding = SavedToolBinding(value)
        reserved = ToolInvocationReservation(
            reservation_payload(
                authentication="oauth_bearer",
                binding_payload=value,
            )
        )
        self.record = SimpleNamespace(reservation=reserved, dispatch=None, settlement=None)
        self.current, self.lost_ack = True, False
        self.journal = object.__new__(FunctionToolInvocationJournal)
        self.journal.inspect = Mock(side_effect=lambda seal: self.record)
        self.journal.revalidate = Mock(side_effect=self.require_current)
        self.journal.revalidate_settlement = Mock(side_effect=self.require_current)
        self.journal.operation_deadline_ns = Mock(
            side_effect=lambda seal: time.monotonic_ns() + 30_000_000_000
        )
        self.journal.mark_dispatch_started = Mock(side_effect=self.mark)
        self.storage_active = False
        self.store = SimpleNamespace(
            require_oauth_fence=Mock(),
            invalidate_oauth_recipient=Mock(),
            inspect_oauth_recipient_rejection=Mock(),
        )
        self.phase = SimpleNamespace(
            session=SimpleNamespace(tool_invocations=self.store), scope=object()
        )
        self.journal._storage = SimpleNamespace(read=lambda _operation: self.borrow())
        self.journal._require_storage = Mock(side_effect=self.require_phase)
        self.journal._transaction = Mock(side_effect=lambda *_args: self.borrow())
        endpoint = OAuthEndpointProjection(
            {
                "schema_id": "connection.authorization.oauth.endpoint_projection.v1",
                "schema_version": 1,
                "connection_type_id": "fixture.oauth",
                "connection_type_declaration_digest": DIGEST,
                "endpoint_field_projection_digest": DIGEST,
                "endpoint": ENDPOINT,
                "endpoint_digest": oauth_endpoint_digest(ENDPOINT),
            }
        )
        origin = SimpleNamespace(
            consumer_class="typed_capability",
            connection_id="conn_" + "1" * 32,
            connection_digest=DIGEST,
            consumer_digest=DIGEST,
            consumer_binding={
                key: value[key]
                for key in (
                    "capability_name",
                    "provider_id",
                    "provider_plugin_id",
                    "activated_manifest_digest",
                    "runtime_artifact_revision",
                    "contract_steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                )
            }
            | {
                "typed_contract_policy_digest": value["agent_tool_contract_policy_digest"],
                "protected_resource_compatibility_facet_digest": DIGEST,
            },
            oauth_endpoint_projection=endpoint,
            source=SimpleNamespace(
                owner=SimpleNamespace(digest=DIGEST),
                facet=SimpleNamespace(digest=DIGEST, payload={"network_policy_digest": DIGEST}),
            ),
        )
        self.authorization = OAuthResourceAuthorization(
            SimpleNamespace(pointer={"bundle_revision": 1}),
            object(),
            {k: value[k] for k in CONNECTION_COMMITMENT_FIELDS},
            object(),
            origin,
        )
        self.read = Mock(side_effect=self.read_bearer)
        vault = SimpleNamespace(read_candidate=self.read)
        self.use = self.store.require_oauth_fence
        self.enterContext(
            patch.object(protected_resource_context, "OAuthCredentialVault", return_value=vault)
        )
        self.context = owner.TypedToolOAuthContext(
            journal=self.journal,
            seal=object(),
            binding=self.binding,
            authorization=self.authorization,
            runtime_scope=SimpleNamespace(_run_while_active=lambda fn: fn()),
            resolver=http.OAuthPublicDnsResolver(),
        )
        self.addCleanup(self.context.close)
        self.plan = dict(
            body=b"",
            method="GET",
            target=ENDPOINT + "/items",
            headers={"accept": "application/json"},
        )
        self.socket = FakeTlsSocket(response(b'{"items":[]}'))
        self.enterContext(patch("socket.getaddrinfo", side_effect=public_dns))
        self.opened = self.enterContext(
            patch.object(http, "open_oauth_pinned_connection", return_value=self.socket)
        )

    @contextmanager
    def borrow(self):
        self.assertFalse(self.storage_active)
        self.storage_active = True
        try:
            yield self.phase
        finally:
            self.storage_active = False

    def require_phase(self, phase):
        self.assertTrue(self.storage_active)
        self.assertIs(phase, self.phase)

    def require_current(self, seal):
        if not self.current:
            raise ValueError("synthetic private denial")

    def mark(self, seal, *, protected_resource_dispatch):
        self.record.dispatch = tool_invocation_dispatch_fact(
            self.record.reservation,
            dispatched_at=NOW,
            protected_resource_dispatch=protected_resource_dispatch,
        )
        if self.lost_ack:
            raise OSError("synthetic acknowledgement loss")

    def read_bearer(self, **kwargs):
        self.assertFalse(self.storage_active)
        kwargs["require_current"]()
        self.assertIsNotNone(self.record.dispatch)
        self.assertTrue(self.context._consumed)
        return SimpleNamespace(take_access_token=lambda: SecretValue(TOKEN), close=lambda: None)

    def dispatch(self):
        address = self.context.mark_protected_resource_dispatch_started(
            self.plan["target"], protected_resource_request_commitment(**self.plan)
        )
        return send_protected_resource_request(address, **self.plan)

    def test_complete_typed_request_guards_raw_and_normalized_before_one_use_closure(self):
        self.assertEqual(self.context.endpoint_projection.payload["endpoint"], ENDPOINT)
        status, body = self.dispatch()
        self.assertEqual(status, 200)
        self.context.admit_protected_response(body)
        digest = self.context.admit_normalized(json.loads(body))
        self.assertTrue(digest.startswith("sha256:"))
        self.journal.revalidate_settlement.assert_called()
        self.read.assert_called_once()
        self.opened.assert_called_once()
        self.assertEqual(len(self.socket.sent), 1)
        self.assertNotIn(TOKEN, repr(self.record.dispatch))
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.require_access_token()

    def test_lost_marker_acknowledgement_keeps_dispatch_but_releases_no_token_or_bytes(self):
        self.lost_ack = True
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.dispatch()
        self.assertIsNotNone(self.record.dispatch)
        self.read.assert_not_called()
        self.opened.assert_not_called()
        self.assertEqual(self.socket.sent, [])

    def test_token_before_address_consumption_poisoned_and_cannot_be_retried(self):
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.require_access_token()
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.dispatch()
        self.read.assert_not_called()

    def test_guard_requires_actual_transport_body_and_explicit_provider_admission(self):
        _, body = self.dispatch()
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.admit_protected_response(body + b" ")
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.admit_normalized({"items": []})

    def test_missing_raw_admission_or_late_revocation_prevents_normalized_release(self):
        self.dispatch()
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.admit_normalized({"items": []})

    def test_normalized_reflection_fences_exact_recipient_and_never_claims_settlement(self):
        _, body = self.dispatch()
        self.context.admit_protected_response(body)

        def invalidate(*, scope, expected, require_evidence):
            self.assertIs(expected, self.record)
            require_evidence(expected)
            return DIGEST

        with (
            patch.object(
                self.store, "invalidate_oauth_recipient", side_effect=invalidate
            ) as rejected,
            patch.object(self.store, "inspect_oauth_recipient_rejection", return_value=DIGEST),
            self.assertRaises(CredentialReflectionBlocked),
        ):
            self.context.admit_normalized({"text": TOKEN})
        rejected.assert_called_once()
        self.assertIsNone(self.record.settlement)

    def test_revocation_after_request_prevents_any_result_admission(self):
        _, body = self.dispatch()
        self.current = False
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context.admit_protected_response(body)
        self.read.assert_called_once()

    def test_late_revocation_before_normalized_admission_releases_no_digest(self):
        _, body = self.dispatch()
        self.context.admit_protected_response(body)
        self.current = False
        with self.assertRaises(ValueError):
            self.context.admit_normalized({"items": []})
        self.assertFalse(self.context._open)
        self.assertIsNone(self.context._bearer._private)

    def test_normalized_scan_preserves_distinct_agent_settlement_admission_once(self):
        _, body = self.dispatch()
        self.context.admit_protected_response(body)
        self.journal.revalidate.reset_mock()
        self.journal.revalidate_settlement.reset_mock()
        self.context.admit_normalized({"items": []})
        self.journal.revalidate.assert_called_once_with(self.context._seal)
        self.journal.revalidate_settlement.assert_called_once_with(self.context._seal)

    def test_local_owner_guard_checks_exact_record_and_runtime_without_storage(self):
        self.journal.revalidate.reset_mock()
        self.journal.revalidate_settlement.reset_mock()
        self.use.reset_mock()
        self.context._require_local()
        self.context._provider_open = False
        self.context._require_local()
        self.journal.revalidate.assert_not_called()
        self.journal.revalidate_settlement.assert_not_called()
        self.use.assert_not_called()

        self.record.settlement = {"state": "succeeded"}
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context._require_local()
        self.record.settlement = None
        with (
            patch.object(
                self.context._scope,
                "_run_while_active",
                side_effect=ValueError("runtime scope closed"),
            ),
            self.assertRaises(ValueError),
        ):
            self.context._require_local()

    def test_local_guard_rejects_expiry_foreign_thread_and_replaced_dispatch(self):
        saved_deadline = self.context._deadline_ns
        self.context._deadline_ns = time.monotonic_ns() - 1
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context._require_local()
        self.context._deadline_ns = saved_deadline
        with (
            patch.object(
                self.journal, "operation_deadline_ns", return_value=time.monotonic_ns() - 1
            ),
            self.assertRaises(owner.TypedToolOAuthUnavailable),
        ):
            self.context._require_local()
        failures = []

        def foreign():
            try:
                self.context._require_local()
            except owner.TypedToolOAuthUnavailable:
                failures.append(True)

        self.journal.inspect.reset_mock()
        thread = Thread(target=foreign)
        thread.start()
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [True])
        self.journal.inspect.assert_not_called()
        self.dispatch()
        self.record.dispatch = dict(self.record.dispatch, dispatch_fence_digest=DIGEST)
        with self.assertRaises(owner.TypedToolOAuthUnavailable):
            self.context._require_local()

    def test_vault_callback_authority_loss_prevents_token_return_and_network_send(self):
        def revoked_vault(**values):
            values["require_current"]()
            self.current = False
            values["require_current"]()
            self.fail("revoked vault result was released")

        self.read.side_effect = revoked_vault
        with self.assertRaises(http.OAuthResourceTransportUnavailable):
            self.dispatch()
        self.read.assert_called_once()
        self.assertEqual(self.socket.sent, [])
        self.assertTrue(self.socket.closed)

    def test_private_transport_transitions_use_local_guards_without_new_authority_reads(self):
        consume, receive = self.context._consume_address, self.context._receive_response
        transitions = []

        def locally_guarded(transition, *args):
            before = (
                self.journal.revalidate.call_count,
                self.journal.revalidate_settlement.call_count,
                self.use.call_count,
            )
            transition(*args)
            self.assertEqual(
                (
                    self.journal.revalidate.call_count,
                    self.journal.revalidate_settlement.call_count,
                    self.use.call_count,
                ),
                before,
            )
            transitions.append(transition)

        with (
            patch.object(
                self.context,
                "_consume_address",
                side_effect=lambda *a: locally_guarded(consume, *a),
            ),
            patch.object(
                self.context,
                "_receive_response",
                side_effect=lambda *a: locally_guarded(receive, *a),
            ),
        ):
            self.assertEqual(self.dispatch(), (200, b'{"items":[]}'))
        self.assertEqual(transitions, [consume, receive])

    def test_private_transport_transitions_reject_closed_provider(self):
        _, body = self.dispatch()
        address = self.context._address
        binding = self.context._dispatch["protected_resource_dispatch"][
            "approved_address_binding_digest"
        ]
        self.context._provider_open = False
        # Isolate the provider-open guard with otherwise valid transition state.
        self.context._consumed = False
        with patch.object(self.context, "close") as closed:
            with self.assertRaises(owner.TypedToolOAuthUnavailable):
                self.context._consume_address(address, binding)
            self.assertFalse(self.context._consumed)
            self.context._consumed, self.context._raw = True, None
            with self.assertRaises(owner.TypedToolOAuthUnavailable):
                self.context._receive_response(address, 200, body)
            self.assertIsNone(self.context._raw)
            self.assertEqual(closed.call_count, 2)

    def test_revocation_after_dns_recheck_stops_before_private_address_consumption(self):
        calls = []

        def revoked_dns(*args, **kwargs):
            answer = public_dns(*args, **kwargs)
            calls.append(True)
            if len(calls) == 2:
                self.current = False
            return answer

        with (
            patch("socket.getaddrinfo", side_effect=revoked_dns),
            patch.object(
                self.context, "_consume_address", wraps=self.context._consume_address
            ) as consumed,
            self.assertRaises(http.OAuthResourceTransportUnavailable),
        ):
            self.dispatch()
        self.assertEqual(len(calls), 2)
        consumed.assert_not_called()
        self.assertFalse(self.context._consumed)
        self.opened.assert_not_called()
        self.read.assert_not_called()
        self.assertEqual(self.socket.sent, [])

    def test_revocation_during_recv_stops_before_private_response_capture(self):
        recv = self.socket.recv

        def revoked_recv(count):
            raw = recv(count)
            self.current = False
            return raw

        with (
            patch.object(self.socket, "recv", side_effect=revoked_recv),
            patch.object(
                self.context, "_receive_response", wraps=self.context._receive_response
            ) as received,
            self.assertRaises(http.OAuthResourceTransportUnavailable),
        ):
            self.dispatch()
        received.assert_not_called()
        self.assertIsNone(self.context._raw)
        self.read.assert_called_once()
        self.assertEqual(len(self.socket.sent), 1)
        self.assertTrue(self.socket.closed)

    def test_direct_local_guard_rejects_closed_busy_uncertain_or_changed_owner(self):
        from branespace.app.services.governance.capabilities.invocations.oauth import (
            _DirectOAuthContext,
        )

        direct = object.__new__(_DirectOAuthContext)
        direct._open, direct._thread = True, get_ident()
        direct._deadline_ns = time.monotonic_ns() + 30_000_000_000
        direct._scope = SimpleNamespace(_run_while_active=lambda fn: fn())
        direct._acknowledged, direct._dispatch = False, None
        direct._owner = SimpleNamespace(
            _require_open=Mock(),
            _busy=False,
            _writer_unknown=False,
            record=SimpleNamespace(dispatch=None),
            require_current=Mock(),
        )
        direct._require_local()
        direct._owner.require_current.assert_not_called()
        for field in ("_busy", "_writer_unknown"):
            setattr(direct._owner, field, True)
            with self.subTest(state=field), self.assertRaises(ValueError):
                direct._require_local()
            setattr(direct._owner, field, False)
        direct._acknowledged, direct._dispatch = True, {"marker": "expected"}
        with self.assertRaises(ValueError):
            direct._require_local()
        direct._owner.record.dispatch = direct._dispatch
        direct._owner._require_open.side_effect = ValueError("owner closed")
        with self.assertRaises(ValueError):
            direct._require_local()

    def test_context_is_not_copyable_or_serializable(self):
        for clone in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                clone(self.context)


if __name__ == "__main__":
    unittest.main()
