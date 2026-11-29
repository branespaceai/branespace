"""Direct typed OAuth resource invocation on an explicitly selected Core store."""

import json
import socket as network_socket
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.oauth import metadata_http, resource_http
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.connections import set_global_default_connection
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from tests.integration.extensions.authorization.lifecycle.test_selected_refresh import (
    SelectedRefreshContract,
)
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

HANDLER = """
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import protected_resource_request_commitment
from branespace.plugin_api.runtime.connection_authorization_v1 import send_protected_resource_request
import json
def typed_read(request, context):
    plan = dict(method='GET', target=context.endpoint_projection.payload['endpoint'],
                headers={'accept': 'application/json'}, body=b'')
    address = context.mark_protected_resource_dispatch_started(
        plan['target'], protected_resource_request_commitment(**plan))
    status, body = send_protected_resource_request(address, **plan)
    context.admit_protected_response(body)
    return json.loads(body)
"""


class SelectedDirectResourceContract(CallbackRecoveryFixture):
    consumer_class = "typed_capability"
    resource_risk_class = "low"
    initial = SelectedRefreshContract.initial

    def test_changed_proof_after_resource_guard_reacquires_canonical_facts(self):
        from .resource_retention import verify_changed_resource_guard_proof

        verify_changed_resource_guard_proof(self)

    def test_closed_resource_read_releases_leases_and_reacquires_authority_facts(self):
        from .closed_resource_reads import verify_closed_resource_read

        verify_closed_resource_read(self)

    def test_closed_resource_read_failure_retires_its_operation_owner(self):
        from .closed_resource_reads import verify_closed_read_failure

        verify_closed_read_failure(self)

    def test_closed_resource_read_does_not_publish_before_native_cleanup(self):
        from .closed_resource_reads import verify_closed_read_cleanup

        verify_closed_read_cleanup(self)

    def test_cold_resource_read_requires_exact_graph_and_selector_evidence(self):
        from .closed_resource_reads import verify_cold_resource_evidence

        verify_cold_resource_evidence(self)

    def test_closed_resource_read_rejects_inconsistent_permission_evidence(self):
        from .closed_resource_reads import verify_closed_permission_evidence

        verify_closed_permission_evidence(self)

    def test_closed_permission_admission_releases_custody_and_rechecks_revocation(self):
        from branespace.app.services.governance.permissions.storage import (
            read_permission_grants,
            read_published_permission_grants,
        )
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession
        from branespace.kernel.domain.governance.permissions import PermissionGrantStatus

        with self.ready_resource():
            runtime = self.mounted.loading_result_for_host(
                app_home=self.home, source_roots=self.roots
            )
            provider = runtime._publication_metadata.storage_provider
            values = dict(
                home=self.home,
                storage_provider=provider,
                runtime_loading_result=runtime,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
            )
            expected = read_permission_grants(**values, status=PermissionGrantStatus.ACTIVE)
            self.assertEqual(len(expected), 1)
            with patch.object(
                DeferredStorageSession,
                "admitted_read",
                side_effect=AssertionError("Fixed permission read used callback phase"),
            ):
                actual = read_published_permission_grants(**values)
            self.assertEqual(actual, expected)
            self.assertEqual(self.active_storage_leases(provider), 0)
            revoke_permission(
                home=self.home,
                storage_provider=provider,
                caller_plugin_id=values["caller_plugin_id"],
                capability_name="document.read",
                risk_class=self.resource_risk_class,
                command_origin="local.cli",
            )
            self.assertEqual(read_published_permission_grants(**values), ())
            self.assertEqual(self.active_storage_leases(provider), 0)

    def test_closed_permission_observation_keeps_exact_selectors_and_host_lifetime(self):
        from concurrent.futures import ThreadPoolExecutor
        from dataclasses import replace

        from branespace.app.services.governance.capabilities.admissions.observations import (
            PermissionAdmissionObservation,
        )
        from branespace.app.services.governance.permissions.storage import (
            read_published_permission_grants,
        )
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.kernel.domain.governance.permissions import PermissionRequest
        from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.ready_resource():
            runtime = self.mounted.loading_result_for_host(
                app_home=self.home, source_roots=self.roots
            )
            publication = runtime._publication_metadata
            provider = publication.storage_provider
            caller = self.source_id.rsplit(".", 1)[0]
            request = RuntimeAuthorityRequest(
                publication.history,
                (publication.cursor,),
                (),
                (),
                permission_request=PermissionRequest(caller, "document.read"),
            )
            for changed in (
                replace(request, include_identity=True),
                replace(request, permission_request=None),
                replace(request, runtime_cursors=(publication.cursor, publication.cursor)),
            ):
                with self.assertRaises(ValueError):
                    provider.permission_admission_facts(changed)
            facts = provider.permission_admission_facts(request)
            self.assertEqual(self.active_storage_leases(provider), 0)
            acquire = type(provider).permission_admission_facts

            def replace_publication(selected, requested):
                result = acquire(selected, requested)
                object.__setattr__(runtime, "_publication_metadata", replace(publication))
                return result

            try:
                with (
                    patch.object(type(provider), "permission_admission_facts", replace_publication),
                    self.assertRaises(PermissionGrantReadError),
                ):
                    read_published_permission_grants(
                        self.home,
                        storage_provider=provider,
                        runtime_loading_result=runtime,
                        caller_plugin_id=caller,
                        capability_name="document.read",
                    )
            finally:
                object.__setattr__(runtime, "_publication_metadata", publication)
            values = dict(
                home=self.home,
                provider=provider,
                runtime=runtime,
                caller_plugin_id=caller,
                capability_name="document.read",
            )
            (changes,) = facts.runtime_changes
            for changed in (
                object(),
                replace(changes, reason="unavailable"),
                replace(changes, invalidate_all=True),
                replace(changes, changed_keys=set()),
                replace(changes, cursor=replace(changes.cursor, history_id="foreign")),
                replace(
                    changes,
                    cursor=replace(changes.cursor, sequence=publication.cursor.sequence - 1),
                ),
                replace(changes, cursor=replace(publication.cursor, event_id="foreign")),
            ):
                with (
                    self.assertRaises(PermissionGrantReadError),
                    PermissionAdmissionObservation.for_runtime_authority(
                        facts=replace(facts, runtime_changes=(changed,)), **values
                    ),
                ):
                    self.fail("Malformed permission publication evidence was released.")
            with PermissionAdmissionObservation.for_runtime_authority(
                facts=facts, **values
            ) as observed:
                self.assertEqual(observed.require_grants(**values), facts.permissions)
                for changed in (
                    dict(provider=object()),
                    dict(runtime=replace(runtime)),
                    dict(caller_plugin_id="fixture.foreign"),
                    dict(capability_name="fixture.foreign"),
                ):
                    with self.assertRaises(PermissionGrantReadError):
                        observed.require_grants(**(values | changed))
                with (
                    ThreadPoolExecutor(max_workers=1) as executor,
                    self.assertRaises(PermissionGrantReadError),
                ):
                    executor.submit(observed.require_grants, **values).result(timeout=1)
            with self.assertRaises(PermissionGrantReadError):
                observed.require_grants(**values)
            phase = fact_readers.closed_read_phase

            @contextmanager
            def unconfirmed(*args, **kwargs):
                with phase(*args, **kwargs) as owner:
                    session = owner._session
                    yield owner
                session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with (
                patch.object(fact_readers, "closed_read_phase", unconfirmed),
                self.assertRaises(TransactionScopeError),
            ):
                provider.permission_admission_facts(request)
            self.assertEqual(self.active_storage_leases(provider), 0)

    def arrange(self):
        if self._testMethodName in {
            "test_ordinary_grant_revoked_during_vault_read_prevents_authenticated_send",
            "test_postcommit_revocation_preserves_dispatch_receipt_and_prevents_send",
            "test_custom_prehandler_revocation_retains_fresh_generic_admission",
            "test_typed_entry_denial_preserves_unconsumed_preparation",
        }:
            self.resource_risk_class = "medium"
        self.prepare_storage_owner()
        SelectionFixture.arrange(self)
        TypedSelectionFixture.arrange_typed_provider(
            self, handler_source=HANDLER, risk_class=self.resource_risk_class
        )

    @contextmanager
    def ready_resource(self, *, expires_in=3600, allow_refresh=True, granted_scope=None):
        with self.initial(
            expires_in=expires_in, allow_refresh=allow_refresh, granted_scope=granted_scope
        ) as (before, vault):
            grant_permission(
                home=self.home,
                storage_provider=self.provider,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
                risk_class=self.resource_risk_class,
                command_origin="local.cli",
            )
            set_global_default_connection(
                home=self.home,
                storage_provider=self.provider,
                connection_type_id=self.connection.connection_type_id,
                connection_id=self.connection.connection_id,
                command_origin="local.cli",
            )
            yield before, vault

    @contextmanager
    def observe_effect_leases(self, vault):
        provider = self.runtime._publication_metadata.storage_provider
        handler = next(
            item for item in self.runtime.provider_handlers if item.provider_id == self.source_id
        )
        codes = {handler.handler.__code__: "handler", FakeTlsSocket.sendall.__code__: "send"}
        codes.update(
            (getattr(type(vault), name).__code__, name)
            for name in ("has_secret", "read_secret", "store_secret", "delete_secret")
        )
        effects = []

        def observe(code, _offset):
            effects.append((codes[code], self.active_storage_leases(provider)))

        monitoring, event = sys.monitoring, sys.monitoring.events.PY_START
        for tool_id in range(6):
            try:
                monitoring.use_tool_id(tool_id, "branespace.oauth_effect_leases")
            except ValueError:
                continue
            break
        else:
            self.fail("No monitoring tool slot is available for effect lease observation")
        try:
            monitoring.register_callback(tool_id, event, observe)
            for code in codes:
                monitoring.set_local_events(tool_id, code, event)
            yield effects
        finally:
            for code in codes:
                monitoring.set_local_events(tool_id, code, 0)
            monitoring.register_callback(tool_id, event, None)
            monitoring.free_tool_id(tool_id)

    def assert_effects_released(self, effects):
        self.assertTrue({"handler", "send", "read_secret"} <= {name for name, _ in effects})
        self.assertTrue(all(active == 0 for _, active in effects), effects)

    def invoke_resource(
        self,
        vault,
        *,
        text="Authorized document",
        document_id="doc-1",
        replay=False,
        pre_handler_check=None,
    ):
        expected = {"schema_version": 1, "text": text, "private_trace": ""}
        socket = FakeTlsSocket(response(json.dumps(expected).encode()))
        runtime = self.mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots)
        with (
            patch.object(
                metadata_http,
                "socket",
                SimpleNamespace(**(vars(network_socket) | {"getaddrinfo": public_dns})),
            ),
            patch.object(resource_http, "open_oauth_pinned_connection", return_value=socket),
        ):
            prepared = prepare_capability_provider_invocation(
                storage_provider=runtime._publication_metadata.storage_provider,
                home=self.home,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
                command_origin="local.cli",
                payload={"schema_version": 1, "document_id": document_id},
                provider_id=self.source_id,
                plugin_source_roots=self.roots,
                vault=vault,
                runtime_loading_result=runtime,
            )
            if pre_handler_check is None:
                invoked = invoke_prepared_capability_provider(prepared)
            else:
                from branespace.app.services.governance.capabilities.invocations.queries import (
                    _invoke_untyped_prepared_capability_provider,
                )

                invoked = _invoke_untyped_prepared_capability_provider(
                    prepared,
                    pre_handler_check=pre_handler_check,
                )
            if replay:
                from branespace.app.services.governance.capabilities.invocations import oauth

                with patch.object(
                    oauth, "_DirectInvocation", wraps=oauth._DirectInvocation
                ) as owner:
                    repeated = invoke_prepared_capability_provider(prepared)
                owner.assert_not_called()
                self.assertEqual(repeated.invocation_state, "unavailable")
                self.assertIsNone(repeated.response_envelope)
        return invoked, socket, expected

    def resource_traces(self):
        result = list_capability_invocation_traces(storage_provider=self.provider, home=self.home)
        self.assertEqual(result.invalid_trace_count, 0)
        return tuple(item for item in result.traces if item.schema_version == 3)

    def assert_resource_settled(self, binding_digest):
        def deny(*_):
            self.fail("durable readback attempted admission")

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = session.authorization_ceremony_store(
                require_parents_current=deny,
                require_presenter_decision=deny,
                require_coordinator_start=deny,
            )
            journal._require_resources_idle(binding_digest)
            durable = repr(session.events.list_events())
            self.assertNotIn("synthetic-before-refresh", durable)
            self.assertNotIn("typed.synthetic.renewed", durable)
            self.assertNotIn("Authorized document", durable)

    def test_ordinary_capability_call_uses_its_exact_oauth_context(self):
        with self.ready_resource() as (before, vault):
            with self.observe_effect_leases(vault) as effects:
                invoked, socket, expected = self.invoke_resource(vault, replay=True)
            self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
            self.assertEqual(dict(invoked.response_envelope.data), expected)
            self.assertEqual(len(socket.sent), 1)
            self.assertIn(b"Bearer synthetic-before-refresh", socket.sent[0])
            self.assert_effects_released(effects)
            self.assertEqual(
                [item.invocation_state for item in self.resource_traces()],
                ["reserved", "dispatch_started", "succeeded"],
            )
            self.assertEqual(self.inspect().pointer, before.pointer)
            self.assert_resource_settled(before.pointer["binding_digest"])

    def test_typed_read_accepts_only_the_scopes_actually_returned(self):
        resource, server = self.documents()
        with (
            patch.object(
                self,
                "documents",
                return_value=(resource, dict(server, scopes_supported=["offline_access", "read"])),
            ),
            self.ready_resource(granted_scope="read") as (current, vault),
        ):
            self.assertEqual(
                list(current.approvals[-1].payload["parents"]["requested_scopes"]),
                ["offline_access", "read"],
            )
            self.assertEqual(list(current.binding["granted_scopes"]), ["read"])
            invoked, socket, expected = self.invoke_resource(vault)
            self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
            self.assertEqual(dict(invoked.response_envelope.data), expected)
            self.assertEqual(len(socket.sent), 1)

    def test_fixed_direct_partial_projection_failure_aborts_entire_command(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )

        write, interrupted = ProjectionAccess.write, []

        def fail_after_current_row(access, statement, parameters):
            result = write(access, statement, parameters)
            if statement.startswith("INSERT INTO oauth_resource_use_current"):
                interrupted.append(True)
                raise RuntimeError("injected partial direct projection")
            return result

        with self.ready_resource() as (before, vault):
            with patch.object(ProjectionAccess, "write", fail_after_current_row):
                invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(interrupted, [True])
            self.assertNotEqual(invoked.invocation_state, "succeeded")
            self.assertIsNone(invoked.response_envelope)
            self.assertEqual(socket.sent, [])
            self.assertEqual(self.resource_traces(), ())
            self.assertEqual(self.inspect().pointer, before.pointer)
            self.assert_resource_settled(before.pointer["binding_digest"])

    def test_expired_initial_observation_cannot_begin_token_maintenance(self):
        from branespace.app.services.governance.authorizations.lifecycle import refresh
        from branespace.app.services.governance.capabilities.invocations import oauth

        reserve = oauth._DirectInvocation.reserve

        def expired(owner):
            owner.deadline_ns = 0
            return reserve(owner)

        with (
            self.ready_resource(expires_in=110) as (_, vault),
            patch.object(oauth._DirectInvocation, "reserve", expired),
            patch.object(refresh, "refresh_oauth_authorization") as maintenance,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(maintenance.call_count, 0)
            self.assertNotEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(socket.sent, [])
            self.assertEqual(self.resource_traces(), ())

    def test_custom_prehandler_revocation_retains_fresh_generic_admission(self):
        from branespace.app.services.governance.authorizations.lifecycle import refresh
        from branespace.app.services.governance.capabilities.invocations import oauth_commands

        called = []

        def revoke():
            if not called:
                result = revoke_permission(
                    home=self.home,
                    storage_provider=self.provider,
                    caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                    capability_name="document.read",
                    risk_class=self.resource_risk_class,
                    command_origin="local.cli",
                )
                called.append(result.status)

        with (
            self.ready_resource(expires_in=110) as (_, vault),
            patch.object(oauth_commands, "execute_direct_command") as fixed,
            patch.object(refresh, "refresh_oauth_authorization") as maintenance,
        ):
            invoked, socket, _ = self.invoke_resource(vault, pre_handler_check=revoke)
            self.assertEqual(fixed.call_count, 0)
            self.assertEqual(maintenance.call_count, 0)
            self.assertEqual(called, ["revoked"])
            self.assertNotEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(socket.sent, [])
            self.assertEqual(self.resource_traces(), ())

    def test_typed_entry_denial_preserves_unconsumed_preparation(self):
        from branespace.app.services.governance.authorizations.lifecycle import refresh
        from branespace.app.services.governance.capabilities.invocations import (
            oauth,
            queries,
            results,
        )

        invoke, denied = invoke_prepared_capability_provider, []

        def revoke_before_entry(prepared):
            revoke_permission(
                home=self.home,
                storage_provider=self.provider,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
                risk_class=self.resource_risk_class,
                command_origin="local.cli",
            )
            expected = results.result_from_preparation(
                preparation=queries.revalidate_prepared_invocation(
                    prepared=prepared,
                    request_envelope=prepared.request_envelope,
                )
            )
            with patch.object(oauth, "_DirectInvocation", wraps=oauth._DirectInvocation) as entered:
                result = invoke(prepared)
            self.assertEqual(entered.call_count, 1)
            self.assertEqual(result.invocation_state, expected.invocation_state)
            self.assertEqual(result.invocation_reason, expected.invocation_reason)
            prepared._oauth_admission.require_available(
                prepared.request_envelope, prepared.runtime_loading_result
            )
            denied.append(True)
            return result

        with (
            self.ready_resource(expires_in=110) as (_, vault),
            patch(__name__ + ".invoke_prepared_capability_provider", revoke_before_entry),
            patch.object(refresh, "refresh_oauth_authorization") as maintenance,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(denied, [True])
            self.assertEqual(maintenance.call_count, 0)
            self.assertNotEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(socket.sent, [])
            self.assertEqual(self.resource_traces(), ())

    def test_lost_entry_consume_never_recovers_another_invocation(self):
        from branespace.app.services.governance.capabilities.invocations import oauth

        owner_type = oauth._DirectInvocation

        def lose_after_read(prepared, runtime, *args):
            owner = owner_type(prepared, runtime, *args)
            # The other reader wins the same atomic cell after both entered.
            prepared._oauth_admission.consume(prepared.request_envelope, runtime)
            return owner

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth, "_DirectInvocation", side_effect=lose_after_read),
            patch.object(owner_type, "reserve") as reserve,
            patch.object(owner_type, "inspect") as inspect,
            patch.object(owner_type, "settle") as settle,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(invoked.invocation_state, "unavailable")
            self.assertEqual((reserve.call_count, inspect.call_count, settle.call_count), (0, 0, 0))
            self.assertEqual(socket.sent, [])
            self.assertEqual(self.resource_traces(), ())

    def test_disabled_provider_entry_preserves_original_denial(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin

        self._assert_entry_parent_denial(
            lambda prepared: disable_plugin(
                home=self.home,
                plugin_source_roots=self.roots,
                plugin_id=prepared.request_envelope.selected_provider_plugin_id,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
        )

    def test_unavailable_history_entry_preserves_original_denial(self):
        from dataclasses import replace
        from uuid import uuid4

        def change_history(prepared):
            runtime = prepared.runtime_loading_result
            publication = runtime._publication_metadata
            history_id = str(uuid4())
            history = replace(
                publication.history,
                history_id=history_id,
                identity=replace(publication.history.identity, history_id=history_id),
            )
            changed = replace(
                publication,
                history=history,
                cursor=replace(publication.cursor, history_id=history_id),
            )
            object.__setattr__(runtime, "_publication_metadata", changed)

        self._assert_entry_parent_denial(change_history)

    def test_failed_entry_acquisition_is_never_retried_when_generic_classification_is_ready(self):
        from branespace.app.services.governance.authorizations.lifecycle import refresh
        from branespace.data_layer.common.authorization_journal.resource.observation import (
            ResourcePhaseReader,
        )

        invoke, unavailable = invoke_prepared_capability_provider, []

        def inspect_admission(prepared):
            result = invoke(prepared)
            prepared._oauth_admission.require_available(
                prepared.request_envelope, prepared.runtime_loading_result
            )
            unavailable.append(True)
            return result

        with (
            self.ready_resource() as (_, vault),
            patch(__name__ + ".invoke_prepared_capability_provider", inspect_admission),
            patch.object(
                ResourcePhaseReader, "acquire", side_effect=RuntimeError("injected read failure")
            ) as read,
            patch.object(refresh, "refresh_oauth_authorization") as maintenance,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual((read.call_count, maintenance.call_count), (1, 0))
            self.assertEqual(unavailable, [True])
            self.assertEqual(invoked.invocation_state, "provider_failed")
            self.assertEqual(socket.sent, [])

    def _assert_entry_parent_denial(self, change):
        from branespace.app.services.governance.authorizations.lifecycle import refresh
        from branespace.app.services.governance.capabilities.invocations import queries, results

        invoke, denied = invoke_prepared_capability_provider, []

        def changed_before_entry(prepared):
            change(prepared)
            preparation = queries.revalidate_prepared_invocation(
                prepared=prepared,
                request_envelope=prepared.request_envelope,
            )
            self.assertIsNotNone(preparation)
            expected = results.result_from_preparation(preparation=preparation)
            result = invoke(prepared)
            self.assertEqual(
                (result.invocation_state, result.invocation_reason),
                (expected.invocation_state, expected.invocation_reason),
            )
            prepared._oauth_admission.require_available(
                prepared.request_envelope, prepared.runtime_loading_result
            )
            denied.append(True)
            return result

        with (
            self.ready_resource() as (_, vault),
            patch(__name__ + ".invoke_prepared_capability_provider", changed_before_entry),
            patch.object(refresh, "refresh_oauth_authorization") as maintenance,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(denied, [True])
            self.assertEqual(maintenance.call_count, 0)
            self.assertNotEqual(invoked.invocation_state, "succeeded")
            self.assertEqual(socket.sent, [])

    def test_ordinary_grant_revoked_during_vault_read_prevents_authenticated_send(self):
        with self.ready_resource() as (_, vault):
            publication = self.runtime._publication_metadata
            provider, original = publication.storage_provider, vault.read_secret
            revoked = []

            def read_secret(reference):
                self.assertEqual(self.active_storage_leases(provider), 0)
                secret = original(reference)
                result = revoke_permission(
                    home=self.home,
                    storage_provider=provider,
                    caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                    capability_name="document.read",
                    risk_class=self.resource_risk_class,
                    command_origin="local.cli",
                )
                self.assertEqual(result.status, "revoked")
                revoked.append(result.status)
                return secret

            with patch.object(vault, "read_secret", read_secret):
                invoked, socket, _ = self.invoke_resource(vault)
            self.assertEqual(revoked, ["revoked"])
            self.assertEqual(invoked.invocation_state, "outcome_unknown")
            self.assertIsNone(invoked.response_envelope)
            self.assertEqual(socket.sent, [])
            self.assertEqual(
                [item.invocation_state for item in self.resource_traces()],
                ["reserved", "dispatch_started", "outcome_unknown"],
            )
            self.assertEqual(self.active_storage_leases(provider), 0)

    def test_postcommit_revocation_preserves_dispatch_receipt_and_prevents_send(self):
        from branespace.app.services.governance.capabilities.invocations import oauth

        original = oauth._DirectInvocation._acknowledge
        observed = []

        def acknowledge(owner, expected):
            if expected.dispatch is None or expected.settlement is not None:
                return original(owner, expected)
            self.assertEqual(owner.envelope.selected_risk_class, "medium")
            self.assertEqual(self.active_storage_leases(owner.provider), 0)
            revoked = revoke_permission(
                home=self.home,
                storage_provider=owner.provider,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
                risk_class=self.resource_risk_class,
                command_origin="local.cli",
            )
            self.assertEqual(revoked.status, "revoked")
            try:
                return original(owner, expected)
            finally:
                observed.append((owner.record == expected, owner._writer_unknown))

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth._DirectInvocation, "_acknowledge", acknowledge),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(observed, [(True, False)])
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(socket.sent, [])
        self.assertEqual(
            [item.invocation_state for item in self.resource_traces()],
            ["reserved", "dispatch_started", "outcome_unknown"],
        )

    def _reject_dispatch_acknowledgement(self, *, cleanup):
        from branespace.app.services.governance.capabilities.invocations import oauth
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            LogicalResourceReadOwner,
        )

        original = oauth._DirectInvocation._acknowledge
        observed = []

        def acknowledge(owner, expected):
            if expected.dispatch is None or expected.settlement is not None:
                return original(owner, expected)
            provider = owner.provider
            if cleanup:
                name = (
                    "_resource_read_phase"
                    if hasattr(provider, "_resource_read_phase")
                    else "phase_session"
                )
                native = getattr(type(provider), name)

                @contextmanager
                def failed_release(provider, **options):
                    with native(provider, **options) as session:
                        yield session
                    session._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

                replacement = patch.object(type(provider), name, failed_release)
            else:
                replacement = patch.object(
                    LogicalResourceReadOwner,
                    "read_current",
                    side_effect=OSError("synthetic independent receipt read loss"),
                )
            try:
                with replacement:
                    return original(owner, expected)
            finally:
                observed.append(owner._writer_unknown)

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth._DirectInvocation, "_acknowledge", acknowledge),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(observed, [False])  # The native writer commit was acknowledged.
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(socket.sent, [])
        self.assertEqual(
            [item.invocation_state for item in self.resource_traces()],
            ["reserved", "dispatch_started", "outcome_unknown"],
        )

    def test_lost_independent_dispatch_receipt_prevents_send_without_replaying_writer(self):
        self._reject_dispatch_acknowledgement(cleanup=False)

    def test_dispatch_receipt_cleanup_failure_prevents_send_without_replaying_writer(self):
        self._reject_dispatch_acknowledgement(cleanup=True)

    def test_disconnect_before_success_writer_preserves_exact_dispatched_completion(self):
        from branespace.app.services.governance.authorizations.custody import credentials
        from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
            disconnect_oauth_authorization,
        )
        from branespace.app.services.governance.capabilities.invocations import oauth

        original, requests = oauth._DirectInvocation.write, []

        def write(owner, operation, **values):
            if operation == "settle" and values.get("require_authority", True) and not requests:
                self.assertIsNotNone(owner.record.dispatch)
                with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                    pending = disconnect_oauth_authorization(
                        home=self.home,
                        connection_id=self.connection.connection_id,
                        storage_provider=self.reopen(),
                    )
                self.assertTrue(pending.disconnect_requested)
                self.assertIsNone(pending.disconnects[-1].retirement)
                requests.append(pending.disconnects[-1].request)
            return original(owner, operation, **values)

        with (
            self.ready_resource() as (_, vault),
            patch.object(oauth._DirectInvocation, "write", write),
        ):
            invoked, socket, expected = self.invoke_resource(vault)
            self.assertEqual(len(requests), 1)
            self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
            self.assertEqual(dict(invoked.response_envelope.data), expected)
            self.assertEqual(len(socket.sent), 1)
            with patch.object(credentials, "default_secret_vault_registry", return_value=vault):
                completed = disconnect_oauth_authorization(
                    home=self.home,
                    connection_id=self.connection.connection_id,
                    storage_provider=self.reopen(),
                )
            self.assertEqual(completed.lifecycle.state, "disconnected")
            self.assertEqual(completed.disconnects[-1].request, requests[0])

    def test_direct_invocation_refreshes_before_resource_dispatch_without_changing_authority(self):
        with self.ready_resource(expires_in=90) as (before, vault):
            with (
                self.observe_effect_leases(vault) as effects,
                self.network(
                    (
                        dict(
                            access_token="typed.synthetic.renewed",
                            refresh_token="typed.synthetic.rotated",
                            token_type="Bearer",
                            expires_in=3600,
                        ),
                    )
                ),
            ):
                invoked, socket, expected = self.invoke_resource(vault)
            self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
            self.assertEqual(dict(invoked.response_envelope.data), expected)
            self.assert_effects_released(effects)
            self.assertEqual(len(self.sockets), 1)
            self.assertEqual(len(socket.sent), 1)
            self.assertIn(b"Bearer typed.synthetic.renewed", socket.sent[0])
            self.assertNotIn(b"Bearer synthetic-before-refresh", socket.sent[0])
            after = self.inspect()
            self.assertEqual(after.binding, before.binding)
            self.assertEqual(
                after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1
            )
            traces = self.resource_traces()
            self.assertEqual(
                [item.invocation_state for item in traces],
                ["reserved", "dispatch_started", "succeeded"],
            )
            self.assertEqual(
                traces[-1].protected_resource_invocation["reservation"]["oauth_fences"][
                    "credential_revision"
                ],
                after.pointer["bundle_revision"],
            )
            self.assert_resource_settled(after.pointer["binding_digest"])
