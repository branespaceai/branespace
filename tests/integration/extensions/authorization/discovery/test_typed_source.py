"""A real typed provider uses the shared client choice and OAuth ceremony."""

from __future__ import annotations

import json
import shutil
import sys
import unittest
from contextlib import closing, contextmanager
from dataclasses import asdict
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.options import (
    FunctionToolOptionsResult,
    _option,
    _typed_bindings,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.authorizations.ceremony.callback import saved_source
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    ready_oauth_typed_authorizations,
    resolve_oauth_typed_authorization,
    resolve_oauth_typed_binding_authorization,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.connections.oauth._protocol.resource_bindings import (
    OAuthEndpointProjection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
    OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
    OAuthClientRegistrationDeclaration,
    OAuthProtectedResourceCompatibility,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    FunctionToolOptionResponse,
)
from tests.integration.extensions.runtime_agents.test_function_tool_contributions import (
    STEWARD,
    declaration,
    manifest_data,
    provider_declarations,
)
from tests.support.substrate.home import sqlite_storage_provider

from . import test_plugin_source as mcp_fixture
from .test_discovery_attempt import OAuthDiscoveryScenario


class TypedOAuthSourceTests(OAuthDiscoveryScenario, unittest.TestCase):
    consumer_class = "typed_capability"
    selected = mcp_fixture.PluginMcpOAuthTests.selected
    resolve = mcp_fixture.PluginMcpOAuthTests.resolve
    open_attempt = mcp_fixture.PluginMcpOAuthTests.open_attempt

    @classmethod
    def setUpClass(cls):
        mcp_fixture.PluginMcpOAuthTests.setUpClass.__func__(cls)
        cls.runtime.close()
        root = cls.roots[0]
        steward = root / "typed-oauth-steward"
        steward.mkdir()
        typed_declaration = declaration()
        typed_declaration["policy"]["data_egress_floor"] = "external_provider"
        (steward / "plugin.json").write_text(json.dumps(manifest_data(STEWARD, steward=True)))
        (steward / "runtime.py").write_text(
            "from branespace.plugin_api.runtime.agent_tool_contributions_v1 "
            "import AgentToolContractFamily\n"
            "def register(context):\n"
            "    context.declare_agent_tool_contract(family="
            f"AgentToolContractFamily.from_declaration({typed_declaration!r}, "
            f"steward_plugin_id={STEWARD!r}))\n"
        )
        source = root / "integration.mcp"
        path = source / "plugin.json"
        data = json.loads(path.read_text())
        data["version"] = "0.1.2"
        family, policy, projection = provider_declarations()
        family = AgentToolContractFamily.from_declaration(
            typed_declaration, steward_plugin_id=STEWARD
        )
        policy.update(
            data_egress_floor="external_provider", contract_policy_digest=family.policy.digest
        )
        projection["agent_tool_contract_policy_digest"] = family.policy.digest
        data["capabilities"]["provides"].extend(
            manifest_data(data["id"])["capabilities"]["provides"]
        )
        data["capabilities"]["requires"].append("document.read")
        fields = data["connection_authorization_declarations"][0]
        fields["release_coordinate"] = data["version"]
        registration = OAuthClientRegistrationDeclaration(fields)
        provider_id = data["id"] + ".typed_read"
        descriptor = OAuthProtectedResourceCompatibility(
            {
                "schema_id": OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
                "schema_version": 1,
                "compatibility_id": data["id"] + ".typed_resource",
                "provider_id": provider_id,
                "capability_name": "document.read",
                "contract_steward_plugin_id": STEWARD,
                "contract_id": "document.read.v1",
                "contract_digest": family.policy.payload["contract_digest"],
                **{
                    name: fields[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "endpoint_setting_field",
                    )
                },
                "client_registration_declaration_id": fields["declaration_id"],
                "client_registration_declaration_digest": registration.digest,
                "context_protocol_digest": OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
                "network_policy_digest": OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
            }
        )
        policy.update(provider_id=provider_id, provider_plugin_id=data["id"])
        projection.update(provider_id=provider_id, projection_id=provider_id + ".read")
        runtime_path = source / "branespace_mcp_sources.py"
        # Retain the original metadata adapter, replacing the fixture's remote-source addition.
        original = runtime_path.read_text().split("\n_base_register = register\n")[0]
        runtime_path.write_text(
            original
            + (
                "\nfrom branespace.plugin_api.contracts.connection_authorization_oauth_v1 "
                "import OAuthProtectedResourceCompatibility\n"
                "from branespace.plugin_api.contracts.connection_authorization_oauth_v1 "
                "import protected_resource_request_commitment\n"
                "from branespace.plugin_api.runtime.connection_authorization_v1 "
                "import send_protected_resource_request\n"
                "import json\n"
                "def typed_read(request, context):\n"
                "    plan = dict(method='GET', target=context.endpoint_projection.payload['endpoint'], "
                "headers={'accept': 'application/json'}, body=b'')\n"
                "    address = context.mark_protected_resource_dispatch_started("
                "plan['target'], protected_resource_request_commitment(**plan))\n"
                "    status, body = send_protected_resource_request(address, **plan)\n"
                "    if request.payload['document_id'] != 'missing_admission':\n"
                "        context.admit_protected_response(body)\n"
                "    value = json.loads(body)\n"
                "    if request.payload['document_id'] == 'reverse':\n"
                "        value['text'] = value['text'][::-1]\n"
                "    return value\n"
                "_register_metadata = register\n"
                "def register(context):\n"
                "    _register_metadata(context)\n"
                f"    context.provide_capability(provider_id={provider_id!r}, "
                "capability_name='document.read', risk_class='low', handler=typed_read)\n"
                f"    context.declare_provider_contract(provider_id={provider_id!r}, "
                f"steward_plugin_id={STEWARD!r}, contract_id='document.read.v1', "
                f"contract_digest={family.policy.payload['contract_digest']!r})\n"
                f"    context.declare_agent_tool_policy(declaration={policy!r})\n"
                f"    context.declare_agent_tool_projection(declaration={projection!r})\n"
                "    context.declare_oauth_protected_resource_compatibility(descriptor="
                f"OAuthProtectedResourceCompatibility({dict(descriptor.payload)!r}))\n"
            )
        )
        path.write_text(json.dumps(data))
        for plugin_id in (STEWARD, data["id"]):
            args = dict(
                home=cls.home,
                plugin_source_roots=cls.roots,
                plugin_id=plugin_id,
                command_origin="local.cli",
            )
            install_plugin(**args)
            enable_plugin(**args)
            if not activate_plugin(**args).activated:
                raise AssertionError("typed OAuth fixture activation failed")
        cls.runtime = load_plugin_runtime_providers(home=cls.home, plugin_source_roots=cls.roots)
        cls.addClassCleanup(cls.runtime.close)
        if len(cls.runtime.authorization_resources) != 1:
            raise AssertionError(cls.runtime.plugin_results)
        cls.source_id, cls.family = provider_id, family
        shutil.copyfile(database_path(cls.home), cls.template)

    def prepare_resource_call(self, *, expires_in=3600, allow_refresh=False):
        from branespace.app.services.governance.connections import set_global_default_connection
        from branespace.app.services.governance.permissions.commands import grant_permission

        result, vault = self._exchange_case(
            {
                "access_token": "typed.synthetic.access",
                "token_type": "Bearer",
                "expires_in": expires_in,
            }
            | ({"refresh_token": "typed.synthetic.refresh"} if allow_refresh else {}),
            allow_refresh=allow_refresh,
        )
        self.assertEqual(result.lifecycle.state, "ready")
        plugin_id = self.source_id.rsplit(".", 1)[0]
        grant_permission(
            home=self.home,
            caller_plugin_id=plugin_id,
            capability_name="document.read",
            risk_class="low",
            command_origin="local.cli",
        )
        set_global_default_connection(
            storage_provider=self.runtime._publication_metadata.storage_provider,
            home=self.home,
            connection_type_id=self.connection.connection_type_id,
            connection_id=self.connection.connection_id,
            command_origin="local.cli",
        )
        self.resource_binding_digest = result.pointer["binding_digest"]
        return vault

    def test_direct_invocation_refreshes_before_resource_dispatch_without_changing_authority(self):
        vault = self.prepare_resource_call(expires_in=90, allow_refresh=True)
        before = self.inspect()
        with (
            self.observe_effect_leases(vault) as effects,
            self.network(
                (
                    {
                        "access_token": "typed.synthetic.renewed",
                        "refresh_token": "typed.synthetic.rotated",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assert_effects_released(effects)
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(len(socket.sent), 1)
        self.assertIn(b"Bearer typed.synthetic.renewed", socket.sent[0])
        after = self.inspect()
        self.assertEqual(after.binding, before.binding)
        self.assertEqual(after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1)
        trace = self.resource_traces()[-1]
        self.assertEqual(
            trace.protected_resource_invocation["reservation"]["oauth_fences"][
                "credential_revision"
            ],
            after.pointer["bundle_revision"],
        )

    @contextmanager
    def observe_effect_leases(self, vault):
        from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket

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
            effects.append((codes[code], provider.connection_owner.state().active))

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
        self, vault, *, text="Authorized document", document_id="doc-1", replay=False
    ):
        from branespace.app.runtime.oauth import resource_http as oauth_resource_http
        from branespace.app.services.governance.capabilities.invocations import (
            invoke_prepared_capability_provider,
            prepare_capability_provider_invocation,
        )
        from tests.support.extensions.mcp_gateway import public_dns
        from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

        expected = {"schema_version": 1, "text": text, "private_trace": ""}
        socket = FakeTlsSocket(response(json.dumps(expected).encode()))
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(oauth_resource_http, "open_oauth_pinned_connection", return_value=socket),
        ):
            publication = self.commands._mounted.loading_result_for_host(
                app_home=self.home,
                source_roots=self.roots,
            )._publication_metadata
            prepared = prepare_capability_provider_invocation(
                storage_provider=publication.storage_provider,
                home=self.home,
                caller_plugin_id=self.source_id.rsplit(".", 1)[0],
                capability_name="document.read",
                command_origin="local.cli",
                payload={"schema_version": 1, "document_id": document_id},
                provider_id=self.source_id,
                plugin_source_roots=self.roots,
                vault=vault,
                runtime_loading_result=self.commands._mounted.loading_result_for_host(
                    app_home=self.home,
                    source_roots=self.roots,
                ),
            )
            invoked = invoke_prepared_capability_provider(prepared)
            if replay:
                from branespace.app.services.governance.capabilities.invocations import oauth

                with patch.object(
                    oauth, "_DirectInvocation", wraps=oauth._DirectInvocation
                ) as constructor:
                    repeated = invoke_prepared_capability_provider(prepared)
                constructor.assert_not_called()
                self.assertEqual(repeated.invocation_state, "unavailable")
                self.assertIsNone(repeated.response_envelope)
        return invoked, socket, expected

    def resource_traces(self):
        from branespace.app.services.governance.capabilities.invocation_traces import (
            list_capability_invocation_traces,
        )

        result = list_capability_invocation_traces(
            storage_provider=self.runtime._publication_metadata.storage_provider, home=self.home
        )
        self.assertEqual(result.invalid_trace_count, 0)
        return tuple(item for item in result.traces if item.schema_version == 3)

    def test_ordinary_capability_call_uses_its_exact_oauth_context(self):
        from branespace.app.server.features.governance.capabilities.composition import (
            capability_invocation_trace_projection_from_entry,
        )
        from branespace.app.services.governance.capabilities.invocation_traces.commands import (
            trace_capability_provider_invocation_result,
        )
        from branespace.surfaces.http.features.governance.capabilities.schemas import (
            capability_invocation_trace_response_from_projection,
        )

        vault = self.prepare_resource_call()
        with self.observe_effect_leases(vault) as effects:
            invoked, socket, expected = self.invoke_resource(vault, replay=True)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assert_effects_released(effects)
        self.assertEqual(dict(invoked.response_envelope.data), expected)
        self.assertEqual(len(socket.sent), 1)
        traces = self.resource_traces()
        self.assertEqual(
            [item.invocation_state for item in traces],
            ["reserved", "dispatch_started", "succeeded"],
        )
        traced = trace_capability_provider_invocation_result(invoked)
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(traced.trace_event_id, traces[-1].event_id)
        self.assertEqual(self.resource_traces(), traces)
        shown = capability_invocation_trace_response_from_projection(
            capability_invocation_trace_projection_from_entry(traces[-1])
        )
        self.assertEqual(shown.schema_version, 3)
        self.assertNotIn("typed.synthetic.access", shown.model_dump_json())
        self.assertNotIn("Authorized document", shown.model_dump_json())

    def test_supplied_permissions_belong_to_the_exact_live_read_phase(self):
        from concurrent.futures import ThreadPoolExecutor
        from dataclasses import replace

        from branespace.app.services.governance.capabilities.admissions.observations import (
            PermissionAdmissionObservation,
        )
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            ResourceReadObservation,
        )
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError
        from branespace.kernel.services.permissions.broker import PermissionBroker

        vault = self.prepare_resource_call()
        captured, decisions = [], []
        original = PermissionAdmissionObservation.from_resource_observation
        decide = PermissionBroker.decide_for_provider

        def capture(**values):
            observation = original(**values)
            if type(values["facts"]) is not ResourceReadObservation:
                return observation
            use = {key: value for key, value in values.items() if key not in ("facts", "_borrow")}
            if not captured:
                self.assertIs(observation.require_grants(**use), values["facts"].permissions)
                for changed in (
                    dict(provider=object()),
                    dict(home=use["home"] / "foreign"),
                    dict(runtime=replace(use["runtime"])),
                    dict(caller_plugin_id="example.foreign"),
                    dict(capability_name="example.foreign"),
                ):
                    with (
                        self.subTest(fields=tuple(changed)),
                        self.assertRaises(PermissionGrantReadError),
                    ):
                        observation.require_grants(**(use | changed))
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(observation.require_grants, **use)
                    with self.assertRaises(PermissionGrantReadError):
                        future.result(timeout=1)
            captured.append((observation, use))
            return observation

        def current_policy(broker, request, provider):
            result = decide(broker, request, provider)
            if captured and request.capability_name == "document.read":
                decisions.append(result)
            return result

        with (
            patch.object(
                PermissionAdmissionObservation, "from_resource_observation", side_effect=capture
            ),
            patch.object(PermissionBroker, "decide_for_provider", current_policy),
            self.observe_effect_leases(vault) as effects,
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(invoked.invocation_state, "succeeded", invoked.invocation_reason)
        self.assertTrue(captured)
        self.assertTrue(decisions)
        self.assertTrue(all(item.allowed for item in decisions))
        self.assertEqual(len(socket.sent), 1)
        self.assert_effects_released(effects)
        for observation, use in captured:
            with self.assertRaises(PermissionGrantReadError):
                observation.require_grants(**use)

    def test_permission_wrapper_cannot_reset_witness_after_a_denied_mutation_attempt(self):
        import sqlite3

        from branespace.app.services.governance.capabilities.admissions.observations import (
            PermissionAdmissionObservation,
        )
        from branespace.app.services.governance.capabilities.invocations.oauth import (
            _DirectInvocation,
        )
        from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

        vault = self.prepare_resource_call()
        attempted = []
        original = PermissionAdmissionObservation.from_current_facts

        def mutate_before_capture(**values):
            connection = values["phase"].session._connection
            # The real native guard rejects this before any write. Catching
            # that error must not let a newly built wrapper reset the witness.
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("PRAGMA query_only=OFF").close()
            attempted.append(True)
            with self.assertRaises(PermissionGrantReadError):
                original(**values)
            raise PermissionGrantReadError("Current permission facts are unavailable.")

        # Only the generic live phase lends a native session to this wrapper.
        # The default closed read is exercised by the adjacent lifetime test.
        with (
            patch.object(
                _DirectInvocation, "_resource_phase", _DirectInvocation._generic_resource_phase
            ),
            patch.object(
                PermissionAdmissionObservation,
                "from_current_facts",
                side_effect=mutate_before_capture,
            ),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertEqual(attempted, [True])
        self.assertEqual(invoked.invocation_state, "provider_failed")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(socket.sent, [])

    def assert_reflection_blocked(self, *, normalized):
        vault = self.prepare_resource_call()
        token = "typed.synthetic.access"
        invoked, socket, _ = self.invoke_resource(
            vault,
            text=token[::-1] if normalized else token,
            document_id="reverse" if normalized else "doc-1",
        )
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(len(socket.sent), 1)
        trace = self.resource_traces()[-1]
        self.assertEqual(
            trace.protected_resource_invocation["settlement"]["diagnostic_code"],
            "credential_reflection_blocked",
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            resolve_oauth_typed_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                provider_id=self.source_id,
                connection_id=self.connection.connection_id,
            )

    def test_direct_raw_reflection_invalidates_the_recipient_without_disclosure(self):
        self.assert_reflection_blocked(normalized=False)

    def test_warm_ceremony_decode_still_rejects_changed_raw_graph_without_new_event(self):
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            LogicalResourceReadOwner,
        )
        from branespace.data_layer.common.authorization_journal.resource.observation import (
            ResourcePhaseReader,
        )

        vault = self.prepare_resource_call()
        runtime = self.commands._mounted.loading_result_for_host(
            app_home=self.home, source_roots=self.roots
        )
        provider = runtime._publication_metadata.storage_provider
        authorization_id = self.inspect().authorization_id
        original_current = LogicalResourceReadOwner.read_current
        original_decode = ResourcePhaseReader._ceremony
        changed, decodes = False, []

        def count_cold(observed, rows, events, graph, access, closure):
            if closure is not None:
                return original_decode(observed, rows, events, graph, access, closure)
            try:
                result = original_decode(observed, rows, events, graph, access, closure)
            except AuthorizationCeremonyUnavailable:
                decodes.append("rejected")
                raise
            decodes.append("validated")
            return result

        def current(owner, request):
            nonlocal changed
            result = original_current(owner, request)
            if not changed:
                self.assertIsNone(result.invocation)
                # Deliberately corrupt a mutable graph projection through a
                # separate real writer. The canonical head stays unchanged.
                with (
                    provider.session(readonly=False) as storage,
                    storage.transactions.transaction(),
                ):
                    before = storage._connection.execute(
                        "SELECT MAX(sequence) FROM events"
                    ).fetchone()[0]
                    cursor = storage._connection.execute(
                        "UPDATE branes SET brane_type=? WHERE id=?",
                        ("fixture.invalid.authorization", authorization_id),
                    )
                    self.assertEqual(cursor.rowcount, 1)
                    cursor.close()
                    after = storage._connection.execute(
                        "SELECT MAX(sequence) FROM events"
                    ).fetchone()[0]
                    self.assertEqual(after, before)
                changed = True
                decodes.append("graph changed")
            return result

        with (
            patch.object(ResourcePhaseReader, "_ceremony", staticmethod(count_cold)),
            patch.object(LogicalResourceReadOwner, "read_current", current),
        ):
            invoked, socket, _ = self.invoke_resource(vault)
        self.assertTrue(changed)
        self.assertEqual(invoked.invocation_state, "provider_failed")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(len(socket.sent), 0)
        self.assertEqual(decodes, ["validated", "graph changed", "rejected"])

    def test_direct_normalized_reflection_invalidates_the_recipient_without_disclosure(self):
        self.assert_reflection_blocked(normalized=True)

    def test_direct_missing_raw_admission_preserves_unknown_and_credential_use(self):
        from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
            require_no_active_resource_uses,
        )

        invoked, _, _ = self.invoke_resource(
            self.prepare_resource_call(), document_id="missing_admission"
        )
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        with closing(connect_existing_database(database_path(self.home))) as db:
            for replacement in (False, True):
                with self.assertRaises(ValueError):
                    require_no_active_resource_uses(
                        db,
                        SQLiteUnitOfWork(db),
                        self.resource_binding_digest,
                        replacement=replacement,
                    )

    @contextmanager
    def fail_direct_dispatch_writer(self, error, *, before_commit=False):
        from branespace.data_layer.common.authorization_journal.resource.closed import (
            LogicalResourceReadOwner,
        )
        from branespace.data_layer.sqlite.transactions.fixed_refresh import _FixedRefreshUnitOfWork
        from branespace.kernel.services.connections.oauth._authorization.direct_commands import (
            DispatchDirectResource,
        )

        execute = LogicalResourceReadOwner.execute_command
        transaction = _FixedRefreshUnitOfWork.transaction
        injected = []

        def fail_dispatch(owner, command, *, environment):
            if type(command) is not DispatchDirectResource:
                return execute(owner, command, environment=environment)

            if before_commit:

                @contextmanager
                def roll_back(unit):
                    with transaction(unit) as scope:
                        yield scope
                        # The native journal has appended and checked its marker.
                        # Exiting here rolls back the complete transaction.
                        injected.append(environment.invocation_id)
                        raise error

                with patch.object(_FixedRefreshUnitOfWork, "transaction", roll_back):
                    return execute(owner, command, environment=environment)

            committed = execute(owner, command, environment=environment)
            self.assertIsNotNone(committed.dispatch)
            self.assertIsNone(committed.settlement)
            injected.append(environment.invocation_id)
            raise error

        with patch.object(LogicalResourceReadOwner, "execute_command", fail_dispatch):
            yield injected

    def test_direct_lost_dispatch_acknowledgement_releases_no_credential_or_request(self):
        vault = self.prepare_resource_call()
        for before_commit in (True, False):
            with self.subTest(before_commit=before_commit):
                before = len(self.resource_traces())
                with (
                    self.fail_direct_dispatch_writer(
                        OSError("synthetic acknowledgement loss"), before_commit=before_commit
                    ) as injected,
                    patch.object(
                        vault,
                        "read_secret",
                        side_effect=AssertionError("credential read before acknowledged marker"),
                    ) as secret,
                ):
                    invoked, socket, _ = self.invoke_resource(vault, replay=True)
                secret.assert_not_called()
                self.assertEqual(len(injected), 1)
                state = "provider_failed" if before_commit else "outcome_unknown"
                self.assertEqual(invoked.invocation_state, state)
                self.assertIsNone(invoked.response_envelope)
                self.assertEqual(socket.sent, [])
                self.assertEqual(
                    [trace.invocation_state for trace in self.resource_traces()[before:]],
                    ["reserved", state]
                    if before_commit
                    else ["reserved", "dispatch_started", state],
                )

    def test_direct_unknown_writer_is_retired_without_settlement_or_dispatch(self):
        from branespace.app.services.governance.capabilities.invocations import oauth
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        vault = self.prepare_resource_call()
        original = oauth._DirectInvocation
        write = original.write
        owners, writes = [], []

        def record_write(owner, operation, **values):
            writes.append(operation)
            return write(owner, operation, **values)

        def create(*args, **kwargs):
            owner = original(*args, **kwargs)
            owners.append(owner)
            return owner

        with (
            patch.object(oauth, "_DirectInvocation", side_effect=create),
            patch.object(original, "write", record_write),
            self.fail_direct_dispatch_writer(
                TransactionCommitOutcomeUnknownError("synthetic writer acknowledgement loss")
            ) as injected,
            patch.object(
                vault, "read_secret", side_effect=AssertionError("unacknowledged dispatch")
            ) as secret,
        ):
            invoked, socket, _ = self.invoke_resource(vault, replay=True)
        secret.assert_not_called()
        self.assertEqual(writes, ["reserve", "mark_dispatch"])
        self.assertEqual(len(injected), 1)
        self.assertEqual(invoked.invocation_state, "outcome_unknown")
        self.assertIsNone(invoked.response_envelope)
        self.assertEqual(socket.sent, [])
        self.assertEqual(len(owners), 1)
        owner = owners[0]
        self.assertTrue(owner._writer_unknown)
        self.assertFalse(owner._open)
        self.assertFalse(owner._busy)
        self.assertEqual(owner.provider.connection_owner.state().active, 0)
        with patch.object(
            type(owner.provider),
            "phase_session",
            side_effect=AssertionError("retired owner checkout"),
        ):
            for operation in (owner.inspect, owner.require_current, lambda: owner.write("settle")):
                with self.subTest(operation=operation), self.assertRaises(ValueError):
                    operation()
        self.assertEqual(
            [trace.invocation_state for trace in self.resource_traces()],
            ["reserved", "dispatch_started"],
        )

    def test_typed_choice_is_explicit_and_bound_to_the_current_contract_and_connection(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection did DNS")):
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(self.source_id)
            _, selected = self.selected()
            inputs = self.resolve(self.source_id)
            self.assertEqual(inputs.selection, selected)
            self.assertEqual(inputs.origin.consumer_class, "typed_capability")
            self.assertIs(type(inputs.origin.endpoint_projection), OAuthEndpointProjection)
            self.assertEqual(
                selected.payload["consumer_binding"]["typed_contract_policy_digest"],
                self.family.policy.digest,
            )
            self.assertNotIn("remote_source_binding", selected.payload["consumer_binding"])
            other = self.new_connection()
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(self.source_id, connection_id=other.connection_id)
            disable_plugin(
                home=self.home,
                plugin_source_roots=self.roots,
                plugin_id=STEWARD,
                command_origin="local.cli",
            )
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(self.source_id)

    def test_typed_provider_uses_both_reviews_and_publishes_a_recoverable_authorization(self):
        options_args = dict(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
        )
        self.assertEqual(ready_oauth_typed_authorizations(**options_args), ())
        result, _ = self._exchange_case(
            {
                "access_token": "typed.synthetic.access",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        self.assertEqual(result.lifecycle.state, "ready")
        with patch("socket.getaddrinfo", side_effect=AssertionError("readiness did DNS")):
            ready = resolve_oauth_typed_authorization(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                provider_id=self.source_id,
                connection_id=self.connection.connection_id,
            )
            choices = ready_oauth_typed_authorizations(**options_args)
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0].typed_binding_commitments, ready.typed_binding_commitments)
        # Model commitment bytes are synthetic here; the live typed declaration,
        # explicit client selection, credential pointer and recipient are real.
        query = FunctionToolOptionsResult(
            str(uuid4()), "ai.fixture.model", "fixture", "model.infer.tools.v1", None, None, ()
        )
        runtime = self.commands._mounted.loading_result_for_host(
            app_home=self.home, source_roots=self.roots
        )
        digest = "sha256:" + "1" * 64
        selected = runtime._publication_metadata.storage_provider
        bindings = _typed_bindings(
            runtime, query, digest, digest, {}, choices, storage_provider=selected
        )
        self.assertEqual(len(bindings), 1)
        binding = bindings[0]
        ready.require_typed_binding(binding)
        displayed = FunctionToolOptionResponse.model_validate(
            asdict(_option(binding, None, choices[0]))
        )
        self.assertEqual(displayed.connection_id, self.connection.connection_id)
        self.assertIsNone(displayed.catalog_operation_id)
        self.assertEqual(
            _option(binding, None, choices[0]).connection_id, self.connection.connection_id
        )
        current = resolve_oauth_typed_binding_authorization(**options_args, binding=binding)
        self.assertEqual(current.typed_binding_commitments, ready.typed_binding_commitments)
        self.assertEqual(
            _typed_bindings(runtime, query, digest, digest, {}, storage_provider=selected), ()
        )
        changed = dict(binding.payload)
        changed["oauth_protected_resource_compatibility_digest"] = "sha256:" + "2" * 64
        with self.assertRaisesRegex(ValueError, "oauth_typed_binding_stale"):
            ready.require_typed_binding(SavedToolBinding(changed))
        self.assertEqual(ready.origin.consumer_class, "typed_capability")
        self.assertEqual(ready.recipient["source_binding_digest"], ready.origin.consumer_digest)
        self.assertEqual(len(self.sockets), 3)
        self.assertEqual(
            [item.payload["phase"] for item in result.approvals],
            ["metadata_discovery", "browser_ceremony"],
        )
        with closing(connect_existing_database(database_path(self.home))) as db:
            saved = saved_source(
                SQLiteAuthorizationRegistrationSelectionStore(
                    db,
                    transactions=SQLiteUnitOfWork(db),
                    require_choice_current=lambda *_: self.fail("inspection admitted a choice"),
                ),
                result.approvals[-1],
            )
        self.assertEqual(
            saved,
            {
                "consumer_class": "typed_capability",
                "source_id": self.source_id,
                "source_revision": None,
            },
        )


if __name__ == "__main__":
    unittest.main()
