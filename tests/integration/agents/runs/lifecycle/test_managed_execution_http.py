"""Real TLS service, enrolled credentials and registered origin Engine/model.

The model fixture is deterministic and records its physical calls. The Engine
is the actual standalone plugin. This proof does not use a cloud model or claim
durable origin custody, which has separate restart tests.
"""

import asyncio
import io
import json
import os
import socket
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest.mock import patch

from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.server.application.managed_transport import build_managed_https_server
from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.managed.application import ManagedExecutionApplication
from branespace.app.services.agents.runs.managed.client import ManagedExecutionClient
from branespace.app.services.agents.runs.managed.custody import (
    LocalOriginCustodyUnavailable,
    invoke_custodied_managed_turn,
)
from branespace.app.services.agents.runs.managed.custody import (
    _session as custody_session,
)
from branespace.app.services.agents.runs.managed.operation import MANAGED_MODEL_EVIDENCE_CONTRACT
from branespace.app.services.agents.runs.managed.origin import invoke_managed_origin_engine
from branespace.app.services.agents.runs.managed.runtime_contracts import (
    load_managed_runtime_contracts,
)
from branespace.app.services.agents.runs.managed.wire import decode_facts
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.identity.contexts import (
    complete_managed_context,
    leave_managed_context,
    prepare_managed_context,
)
from branespace.app.services.governance.identity.enrolled_nodes import (
    enroll_manifest_in_transaction,
    parse_node_enrollment_manifest,
    registry_for_session,
)
from branespace.app.services.governance.identity.local_nodes import (
    inspect_local_node_binding,
    prepare_local_node_binding,
    prove_local_node_binding,
)
from branespace.app.services.governance.identity.managed import registry_for_session as memberships
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialError,
    NodeCredentialTarget,
    admit_local_node_operator,
    prepare_node_credential,
)
from branespace.app.services.governance.managed_access.node_enrollment import (
    require_node_enrollment_proof,
    verify_node_enrollment,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.governance.managed_identity import (
    ManagedContextConfiguration,
    NodeEnrollmentManifest,
    PriorAttemptBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.agent_runs import validate_agent_run_facts
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission
from tests.integration.agents.runs.lifecycle import test_origin_executor as origin_fixture
from tests.integration.governance.managed_access.test_native_tls import _certificate
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class ManagedExecutionHttpContract:
    def setUp(self):
        origin_setup = getattr(self, "prepare_origin_storage", None)
        origin_options = {} if origin_setup is None else origin_setup()
        if getattr(self, "contextual_execution", False):
            from branespace.kernel.domain.agents.runs.agent_run_primitives import (
                AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
            )

            origin_options["execution_profile"] = AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
        origin_fixture.ManagedOriginExecutorTests.setUp(self, **origin_options)
        self.origin_home = self.home
        admission.ManagedTurnAdmissionContract.setUp(self)
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.addCleanup(self.listener.close)
        self.port = self.listener.getsockname()[1]
        self.service_origin = f"https://127.0.0.1:{self.port}"
        self.certificate, key = _certificate(self.home)
        for plugin_id in (
            origin_fixture.plugins.MODEL_PLUGIN_ID,
            "ai.branespace.context.compaction",
            origin_fixture.plugins.EXTERNAL_AGENT_PLUGIN_ID,
        ):
            options = dict(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=self.roots,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(**options)
            enable_plugin(**options)
            activation = activate_plugin(**options)
            self.assertTrue(activation.activated, activation.failure_detail)
        contracts = load_managed_runtime_contracts(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=self.roots,
            agent_provider_id=origin_fixture.plugins.EXTERNAL_AGENT_PROVIDER_ID,
            model_provider_id=origin_fixture.plugins.MODEL_PROVIDER_ID,
            model_id=origin_fixture.plugins.MODEL_ID,
        )
        facts = contracts.facts
        self.vault = NamespaceSecretVaultRegistry({"os": RecordingReadWriteVault()})
        prepare = admit_local_node_operator(
            actor_id="local.node.operator", action="prepare", command_origin="local.cli"
        )
        self.node_credential = prepare_node_credential(
            vault=self.vault,
            operator=prepare,
            target=NodeCredentialTarget(self.service_origin, self.authority, "new_work"),
        )
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            registration = self.node_credential.registration
            manifest = NodeEnrollmentManifest(
                self.service_origin,
                self.authority,
                registration.credential_id,
                registration.verifier_digest,
            )
            self.node = enroll_manifest_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=self.handle,
                operator=admit_local_node_operator(
                    actor_id="local.node.operator", action="enroll", command_origin="local.cli"
                ),
                manifest=parse_node_enrollment_manifest(json.dumps(manifest.payload()).encode()),
                service_origin=self.service_origin,
            )
        with self.provider.session() as session:
            self.preset = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id="preset_" + admission.identity().replace("-", ""),
                    document=AgentRunCompositionPresetDocument(
                        "Actual registered text",
                        facts.agent_provider_id,
                        facts.agent_provider_plugin_id,
                        facts.model_provider_id,
                        facts.model_provider_plugin_id,
                        facts.selected_model_id,
                    ),
                    timestamp=admission.STAMP,
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                .record
            )
            model = facts.model_authority_scope
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                caller_plugin_id=facts.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=model.schema_id,
                authority_scope=model.payload,
                authority_scope_digest=model.digest,
                actor_id="local.node.operator",
            )
        attempt = PriorAttemptBinding(
            self.authority,
            self.node.node_id,
            admission.identity(),
            admission.identity(),
            admission.identity(),
            MANAGED_MODEL_EVIDENCE_CONTRACT,
        )
        self.evidence_credential = prepare_node_credential(
            vault=self.vault,
            operator=prepare,
            target=NodeCredentialTarget(
                self.service_origin, self.authority, "prior_attempt_evidence", attempt
            ),
        )
        endpoint = ManagedExecutionApplication(
            home=self.home,
            storage=self.provider,
            namespace=self.handle,
            service_origin=self.service_origin,
            contracts=contracts,
        )
        self.execution_endpoint = endpoint
        metadata = ManagedConversationApplication(
            storage=self.provider,
            namespace=self.handle,
            authentication=None,
        )
        app = create_managed_asgi_app(
            endpoint=metadata,
            execution_endpoint=endpoint,
            public_origin=self.service_origin,
        )
        self.server = build_managed_https_server(
            app=app,
            host="127.0.0.1",
            port=self.port,
            certificate_file=self.certificate,
            private_key_file=key,
        )
        self.thread = threading.Thread(
            target=self.server.run,
            kwargs={"sockets": [self.listener]},
            daemon=True,
        )
        self.thread.start()
        self.addCleanup(self.stop_server)
        deadline = time.monotonic() + 5
        while not self.server.started and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.server.started)
        self.context_active = True
        self.client = ManagedExecutionClient(
            vault=self.vault,
            node_credential=self.node_credential,
            evidence_credential=self.evidence_credential,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
            new_work_guard=self.context_guard,
            ca_file=str(self.certificate),
            contextual=getattr(self, "contextual_execution", False),
        )

    def joined_context(self):
        # The prior native-login integration proves the browser ceremony. This
        # fixture explicitly supplies its already verified scope to composition.
        prepared = prepare_managed_context(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            action="join",
            command_origin="local.cli",
            configuration=ManagedContextConfiguration(
                service_origin=self.service_origin,
                store_id=self.authority.store_id,
                history_id=self.authority.history_id,
                context_id=self.authority.context_id,
                issuer="https://id.example.test",
                discovery_url="https://id.example.test/.well-known/openid-configuration",
                client_id="managed-fixture",
                redirect_uri="http://127.0.0.1:49152/callback",
                signing_algorithm="RS256",
                resource=self.service_origin + "/api",
                service_ca_file=str(self.certificate),
            ),
        )
        return complete_managed_context(
            home=self.origin_home,
            prepared=prepared,
            remote_scope=self.authority.principal_scope,
            command_origin="local.cli",
        )

    def custodied_call(self, context, key, **material):
        return invoke_custodied_managed_turn(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context=context,
            vault=self.vault,
            node_credential=self.node_credential,
            evidence_credential=self.evidence_credential,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
            conversation_id=self.conversation,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            text_blocks=("origin private goal",),
            idempotency_key=key,
            **material,
        )

    def test_custody_commits_before_effect_and_survives_restart_and_context_leave(self):
        context, key = self.joined_context(), admission.identity()
        summary, custody = self.custodied_call(context, key)
        self.assertEqual(summary["state"], "completed")
        self.assertTrue(custody.engine_entered)
        self.assertTrue(custody.model_effect_entered)
        self.assertEqual(custody.custody_state, "settled")
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.custodied_call(context, key)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        leave_managed_context(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context_id=context.context_id,
            expected_revision=context.revision,
            command_origin="local.cli",
        )
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            reopened = store.get(custody.custody_id, local_principal_id=principal)
            self.assertEqual(reopened, custody)
            self.assertEqual(
                reopened.preparation.evidence_credential.secret_ref,
                self.evidence_credential.secret_ref,
            )

    def test_lost_start_ack_retains_custody_without_model_effect_or_retry(self):
        context = self.joined_context()
        actual_begin = self.execution_endpoint.begin_model

        def lose_ack(**arguments):
            actual_begin(**arguments)
            raise RuntimeError("injected response loss after commit")

        with patch.object(self.execution_endpoint, "begin_model", side_effect=lose_ack):
            summary, custody = self.custodied_call(context, admission.identity())
        self.assertEqual(summary["state"], "outcome_unknown")
        self.assertEqual(custody.custody_state, "unresolved")
        self.assertFalse(self.calls.exists())
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            records = store.list_unresolved(local_principal_id=principal)
            self.assertEqual(len(records), 1)
            self.assertIn("model_start", records[0].unknown_phases)
            self.assertIsNotNone(records[0].model_start_child_id)
            self.assertIsNone(records[0].dispatch)
            self.assertFalse(records[0].model_effect_entered)

    def test_remote_uncertainty_survives_failed_local_custody_observation(self):
        from branespace.app.services.agents.runs.managed.custody import LocalOriginAttempt

        context = self.joined_context()
        actual_begin = self.execution_endpoint.begin_model

        def lose_ack(**arguments):
            actual_begin(**arguments)
            raise RuntimeError("synthetic remote response loss")

        with (
            patch.object(self.execution_endpoint, "begin_model", side_effect=lose_ack),
            patch.object(LocalOriginAttempt, "unknown", side_effect=LocalOriginCustodyUnavailable),
            self.assertRaises(TransactionOutcomeUnknownError) as raised,
        ):
            self.custodied_call(context, admission.identity())
        self.assertEqual(str(raised.exception), "Managed execution outcome is unknown.")
        self.assertEqual(
            raised.exception.__notes__, ["Origin uncertainty recording is unconfirmed."]
        )
        self.assertFalse(self.calls.exists())
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            (custody,) = store.list_unresolved(local_principal_id=principal)
            self.assertFalse(custody.model_effect_entered)
            self.assertIsNotNone(custody.model_start_child_id)

    def test_crash_after_service_acceptance_never_resubmits_existing_local_preparation(self):
        context, key = self.joined_context(), admission.identity()
        actual_submit = ManagedExecutionClient.submit
        submissions = 0

        def accepted_then_process_exit(client, **arguments):
            nonlocal submissions
            submissions += 1
            actual_submit(client, **arguments)
            raise SystemExit("synthetic abrupt process exit before local assignment")

        with patch.object(ManagedExecutionClient, "submit", new=accepted_then_process_exit):
            with self.assertRaises(SystemExit):
                self.custodied_call(context, key)
            with self.assertRaises(LocalOriginCustodyUnavailable):
                self.custodied_call(context, key)
        self.assertEqual(submissions, 1)
        self.assertFalse(self.calls.exists())
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            records = store.list_unresolved(local_principal_id=principal)
            self.assertEqual(len(records), 1)
            self.assertIsNone(records[0].assignment)
            self.assertFalse(records[0].engine_entered)

    def context_guard(self):
        if not self.context_active:
            raise RuntimeError("Synthetic local context left.")

    def stop_server(self):
        self.server.should_exit = True
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def submit_and_execute(self):
        accepted = self.client.submit(
            conversation_id=self.conversation,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            text_blocks=("origin private goal",),
            idempotency_key=admission.identity(),
        )
        self.assertFalse(accepted["duplicate"])
        assignment = accepted["assignment"]
        facts = decode_facts(assignment["facts"])
        result = invoke_managed_origin_engine(
            app_home=self.origin_home,
            storage_provider=self.origin_storage,
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
            origin=ManagedAgentRunOrigin.from_payload(facts.initiator.payload["managed"]),
            facts=facts,
            request=AgentRunRequest.from_payload(assignment["request"]),
            lifecycle=AgentRunLifecycle(
                assignment["job_id"], assignment["run_id"], assignment["move_id"]
            ),
            callbacks=self.client,
            new_work_guard=self.context_guard,
        )
        return result

    def test_real_tls_turn_engine_model_and_canonical_completion(self):
        result = self.submit_and_execute()
        self.assertFalse(result.provider_failed, result)
        self.assertEqual(result.snapshot.attempt.attempt_state, "succeeded", result)
        closed = self.client.complete(result)
        self.assertEqual(closed["state"], "completed")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        assignment = self.client.assignment
        with self.provider.session() as session, session.transactions.transaction() as scope:
            facts = validate_agent_run_facts(
                runtime=session.runtime,
                events=session.events,
                relations=session.relations,
                job_id=assignment["job_id"],
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            custody = session.enrolled_nodes.get_attempt(
                assignment["retained_authority_id"], scope=scope
            )
            self.assertEqual(custody.custody_state, "settled")
        from branespace.app.services.governance.identity.storage import origin_storage_scope

        with (
            origin_storage_scope(self.origin_home, self.origin_storage) as provider,
            provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_captain_manifest_candidate_requires_live_exact_node_bearer_proof(self):
        options = dict(
            vault=self.vault,
            prepared=self.node_credential,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
            ca_file=str(self.certificate),
        )
        proof = asyncio.run(verify_node_enrollment(**options))
        self.assertIs(
            require_node_enrollment_proof(
                proof,
                prepared=self.node_credential,
                node_id=self.node.node_id,
                node_revision=self.node.revision,
            ),
            proof,
        )
        self.assertEqual(proof.target.authority_scope, self.authority)
        with self.assertRaises(NodeCredentialError):
            asyncio.run(verify_node_enrollment(**{**options, "node_id": admission.identity()}))
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).revoke(
                self.node.node_id,
                expected_revision=self.node.revision,
                actor_id="local.node.operator",
                scope=scope,
            )
        with self.assertRaises(NodeCredentialError):
            asyncio.run(verify_node_enrollment(**options))

    def test_origin_custody_captain_cli_and_live_tls_activation(self):
        from branespace.app.cli.main import main
        from branespace.app.runtime.managed_service.composition import ManagedOperatorComposition
        from branespace.app.runtime.managed_service.configuration import ManagedIssuerPolicy

        context = self.joined_context()
        common = dict(
            home=self.origin_home,
            context_id=context.context_id,
            command_origin="local.cli",
            storage_provider=self.origin_storage,
        )
        prepared = prepare_local_node_binding(
            **common, expected_context_revision=context.revision, vault=self.vault
        )
        path = self.home / "public-node-manifest.json"
        path.write_text(json.dumps(prepared.manifest.payload()))
        stamp = self.handle.stamp
        lose_ack = False

        @contextmanager
        def selected_operator(**_configuration):
            # This fixture replaces only boot/config selection, not authority:
            # the actual independent adapter operator permit runs beside the
            # live service with no generation advance or owner-lock takeover.
            operator = self.namespace.operator_admission()
            try:
                yield ManagedOperatorComposition(
                    getattr(self, "operator_provider", self.provider),
                    operator,
                    self.service_origin,
                    ManagedIssuerPolicy(
                        context_id=self.authority.context_id,
                        issuer="https://id.example.test",
                        discovery_url="https://id.example.test/.well-known/openid-configuration",
                        client_id="managed-fixture",
                        redirect_uri="http://127.0.0.1:49152/callback",
                        signing_algorithm="RS256",
                        resource=self.service_origin + "/api",
                    ),
                )
                if lose_ack:
                    from branespace.kernel.ports.substrate.transactions import (
                        TransactionCommitOutcomeUnknownError,
                    )

                    raise TransactionCommitOutcomeUnknownError("synthetic lost captain response")
            finally:
                operator.close()

        def captain(*arguments, expected=0):
            output, errors = io.StringIO(), io.StringIO()
            with (
                patch(
                    "branespace.app.runtime.managed_service.composition.open_managed_operator",
                    selected_operator,
                ),
                redirect_stdout(output),
                redirect_stderr(errors),
            ):
                code = main(
                    [
                        "managed-service",
                        "node",
                        *arguments,
                        "--home",
                        str(self.home),
                        "--configuration",
                        str(self.home / "service.json"),
                    ]
                )
            self.assertEqual(code, expected)
            if expected:
                self.assertEqual(output.getvalue(), "")
                self.assertIn("outcome is unconfirmed", errors.getvalue())
                return None
            self.assertEqual(errors.getvalue(), "")
            return json.loads(output.getvalue())

        lose_ack = True
        captain("enroll", "--manifest", str(path), expected=1)
        lose_ack = False
        enrolled = captain("inspect", "--credential-id", prepared.manifest.credential_id)
        options = dict(
            **common,
            expected_revision=prepared.revision,
            node_id=enrolled["node_id"],
            node_revision=enrolled["revision"],
            vault=self.vault,
        )
        active = asyncio.run(prove_local_node_binding(**options))
        self.assertEqual((active.state, active.node_id), ("active", enrolled["node_id"]))
        self.assertEqual(inspect_local_node_binding(**common), active)
        self.assertEqual(captain("inspect", "--node-id", active.node_id), enrolled)
        from branespace.app.services.agents.runs.managed.local_send import send_managed_turn

        operation_id = admission.identity()
        sent, custody = send_managed_turn(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context=context,
            node_binding=active,
            operation_id=operation_id,
            idempotency_key=operation_id,
            conversation_id=self.conversation,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            text_blocks=("origin private goal",),
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
            vault=self.vault,
            command_origin="local.http",
        )
        self.assertEqual((sent["state"], custody.custody_state), ("completed", "settled"))
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        from branespace.app.services.agents.runs.managed.local_send import inspect_managed_operation
        from branespace.data_layer.sqlite.database.manager import database_path

        reopened = inspect_managed_operation(
            home=self.origin_home,
            context_id=context.context_id,
            operation_id=operation_id,
            storage_provider=self.origin_storage,
        )
        self.assertEqual(reopened, custody)
        if hasattr(self, "prepare_origin_storage"):
            self.assertFalse(database_path(self.origin_home).exists())
        revoked = captain("revoke", "--node-id", active.node_id, "--expected-revision", "1")
        self.assertEqual(revoked["state"], "revoked")
        with self.assertRaises(NodeCredentialError):
            asyncio.run(
                prove_local_node_binding(**{**options, "expected_revision": active.revision})
            )
        self.assertEqual(inspect_local_node_binding(**common), active)
        self.assertEqual(self.namespace.inspect()[0], stamp)

    def test_evidence_and_completion_survive_membership_and_local_context_leave(self):
        result = self.submit_and_execute()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            memberships(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.context_active = False
        self.assertEqual(self.client.complete(result)["state"], "completed")

    def test_selected_origin_grant_revocation_after_remote_start_prevents_model_effect(self):
        from branespace.app.services.agents.runs.core import revoke_agent_run_model_authority

        context = self.joined_context()
        actual_begin = self.execution_endpoint.begin_model

        def revoke_after_committed_start(**arguments):
            result = actual_begin(**arguments)
            revoked = revoke_agent_run_model_authority(
                home=self.origin_home,
                storage_provider=self.origin_storage,
                runtime_snapshot=self.mounted.loading_result,
                command_origin="local.http",
                actor_id="local.node.operator",
                agent_provider_id=origin_fixture.plugins.EXTERNAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=origin_fixture.plugins.EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=origin_fixture.plugins.MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=origin_fixture.plugins.MODEL_PLUGIN_ID,
                model_id=origin_fixture.plugins.MODEL_ID,
            )
            self.assertFalse(revoked.conjunction_active)
            return result

        with patch.object(
            self.execution_endpoint, "begin_model", side_effect=revoke_after_committed_start
        ):
            summary, custody = self.custodied_call(context, admission.identity())
        self.assertFalse(self.calls.exists())
        self.assertFalse(custody.model_effect_entered)
        self.assertIsNotNone(custody.dispatch)
        self.assertNotEqual(summary["state"], "completed")
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            self.assertEqual(store.get(custody.custody_id, local_principal_id=principal), custody)


class SQLiteManagedExecutionHttpTests(ManagedExecutionHttpContract, unittest.TestCase):
    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedExecutionHttpTests(ManagedExecutionHttpContract, unittest.TestCase):
    prepare_storage = admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLOriginManagedExecutionHttpTests(ManagedExecutionHttpContract, unittest.TestCase):
    """The origin itself is PostgreSQL; its remote service is independently SQLite."""

    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage

    def prepare_origin_storage(self):
        import tempfile
        from pathlib import Path

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        native = PostgreSQLRestoreFixture()
        native.setUp()
        self.addCleanup(native.doCleanups)
        provider = native.provider()
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        return dict(origin_home=home, origin_storage=native.provider(history))


class ManagedContextualHttpContract:
    contextual_execution = True
    joined_context = ManagedExecutionHttpContract.joined_context

    def test_lost_start_ack_retains_custody_without_model_effect_or_retry(self):
        ManagedExecutionHttpContract.test_lost_start_ack_retains_custody_without_model_effect_or_retry(
            self
        )

    def custodied_call(self, context, key, **material):
        material.setdefault("attachment_recipient_digest", self.recipient_digest)
        material.setdefault("attachments", (self.attachment,))
        material.setdefault("attachment_egress_confirmed", True)
        return ManagedExecutionHttpContract.custodied_call(self, context, key, **material)

    context_guard = ManagedExecutionHttpContract.context_guard
    stop_server = ManagedExecutionHttpContract.stop_server

    def setUp(self):
        from datetime import UTC, datetime

        from branespace.app.services.artifacts.private import import_private_artifact
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnAttachment,
        )

        ManagedExecutionHttpContract.setUp(self)
        contracts = self.execution_endpoint.contracts
        self.recipient_digest = contracts.contextual.model_authority_scope.digest
        self.content = b"Synthetic private measurement, 37 knots.\n" * 9000
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            imported = import_private_artifact(
                session=session,
                scope=scope,
                principal=self.authority.principal_scope,
                stamp=self.handle.stamp,
                objects=LocalObjectStore(root=self.home / "objects"),
                now=datetime.now(UTC),
                operation_id=admission.identity(),
                content=self.content,
                display_name="reading.txt",
                media_type="text/plain",
            )["artifact"]
        self.attachment = AgentSessionTurnAttachment(
            position=1,
            artifact_id=imported["artifact_id"],
            artifact_version_id=imported["version_id"],
            content_object_id=imported["content_object_id"],
            display_name="reading.txt",
            media_type="text/plain",
            size_bytes=len(self.content),
        )

    def accept_contextual(self, *, attachments=None, key=None):
        return self.client.submit(
            conversation_id=self.conversation,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            text_blocks=("Read the selected measurement.",),
            idempotency_key=key or admission.identity(),
            attachments=(self.attachment,) if attachments is None else attachments,
            attachment_egress_confirmed=True,
            attachment_recipient_digest=self.recipient_digest,
        )

    def execute_contextual(self, accepted):
        from branespace.kernel.domain.agents.runs.agent_run_contracts import (
            AgentRunContextualRequest,
        )

        assignment = accepted["assignment"]
        facts = decode_facts(assignment["facts"])
        return invoke_managed_origin_engine(
            app_home=self.origin_home,
            storage_provider=self.origin_storage,
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
            origin=ManagedAgentRunOrigin.from_payload(facts.initiator.payload["managed"]),
            facts=facts,
            request=AgentRunContextualRequest.from_payload(assignment["request"]),
            lifecycle=AgentRunLifecycle(
                assignment["job_id"], assignment["run_id"], assignment["move_id"]
            ),
            callbacks=self.client,
            new_work_guard=self.context_guard,
        )

    def test_private_material_crosses_real_tls_and_completes_one_canonical_turn(self):
        import base64

        accepted = self.accept_contextual()
        assignment = accepted["assignment"]
        self.assertGreater(len(json.dumps(assignment)), 262_144)
        self.assertEqual(
            base64.b64decode(assignment["request"]["attachments"][0]["data"]), self.content
        )
        result = self.execute_contextual(accepted)
        self.assertIsNotNone(result.snapshot.attempt, result)
        self.assertEqual(result.snapshot.attempt.attempt_state, "succeeded", result)
        self.assertEqual(self.client.complete(result)["state"], "completed")
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        material = next(block for block in calls[0]["input"] if block["type"] == "artifact")
        self.assertEqual(base64.b64decode(material["data"]), self.content)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            facts = validate_agent_run_facts(
                runtime=session.runtime,
                events=session.events,
                relations=session.relations,
                job_id=assignment["job_id"],
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    assignment["retained_authority_id"], scope=scope
                ).custody_state,
                "settled",
            )
            self.assertNotIn(material["data"], repr(session.events.list_events()))

    def test_unknown_or_changed_selectors_reject_without_releasing_material(self):
        from dataclasses import replace

        from branespace.app.services.agents.runs.managed.client import ManagedExecutionClientError

        for selectors in (
            (replace(self.attachment, artifact_id=admission.identity()),),
            (replace(self.attachment, size_bytes=self.attachment.size_bytes + 1),),
            (self.attachment, replace(self.attachment, position=2)),
        ):
            with (
                self.subTest(selectors=tuple(item.position for item in selectors)),
                self.assertRaises((ManagedExecutionClientError, TransactionOutcomeUnknownError)),
            ):
                self.accept_contextual(attachments=selectors)
        admission.ManagedTurnAdmissionContract.assert_no_turn(self)
        self.assertFalse(self.calls.exists())

    def test_contextual_custody_survives_restart_without_releasing_material_again(self):
        context, key = self.joined_context(), admission.identity()
        material = dict(attachments=(self.attachment,), attachment_egress_confirmed=True)
        summary, custody = self.custodied_call(context, key, **material)
        self.assertEqual(summary["state"], "completed")
        self.assertTrue(custody.model_effect_entered)
        self.assertEqual(custody.custody_state, "settled")
        with custody_session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            self.assertEqual(store.get(custody.custody_id, local_principal_id=principal), custody)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.custodied_call(context, key, **material)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_revoked_membership_prevents_model_dispatch_after_material_acceptance(self):
        accepted = self.accept_contextual()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            memberships(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.execute_contextual(accepted)
        self.assertFalse(self.calls.exists())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(
                    event_types=("kernel.agent_run.managed_model_dispatch",)
                ),
                (),
            )

    def test_duplicate_receipt_never_releases_material_or_assignment_again(self):
        key = admission.identity()
        self.accept_contextual(key=key)
        self.client = ManagedExecutionClient(
            vault=self.vault,
            node_credential=self.node_credential,
            evidence_credential=self.evidence_credential,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
            new_work_guard=self.context_guard,
            ca_file=str(self.certificate),
            contextual=True,
        )
        duplicate = self.accept_contextual(key=key)
        self.assertTrue(duplicate["duplicate"])
        self.assertIsNone(duplicate["assignment"])
        self.assertNotIn("attachments", json.dumps(duplicate))
        self.assertFalse(self.calls.exists())

    def test_evidence_can_settle_after_membership_revoke_and_material_unavailable(self):
        from branespace.app.services.agents.runs.managed import application

        accepted = self.accept_contextual()
        original_finish = self.client.finish_model

        def late_evidence(dispatch, result):
            with self.provider.session() as session, session.transactions.transaction() as scope:
                memberships(session).set_state(
                    self.key,
                    state="revoked",
                    expected_revision=1,
                    actor_id="local.node.operator",
                    scope=scope,
                )

            objects = LocalObjectStore(root=self.home / "objects")
            from branespace.kernel.domain.substrate.objects import ObjectId

            objects.delete(ObjectId(self.attachment.content_object_id))
            with patch.object(
                application, "read_private_attachment_blocks", side_effect=AssertionError
            ):
                return original_finish(dispatch, result)

        with patch.object(self.client, "finish_model", side_effect=late_evidence):
            result = self.execute_contextual(accepted)
        self.assertEqual(result.snapshot.attempt.attempt_state, "succeeded")
        self.assertEqual(self.client.complete(result)["state"], "completed")
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)


class SQLiteManagedContextualHttpTests(ManagedContextualHttpContract, unittest.TestCase):
    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedContextualHttpTests(ManagedContextualHttpContract, unittest.TestCase):
    prepare_storage = admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage
