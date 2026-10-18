"""Real TLS queue admission and origin Engine with a deterministic model.

The protocol issuer exercises native login and signed access verification; it
does not qualify the separately owned production ID implementation.
"""

import asyncio
import json
import os
import socket
import ssl
import time
import unittest
from unittest.mock import patch

import httpx2

from branespace.app.runtime.managed.client import (
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.runtime.managed.queue import ManagedQueueClient
from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.agents.runs.managed.client import ManagedExecutionClientError
from branespace.app.services.agents.runs.managed.custody import LocalOriginCustodyUnavailable
from branespace.app.services.agents.runs.managed.queue import promote_managed_input_in_transaction
from branespace.app.services.agents.runs.managed.queue_origin import prepare_managed_input
from branespace.app.services.agents.sessions.inputs.managed import ManagedInputApplication
from branespace.app.services.governance.identity.contexts import (
    complete_managed_context,
    prepare_managed_context,
)
from branespace.app.services.governance.identity.enrolled_nodes import (
    enroll_manifest_in_transaction,
    parse_node_enrollment_manifest,
)
from branespace.app.services.governance.identity.local_nodes import (
    prepare_local_node_binding,
    prepared_credential,
    prove_local_node_binding,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.app.services.governance.managed_access.node_credentials import (
    admit_local_node_operator,
    node_bearer_for_target,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedContextConfiguration,
    NodeAuthorityScope,
)
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.agent_runs import validate_agent_run_facts
from tests.integration.agents.runs.lifecycle import test_managed_execution_http as execution
from tests.integration.governance.managed_access import issuer_fixture


class ManagedQueueExecutionContract:
    context_guard = execution.ManagedExecutionHttpContract.context_guard
    stop_server = execution.ManagedExecutionHttpContract.stop_server

    def setUp(self):
        self.issuer = issuer_fixture.ProtocolIssuer(tls=True)
        self.addCleanup(self.issuer.close)
        actual_app = execution.create_managed_asgi_app

        def mount_queue(**options):
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                callback_port = listener.getsockname()[1]
            self.issuer.resource = self.service_origin + "/api"
            self.oidc = OidcClientConfiguration(
                context_id="work",
                issuer=self.issuer.url,
                discovery_url=self.issuer.url + "/.well-known/openid-configuration",
                client_id=self.issuer.client_id,
                redirect_uri=f"http://127.0.0.1:{callback_port}/oidc/callback",
                signing_algorithm="ES256",
                resource=self.issuer.resource,
                tls_ca_file=self.issuer.ca_file,
            )
            self.key = ExternalIdentityKey("work", self.issuer.url, "case-Sensitive-Subject")
            with self.provider.session() as session, session.transactions.transaction() as scope:
                membership = registry_for_session(session).provision(
                    self.key,
                    actor_id="local.node.operator",
                    scope=scope,
                )
            self.authority = NodeAuthorityScope(
                self.handle.stamp.store_id,
                self.handle.stamp.history_id,
                "work",
                membership.principal_scope,
            )
            auth = ManagedAccessTokenVerifier(self.oidc)
            objects = LocalObjectStore(root=self.home / "objects")
            options["endpoint"] = ManagedConversationApplication(
                storage=self.provider,
                namespace=self.handle,
                authentication=auth,
                objects=objects,
                contracts=self.execution_endpoint.contracts,
            )
            self.queue_endpoint = ManagedInputApplication(
                home=self.home,
                storage=self.provider,
                namespace=self.handle,
                authentication=auth,
                contracts=self.execution_endpoint.contracts,
                service_origin=self.service_origin,
                promote=promote_managed_input_in_transaction,
            )
            return actual_app(**options, queue_endpoint=self.queue_endpoint)

        # Replace fixture composition only; retain actual contracts, namespace,
        # storage transactions, authentication and native HTTPS listener.
        with patch.object(execution, "create_managed_asgi_app", mount_queue):
            execution.ManagedExecutionHttpContract.setUp(self)
        if self.origin_storage is None:
            from branespace.app.runtime.storage.selection import select_core_storage

            self.origin_storage = select_core_storage(self.origin_home).conversation_storage()
        self.human = ManagedMetadataClient(
            ManagedServiceConfiguration(
                self.service_origin,
                self.authority.store_id,
                self.authority.history_id,
                self.oidc,
                tls_ca_file=str(self.certificate),
            )
        )
        self.addCleanup(self.human.sign_out)
        self.login()
        profile = asyncio.run(self.human.profile())
        self.assertEqual(profile.principal_id, self.authority.principal_scope.principal_id)
        created = asyncio.run(
            self.human.create_conversation(idempotency_key=execution.admission.identity())
        )
        self.conversation = created.conversation.conversation_id
        configuration = ManagedContextConfiguration(
            service_origin=self.service_origin,
            store_id=self.authority.store_id,
            history_id=self.authority.history_id,
            context_id="work",
            issuer=self.issuer.url,
            discovery_url=self.oidc.discovery_url,
            client_id=self.oidc.client_id,
            redirect_uri=self.oidc.redirect_uri,
            signing_algorithm="ES256",
            resource=self.issuer.resource,
            issuer_ca_file=self.issuer.ca_file,
            service_ca_file=str(self.certificate),
        )
        candidate = prepare_managed_context(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            action="join",
            command_origin="local.cli",
            configuration=configuration,
        )
        self.context = complete_managed_context(
            home=self.origin_home,
            prepared=candidate,
            remote_scope=self.authority.principal_scope,
            command_origin="local.cli",
        )
        common = dict(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context_id=self.context.context_id,
            command_origin="local.cli",
        )
        prepared = prepare_local_node_binding(
            **common,
            expected_context_revision=self.context.revision,
            vault=self.vault,
        )
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transactions.transaction() as scope,
        ):
            self.node = enroll_manifest_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=self.handle,
                operator=admit_local_node_operator(
                    actor_id="local.node.operator",
                    action="enroll",
                    command_origin="local.cli",
                ),
                manifest=parse_node_enrollment_manifest(
                    json.dumps(prepared.manifest.payload()).encode()
                ),
                service_origin=self.service_origin,
            )
        self.binding = asyncio.run(
            prove_local_node_binding(
                **common,
                expected_revision=prepared.revision,
                node_id=self.node.node_id,
                node_revision=self.node.revision,
                vault=self.vault,
            )
        )
        self.queue = self.queue_client(self.node_authorization)

    def open_login_browser(self, url):
        with httpx2.Client(
            verify=ssl.create_default_context(cafile=self.issuer.ca_file),
            trust_env=False,
            follow_redirects=False,
            timeout=3,
        ) as client:
            callback = client.get(url).headers["Location"]
            self.assertEqual(client.get(callback).status_code, 200)
        return True

    def login(self):
        self.human.authenticate(self.open_login_browser)

    def node_authorization(self):
        credential = prepared_credential(self.binding)
        return node_bearer_for_target(
            vault=self.vault,
            prepared=credential,
            target=credential.registration.target,
        ).reveal()

    def queue_client(self, authorization):
        return ManagedQueueClient(
            self.human,
            contextual=getattr(self, "contextual_execution", False),
            node_authorization=authorization,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
        )

    def material_fields(self):
        return {}

    def enqueue(self, text):
        return asyncio.run(
            self.queue.enqueue(
                self.conversation,
                input_id=execution.admission.identity(),
                preset_id=self.preset.preset_id,
                preset_revision=self.preset.revision,
                text_blocks=[text],
                **self.material_fields(),
            )
        ).input

    def resume(self):
        page = asyncio.run(self.queue.list(self.conversation))
        return asyncio.run(
            self.queue.control(
                self.conversation,
                expected_revision=page.control.revision,
                paused=False,
            )
        )

    def prepare(self, item, control):
        detail = asyncio.run(self.queue.detail(self.conversation, item.input_id))
        return prepare_managed_input(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context=self.context,
            node_binding=self.binding,
            detail=detail,
            control_revision=control.control.revision,
            enrollment_event_id=control.node.enrollment_event_id,
            vault=self.vault,
        )

    def promote(self, prepared):
        return asyncio.run(
            self.queue_client(prepared.node_authorization).promote(
                self.conversation,
                prepared.detail.input.input_id,
                payload=prepared.promotion_payload(),
            )
        )

    def finish(self, prepared, accepted):
        return prepared.finish(
            accepted,
            home=self.origin_home,
            vault=self.vault,
            mounted_runtime=self.mounted,
            plugin_source_roots=self.roots,
        )

    def verify_central(self, assignment, *, job_count=1):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(len(session.runtime.list_jobs()), job_count)
            facts = validate_agent_run_facts(
                runtime=session.runtime,
                events=session.events,
                relations=session.relations,
                job_id=assignment["job_id"],
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertEqual(
                session.enrolled_nodes.get_attempt(
                    assignment["retained_authority_id"],
                    scope=scope,
                ).custody_state,
                "settled",
            )
        with self.origin_storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_local_http_queue_uses_selected_origin_and_requires_resume_after_login(self):
        from fastapi import FastAPI

        from branespace.app.server.features.governance.local_access.managed_composition import (
            compose_local_managed_services,
        )
        from branespace.app.services.governance.local_access.http_command_authority.service import (
            LocalHttpCommandAuthorityVerifier,
        )
        from branespace.surfaces.http.application.services import HttpServices
        from branespace.surfaces.http.features.governance.managed_queue.routes import router

        async def scenario():
            origin = "http://127.0.0.1:5173"
            provider = self.origin_storage

            class SuppliedProvider:
                def __bool__(self):
                    return False

                def session(self, *, readonly=False):
                    return provider.session(readonly=readonly)

            services = compose_local_managed_services(
                home=self.origin_home,
                shell_origin=origin,
                mounted_runtime=self.mounted,
                plugin_source_roots=self.roots,
                vault=self.vault,
                storage_provider=SuppliedProvider(),
            )
            services.sessions._opener = self.open_login_browser
            app = FastAPI()
            app.state.services = HttpServices(
                status_service=None,
                managed_queue_endpoint=services.queue,
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token="synthetic-local-authority", authority_scope="queue-fixture"
                ),
            )
            app.include_router(router)
            base = (
                f"/api/v1/managed/contexts/{self.context.context_id}"
                f"/conversations/{self.conversation}/inputs"
            )

            async def login():
                attempt = execution.admission.identity()
                await services.sessions.start(
                    attempt_id=attempt,
                    context_id=self.context.context_id,
                    expected_revision=self.context.revision,
                )
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    state = services.sessions.inspect(attempt_id=attempt)["state"]
                    if state == "ready":
                        state = (await services.sessions.complete(attempt_id=attempt))["state"]
                    if state in ("completed", "failed", "cancelled"):
                        self.assertEqual(state, "completed")
                        return
                    await asyncio.sleep(0.02)
                self.fail("Native queue sign-in did not complete")

            try:
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app),
                    base_url="http://127.0.0.1:8000",
                    headers={"Authorization": "Bearer synthetic-local-authority", "Origin": origin},
                ) as http:

                    async def request(action, body=None):
                        response = await http.post(base + "/" + action, json=body or {})
                        self.assertEqual(response.status_code, 200, response.text)
                        self.assertEqual(response.headers["cache-control"], "no-store")
                        return response.json()

                    await login()
                    page = await request("query")
                    resumed = await request(
                        "control",
                        {"expected_revision": page["control"]["revision"], "paused": False},
                    )
                    self.assertTrue(resumed["runtime"]["armed"])
                    await services.sessions.sign_out(context_id=self.context.context_id)
                    await login()
                    item = await request(
                        "enqueue",
                        {
                            "input_id": execution.admission.identity(),
                            "preset_id": self.preset.preset_id,
                            "preset_revision": self.preset.revision,
                            "text_blocks": ["private selected queue prompt"],
                            **self.material_fields(),
                        },
                    )
                    page = await request("query")
                    self.assertFalse(page["runtime"]["armed"])
                    self.assertEqual(page["inputs"][0]["state"], "pending")
                    self.assertIsNone(page["inputs"][0]["local_custody"])
                    self.assertFalse(self.calls.exists())
                    hold = services.queue.pause_for_update()
                    await request(
                        "control",
                        {"expected_revision": page["control"]["revision"], "paused": False},
                    )
                    deadline = time.monotonic() + 3
                    while (
                        not services.queue.update_pause_settled(hold)
                        and time.monotonic() < deadline
                    ):
                        await asyncio.sleep(0.01)
                    self.assertTrue(services.queue.update_pause_settled(hold))
                    await asyncio.sleep(0.05)
                    held = await request("query")
                    self.assertTrue(held["runtime"]["armed"])
                    self.assertEqual(held["inputs"][0]["state"], "pending")
                    self.assertIsNone(held["inputs"][0]["local_custody"])
                    self.assertFalse(self.calls.exists())
                    services.queue.resume_after_update(hold)
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        page = await request("query")
                        if not page["inputs"]:
                            break
                        if not page["runtime"]["armed"]:
                            self.fail(f"Queue stopped before completion: {page!r}")
                        await asyncio.sleep(0.05)
                    self.assertEqual(page["inputs"], [])
                    self.assertEqual(len(self.calls.read_text().splitlines()), 1)
                    from branespace.app.services.agents.runs.managed.contracts import (
                        managed_input_operation_id,
                    )
                    from branespace.app.services.agents.runs.managed.local_send import (
                        inspect_managed_operation,
                    )

                    retained = inspect_managed_operation(
                        home=self.origin_home,
                        storage_provider=self.origin_storage,
                        context_id=self.context.context_id,
                        operation_id=managed_input_operation_id(item["input"]["input_id"]),
                    )
                    self.assertEqual(retained.custody_state, "settled")
                    self.assertTrue(retained.engine_entered)
                    with (
                        self.origin_storage.session(readonly=True) as session,
                        session.read_snapshot(),
                    ):
                        self.assertEqual(session.runtime.list_jobs(), ())
                        self.assertNotIn(
                            "private selected queue prompt",
                            repr([event.payload for event in session.events.list_events()]),
                        )
            finally:
                await services.close()

        asyncio.run(scenario())

    def test_lost_origin_commit_stops_before_vault_and_keeps_queue_inspectable(self):
        from branespace.app.services.agents.runs.managed.contracts import managed_input_operation_id
        from branespace.app.services.agents.runs.managed.local_send import inspect_managed_operation
        from tests.integration.substrate.branes.test_selected_origin_commands import FaultProvider

        item = self.enqueue("private uncertain origin preparation")
        control = self.resume()
        detail = asyncio.run(self.queue.detail(self.conversation, item.input_id))
        selected = FaultProvider(self.origin_storage, "commit")
        with (
            patch.object(self.vault, "store_secret", wraps=self.vault.store_secret) as vault_write,
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            prepare_managed_input(
                home=self.origin_home,
                storage_provider=selected,
                context=self.context,
                node_binding=self.binding,
                detail=detail,
                control_revision=control.control.revision,
                enrollment_event_id=control.node.enrollment_event_id,
                vault=self.vault,
            )
        self.assertEqual(selected.mutations, 1)
        self.assertEqual(vault_write.call_count, 0)
        self.assertFalse(self.calls.exists())
        retained = inspect_managed_operation(
            home=self.origin_home,
            storage_provider=self.origin_storage,
            context_id=self.context.context_id,
            operation_id=managed_input_operation_id(item.input_id),
        )
        self.assertFalse(retained.vault_confirmed)
        self.assertFalse(retained.engine_entered)
        self.assertIsNone(retained.assignment)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.prepare(item, control)
        page = asyncio.run(self.queue.list(self.conversation))
        self.assertEqual(len(page.inputs), 1)
        self.assertEqual(page.inputs[0].state, "pending")
        self.assertIsNone(page.inputs[0].turn_id)
        self.assertFalse(self.calls.exists())

    def test_fifo_real_engine_signout_and_duplicate_inspection_never_repeat_effect(self):
        first, second = (
            self.enqueue("first queued private goal"),
            self.enqueue("second queued private goal"),
        )
        control = self.resume()
        page = asyncio.run(self.queue.list(self.conversation))
        self.assertEqual(
            [value.input_id for value in page.inputs], [first.input_id, second.input_id]
        )
        prepared = self.prepare(first, control)
        with self.assertRaises((ManagedExecutionClientError, TransactionOutcomeUnknownError)):
            prepared.client.submit(
                conversation_id=self.conversation,
                preset_id=self.preset.preset_id,
                preset_revision=self.preset.revision,
                text_blocks=("direct competing intent",),
                idempotency_key=execution.admission.identity(),
            )
        self.assertFalse(self.calls.exists())
        accepted = self.promote(prepared).accepted
        self.assertFalse(accepted["duplicate"])
        self.human.sign_out()
        with self.assertRaises(ManagedClientError):
            asyncio.run(self.queue.list(self.conversation))
        summary, custody = self.finish(prepared, accepted)
        self.assertEqual((summary["state"], custody.custody_state), ("completed", "settled"))
        self.verify_central(accepted["assignment"])
        self.login()
        duplicate = self.promote(prepared).accepted
        self.assertTrue(duplicate["duplicate"])
        self.assertIsNone(duplicate["assignment"])
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.finish(prepared, duplicate)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.verify_central(accepted["assignment"])
        from branespace.app.services.agents.runs.managed.custody import _session

        with _session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            retained = store.get(custody.custody_id, local_principal_id=principal)
            self.assertEqual(retained.custody_state, "settled")
            self.assertEqual(retained.unknown_phases, ())
        page = asyncio.run(self.queue.list(self.conversation))
        self.assertEqual([value.input_id for value in page.inputs], [second.input_id])
        second_prepared = self.prepare(second, self.resume())
        second_accepted = self.promote(second_prepared).accepted
        summary, custody = self.finish(second_prepared, second_accepted)
        self.assertEqual((summary["state"], custody.custody_state), ("completed", "settled"))
        self.verify_central(second_accepted["assignment"], job_count=2)
        physical_calls = self.calls.read_text().splitlines()
        self.assertEqual(len(physical_calls), 2)
        self.assertIn("first queued private goal", physical_calls[0])
        self.assertNotIn("second queued private goal", physical_calls[0])
        self.assertIn("second queued private goal", physical_calls[1])
        self.assertEqual(asyncio.run(self.queue.list(self.conversation)).inputs, [])

    def test_lost_promotion_ack_keeps_one_custody_and_never_reprepares_or_executes(self):
        item = self.enqueue("unacknowledged queued private goal")
        control = self.resume()
        prepared = self.prepare(item, control)
        original = self.queue_endpoint.promote
        committed = []

        def lost_ack(**arguments):
            committed.append(original(**arguments))
            raise ManagedEndpointError("outcome_unknown")

        with (
            patch.object(self.queue_endpoint, "promote", lost_ack),
            self.assertRaises(ManagedClientError) as failure,
        ):
            self.promote(prepared)
        self.assertEqual(failure.exception.code, "outcome_unknown")
        prepared.observe_unknown()
        self.assertEqual(len(committed), 1)
        self.assertFalse(self.calls.exists())
        with self.assertRaises(LocalOriginCustodyUnavailable):
            prepare_managed_input(
                home=self.origin_home,
                storage_provider=self.origin_storage,
                context=self.context,
                node_binding=self.binding,
                detail=prepared.detail,
                control_revision=control.control.revision,
                enrollment_event_id=control.node.enrollment_event_id,
                vault=self.vault,
            )
        duplicate = self.promote(prepared).accepted
        self.assertTrue(duplicate["duplicate"])
        self.assertIsNone(duplicate["assignment"])
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.finish(prepared, duplicate)
        self.assertFalse(self.calls.exists())
        from branespace.app.services.agents.runs.managed.custody import _session

        with _session(self.origin_home, storage_provider=self.origin_storage) as (
            principal,
            store,
            _registry,
            _scope,
        ):
            retained = store.list_unresolved(local_principal_id=principal)
            self.assertEqual(len(retained), 1)
            self.assertIsNone(retained[0].assignment)
            self.assertFalse(retained[0].engine_entered)
            self.assertIn("submission", retained[0].unknown_phases)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            turn = session.turns.get(committed[0]["accepted"]["turn_id"])
            self.assertEqual(turn.state, "running")
            fact = session.pending_inputs.get(self.conversation, item.input_id, scope=scope)
            self.assertEqual(fact.record.turn_id, turn.turn_id)
            self.assertEqual(fact.record.state, "running")
        with self.origin_storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())


class SQLiteManagedQueueExecutionTests(ManagedQueueExecutionContract, unittest.TestCase):
    prepare_storage = execution.admission.SQLiteManagedTurnAdmissionTests.prepare_storage


class ManagedContextualQueueExecutionContract(ManagedQueueExecutionContract):
    contextual_execution = True

    def setUp(self):
        from datetime import UTC, datetime

        from branespace.app.services.artifacts.private import import_private_artifact
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnAttachment,
        )

        super().setUp()
        self.content = b"Synthetic queued measurement, 37 knots.\n" * 9000
        with (
            self.provider.session() as session,
            self.handle.admission(session),
            session.transaction() as scope,
        ):
            imported = import_private_artifact(
                session=session,
                scope=scope,
                principal=self.authority.principal_scope,
                stamp=self.handle.stamp,
                objects=LocalObjectStore(root=self.home / "objects"),
                now=datetime.now(UTC),
                operation_id=execution.admission.identity(),
                content=self.content,
                display_name="queued.txt",
                media_type="text/plain",
            )["artifact"]
        self.attachment = AgentSessionTurnAttachment(
            position=1,
            artifact_id=imported["artifact_id"],
            artifact_version_id=imported["version_id"],
            content_object_id=imported["content_object_id"],
            display_name="queued.txt",
            media_type="text/plain",
            size_bytes=len(self.content),
        )

    def material_fields(self):
        from dataclasses import asdict

        return {
            "attachments": [asdict(self.attachment)],
            "attachment_egress_confirmed": True,
            "attachment_recipient_digest": self.execution_endpoint.contracts.contextual.model_authority_scope.digest,
        }

    def test_recipient_preview_is_private_and_confirmation_is_exact(self):
        from branespace.app.runtime.managed.queue import InputRecipient

        recipient = asyncio.run(
            self.queue_client(self.node_authorization).recipient(
                self.conversation,
                preset_id=self.preset.preset_id,
                preset_revision=self.preset.revision,
            )
        )
        self.assertEqual(
            recipient.recipient_digest, self.material_fields()["attachment_recipient_digest"]
        )
        self.assertEqual(
            recipient.model_authority_scope["model"]["model_id"],
            self.execution_endpoint.contracts.contextual.selected_model_id,
        )
        with self.assertRaises(ValueError):
            InputRecipient.model_validate(
                recipient.model_dump() | {"recipient_digest": "sha256:" + "0" * 64}
            )
        with self.assertRaises(ManagedClientError):
            asyncio.run(
                self.queue_client(self.node_authorization).recipient(
                    execution.admission.identity(),
                    preset_id=self.preset.preset_id,
                    preset_revision=self.preset.revision,
                )
            )
        with self.assertRaises(ManagedClientError) as refused:
            asyncio.run(
                self.queue_client(self.node_authorization).enqueue(
                    self.conversation,
                    input_id=execution.admission.identity(),
                    preset_id=self.preset.preset_id,
                    preset_revision=self.preset.revision,
                    text_blocks=["Do not disclose to a changed recipient"],
                    **(
                        self.material_fields()
                        | {"attachment_recipient_digest": "sha256:" + "0" * 64}
                    ),
                )
            )
        self.assertEqual(refused.exception.code, "conflict")
        self.assertFalse(self.calls.exists())

    def changed_recipient(self, facts):
        from dataclasses import replace

        from branespace.kernel.domain.agents.runs.agent_run_contracts import (
            AgentRunAuthorityScope,
            AgentRunBinding,
        )
        from branespace.kernel.domain.models.model_inference_authority import (
            ModelInferenceAuthorityScope,
        )
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        payload = to_json_compatible(facts.model_authority_scope.payload)
        payload["data_egress"]["class"] = "local_network"
        model = ModelInferenceAuthorityScope.from_payload(payload)
        binding_payload = to_json_compatible(facts.binding.payload)
        binding_payload["model_provider"]["data_egress_class"] = "local_network"
        binding_payload["model_authority_scope_digest"] = model.digest
        binding = AgentRunBinding.from_payload(binding_payload)
        authority = AgentRunAuthorityScope.from_parts(
            agent_provider_id=facts.agent_provider_id,
            agent_provider_plugin_id=facts.agent_provider_plugin_id,
            model_authority_scope=model,
            binding=binding,
            execution_profile=facts.execution_profile,
        )
        return replace(
            facts, binding=binding, authority_scope=authority, model_authority_scope=model
        )

    def test_changed_runtime_recipient_refuses_promotion_before_material_release(self):
        from branespace.app.services.agents.runs.managed import queue as promotion

        item = self.enqueue("Wait with exact recipient confirmation")
        prepared = self.prepare(item, self.resume())
        changed = self.changed_recipient(self.execution_endpoint.contracts.contextual)
        with (
            patch.object(
                promotion, "require_managed_runtime_contracts_current", return_value=changed
            ),
            self.assertRaises(ManagedClientError),
        ):
            self.promote(prepared)
        current = asyncio.run(
            self.queue_client(self.node_authorization).detail(self.conversation, item.input_id)
        )
        self.assertEqual(current.input.state, "pending")
        self.assertIsNone(current.input.turn_id)
        self.assertFalse(self.calls.exists())

    def test_edited_intent_keeps_exact_material_and_one_canonical_completion(self):
        import base64

        item = self.enqueue("first attachment prompt")
        changed = asyncio.run(
            self.queue.edit(
                self.conversation,
                item.input_id,
                expected_revision=item.revision,
                text_blocks=["edited attachment prompt"],
            )
        ).input
        prepared = self.prepare(changed, self.resume())
        self.assertEqual(prepared.detail.command.attachments, self.material_fields()["attachments"])
        self.assertTrue(prepared.detail.command.attachment_egress_confirmed)
        accepted = self.promote(prepared).accepted
        self.assertGreater(len(json.dumps(accepted)), 262_144)
        summary, custody = self.finish(prepared, accepted)
        self.assertEqual((summary["state"], custody.custody_state), ("completed", "settled"))
        self.verify_central(accepted["assignment"])
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        block = next(block for block in calls[0]["input"] if block["type"] == "artifact")
        self.assertEqual(base64.b64decode(block["data"]), self.content)
        self.assertIn("edited attachment prompt", json.dumps(calls[0]))
        for provider in (self.provider, self.origin_storage):
            with provider.session(readonly=True) as session, session.read_snapshot():
                self.assertNotIn(
                    block["data"], repr([event.payload for event in session.events.list_events()])
                )
        self.assertEqual(asyncio.run(self.queue.list(self.conversation)).inputs, [])

    def test_old_text_contract_cannot_read_or_promote_contextual_intent(self):
        old = ManagedQueueClient(
            self.human,
            node_authorization=self.node_authorization,
            node_id=self.node.node_id,
            node_revision=self.node.revision,
        )
        item = self.enqueue("private contextual intent")
        prepared = self.prepare(item, self.resume())
        for operation in (
            lambda: old.detail(self.conversation, item.input_id),
            lambda: old.promote(
                self.conversation, item.input_id, payload=prepared.promotion_payload()
            ),
        ):
            with self.assertRaises(ManagedClientError) as error:
                asyncio.run(operation())
            self.assertEqual(error.exception.code, "upgrade_required")
        self.assertFalse(self.calls.exists())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
        self.assertEqual(
            asyncio.run(self.queue.detail(self.conversation, item.input_id)).input.state, "pending"
        )

    def test_assignment_substitution_is_rejected_before_engine_entry(self):
        from copy import deepcopy

        item = self.enqueue("exact queued material")
        prepared = self.prepare(item, self.resume())
        accepted = self.promote(prepared).accepted
        substituted = deepcopy(accepted)
        from branespace.app.services.agents.runs.managed.wire import decode_facts, encode_facts

        changed = deepcopy(accepted)
        changed["assignment"]["facts"] = encode_facts(
            self.changed_recipient(decode_facts(changed["assignment"]["facts"]))
        )
        with self.assertRaises(TransactionOutcomeUnknownError):
            prepared.client.admit_assignment(
                changed,
                text_blocks=prepared.detail.command.text_blocks,
                attachments=prepared.detail.command.attachment_selections(),
                attachment_recipient_digest=prepared.detail.command.attachment_recipient_digest,
            )
        substituted["assignment"]["request"]["attachments"][0]["display_name"] = "replaced.txt"
        with self.assertRaises((ManagedExecutionClientError, TransactionOutcomeUnknownError)):
            self.finish(prepared, substituted)
        self.assertFalse(self.calls.exists())
        self.assertFalse(prepared.prepared.custody.record.engine_entered)
        self.assertIn("submission", prepared.prepared.custody.record.unknown_phases)

    def test_remote_enqueue_requires_consent_and_private_exact_version(self):
        from datetime import UTC, datetime

        from branespace.app.runtime.managed.queue import InputEnqueued
        from branespace.app.services.artifacts.private import import_private_artifact

        with self.provider.session() as session, session.transaction() as scope:
            other = registry_for_session(session).provision(
                ExternalIdentityKey("work", self.issuer.url, "other-teammate"),
                actor_id="local.node.operator",
                scope=scope,
            )
            foreign = import_private_artifact(
                session=session,
                scope=scope,
                principal=other.principal_scope,
                stamp=self.handle.stamp,
                objects=LocalObjectStore(root=self.home / "objects"),
                now=datetime.now(UTC),
                operation_id=execution.admission.identity(),
                content=self.content,
                display_name="private.txt",
                media_type="text/plain",
            )["artifact"]
        material = self.material_fields()["attachments"][0]
        for fields in (
            {"attachments": [material], "attachment_egress_confirmed": False},
            {
                "attachments": [material | {"artifact_id": execution.admission.identity()}],
                "attachment_egress_confirmed": True,
            },
            {
                "attachments": [
                    material
                    | {
                        "artifact_id": foreign["artifact_id"],
                        "artifact_version_id": foreign["version_id"],
                    }
                ],
                "attachment_egress_confirmed": True,
            },
            {
                "attachments": [material, material | {"position": 2}],
                "attachment_egress_confirmed": True,
            },
        ):
            with self.subTest(fields=tuple(fields)), self.assertRaises(ManagedClientError) as error:
                asyncio.run(
                    self.human._queue_authenticated(
                        "POST",
                        f"/conversations/{self.conversation}/inputs",
                        InputEnqueued,
                        contextual=True,
                        node_authorization=self.node_authorization,
                        body={
                            "input_id": execution.admission.identity(),
                            "node_id": self.node.node_id,
                            "node_revision": self.node.revision,
                            "preset_id": self.preset.preset_id,
                            "preset_revision": self.preset.revision,
                            "text_blocks": ["private file"],
                            **(self.material_fields() | fields),
                        },
                    )
                )
            self.assertIn(error.exception.code, {"invalid_request", "conflict"})
        self.assertEqual(asyncio.run(self.queue.list(self.conversation)).inputs, [])
        self.assertFalse(self.calls.exists())

    def test_missing_material_at_promotion_leaves_input_pending_without_turn(self):
        from branespace.kernel.domain.substrate.objects import ObjectId

        item = self.enqueue("material lost after enqueue")
        prepared = self.prepare(item, self.resume())
        LocalObjectStore(root=self.home / "objects").delete(
            ObjectId(self.attachment.content_object_id)
        )
        with self.assertRaises(ManagedClientError):
            self.promote(prepared)
        detail = asyncio.run(self.queue.detail(self.conversation, item.input_id))
        self.assertEqual((detail.input.state, detail.input.turn_id), ("pending", None))
        self.assertFalse(self.calls.exists())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())


class SQLiteManagedContextualQueueExecutionTests(
    ManagedContextualQueueExecutionContract, unittest.TestCase
):
    prepare_storage = execution.admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedContextualQueueExecutionTests(
    ManagedContextualQueueExecutionContract, unittest.TestCase
):
    prepare_storage = execution.admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedQueueExecutionTests(ManagedQueueExecutionContract, unittest.TestCase):
    prepare_storage = execution.admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLOriginManagedQueueExecutionTests(ManagedQueueExecutionContract, unittest.TestCase):
    """Native PostgreSQL origin custody with an independently composed service."""

    prepare_storage = execution.admission.SQLiteManagedTurnAdmissionTests.prepare_storage
    prepare_origin_storage = (
        execution.PostgreSQLOriginManagedExecutionHttpTests.prepare_origin_storage
    )
