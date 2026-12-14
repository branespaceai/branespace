"""Remembered consent through installed tools and either native Core store."""

import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    RememberedConsentManagementOutcomeUnknown,
    RememberedConsentManagementUnavailable,
    RememberedToolConsentService,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
)
from branespace.app.services.extensions.domain_records import tool_service
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
    RememberedToolApproval,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_approval.inspection.test_inspection_surfaces import (
    run_cli,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.integration.domain_records.selected_tool_fixture import (
    SelectedRecordToolFixture,
    insert_contact,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.support.http.fakes import FakeAuthorityVerifier

ORIGIN = "http://127.0.0.1:18873"
ROOT = "/api/v1/agent-tools/remembered-approvals"


class SelectedConsentContract(SelectedRecordToolFixture):
    def service(self, **changes):
        return RememberedToolConsentService(**dict(storage_provider=self.reopen()) | changes)

    @contextmanager
    def client(self):
        runtime = self.mounted
        authority = f"app_home:{self.home}"
        identity = dict(
            host_generation_id=runtime.computer_resources.host_generation_id,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=authority,
        )
        registry = InMemoryWebShellPresenterRegistry(**identity)
        self.addCleanup(registry.close)
        presenter = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(registry.handoff_code), **identity
        )
        endpoint = AppFunctionToolWebEndpoint(
            app_home=self.home,
            storage_provider=self.reopen(),
            plugin_source_roots=(self.root,),
            mounted_runtime=runtime,
            remote_catalog=None,
            presenter_registry=registry,
            shell_origin=ORIGIN,
            computer_process_gates=None,
        )
        self.addCleanup(endpoint.close)
        app = create_asgi_app(
            services=replace(
                services(None, verifier=FakeAuthorityVerifier(authority_scope=authority)),
                function_tool_web_endpoint=endpoint,
            )
        )
        self.headers = dict(AUTHORIZATION) | {
            "Origin": ORIGIN,
            "Branespace-Presenter-Session-Id": presenter.presenter_session_id,
        }
        with TestClient(app) as client:
            yield client

    def grant(self):
        self.choices = (b"CONVERSATION",)
        turn = self.run_statements([{"operation": "schema"}])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        (record,) = self.service().list(profile_id=self.preset.preset_id)["approvals"]
        return record

    def revoke_arguments(self, record):
        return dict(
            profile_id=self.preset.preset_id,
            consent_id=record["consent_id"],
            expected_revision=record["revision"],
            command_origin="local.cli",
        )

    def consent_events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(REMEMBERED_TOOL_APPROVAL_EVENT,))

    @contextmanager
    def terminal(self, decision):
        fixture = self
        choices = iter(self.choices)

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                fixture.fail("The eligible tool did not offer conversation consent")

            def present_and_select_exact(self, **values):
                fixture.displays.append(values)
                prefixes = tuple(phrase.split(b" ", 1)[0] for phrase in values["accepted_phrases"])
                fixture.assertEqual(prefixes, (b"APPROVE", b"CONVERSATION", b"DENY"))
                return prefixes.index(next(choices))

        @contextmanager
        def opened():
            yield Terminal()

        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
            "open_local_computer_execution_controlling_terminal",
            side_effect=opened,
        ):
            yield
        self.assertEqual(tuple(choices), ())

    def test_actual_worker_remembers_consent_and_reuses_it_for_a_new_operation(self):
        self.choices = (b"CONVERSATION",)
        turn = self.run_statements([{"operation": "schema"}, insert_contact()])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.read_contacts().records), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            (event,) = session.events.list_events_by_type(
                event_types=(REMEMBERED_TOOL_APPROVAL_EVENT,)
            )
            self.assertEqual(event.payload["record"]["state"], "active")
            self.assertEqual(event.payload["record"]["conversation_id"], turn.conversation_id)
            approvals = session.tool_approvals.list_for_run(turn.run_id)
            self.assertEqual(len(approvals), 2)
            self.assertEqual(sum(approval.remembered for approval in approvals), 1)
        (record,) = self.service().list(profile_id=self.preset.preset_id)["approvals"]
        self.assertEqual(record["consent_id"], event.payload["consent_id"])
        self.assertIsNone(record["connection_binding_digest"])

    def test_http_revocation_during_actual_worker_requires_a_new_choice(self):
        self.choices = (b"CONVERSATION", b"DENY")
        with self.client() as client:

            def revoke():
                query = dict(profile_id=self.preset.preset_id)
                denied = client.get(ROOT, params=query, headers=AUTHORIZATION)
                self.assertGreaterEqual(denied.status_code, 400)
                listed = client.get(ROOT, params=query, headers=self.headers)
                self.assertEqual(listed.status_code, 200, listed.text)
                self.assertEqual(listed.headers["cache-control"], "no-store")
                (record,) = listed.json()["approvals"]
                path = ROOT + "/" + record["consent_id"] + "/revoke"
                body = query | {"expected_revision": record["revision"]}
                self.assertGreaterEqual(
                    client.post(path, json=body, headers=AUTHORIZATION).status_code, 400
                )
                response = client.post(path, json=body, headers=self.headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["state"], "revoked")
                self.assertEqual(
                    client.post(path, json=body, headers=self.headers).json(), response.json()
                )
                return insert_contact()

            turn = self.run_statements([insert_contact(), revoke])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        self.assertEqual(len(self.displays), 2)
        self.assertEqual(len(self.model_responses), 3)
        self.assertEqual(len(self.read_contacts().records), 1)
        (record,) = self.service().list(profile_id=self.preset.preset_id)["approvals"]
        self.assertEqual(record["state"], "revoked")

    def test_another_private_principal_cannot_list_revoke_or_reuse_consent(self):
        record = self.grant()
        retained = self.service()
        retained.list(profile_id=self.preset.preset_id)
        foreign = ConversationStorageContract.provision_scope(self)
        provider = self.reopen()

        class ChangedIdentity:
            @contextmanager
            def session(self, **values):
                with provider.session(**values) as session:
                    identity = replace(
                        session.local_identity.read(),
                        principal_id=foreign.principal_id,
                        private_space_id=foreign.private_space_id,
                    )
                    with patch.object(session.local_identity, "read", return_value=identity):
                        yield session

        other = self.service(storage_provider=ChangedIdentity())
        self.assertEqual(other.list(profile_id=self.preset.preset_id)["approvals"], [])
        with self.assertRaises(RememberedConsentManagementUnavailable):
            other.revoke(**self.revoke_arguments(record))
        with (
            patch.object(retained, "provider", ChangedIdentity()),
            self.assertRaises(RememberedConsentManagementUnavailable),
        ):
            retained.list(profile_id=self.preset.preset_id)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = session.tool_approvals.remembered
            stored = store.get(record["consent_id"])
            self.assertIsNone(store.get(record["consent_id"], principal_scope=foreign))
            self.assertIsNone(
                store.find_active(
                    profile_id=self.preset.preset_id,
                    conversation_id=record["conversation_id"],
                    identity=stored.payload["tool_identity_digest"],
                    principal_scope=foreign,
                )
            )
        self.assertEqual(len(self.consent_events()), 1)

    def test_revocation_commit_acknowledgement_loss_is_unknown_and_never_replayed(self):
        record = self.grant()
        provider = self.reopen()
        committed = []

        class LostAcknowledgement:
            @contextmanager
            def session(self, **values):
                with provider.session(**values) as session:
                    transaction = session.transaction

                    @contextmanager
                    def lose():
                        with transaction() as scope:
                            yield scope
                        committed.append("revocation committed")
                        raise TransactionCommitOutcomeUnknownError("Synthetic acknowledgement loss")

                    with patch.object(session, "transaction", lose):
                        yield session

        with self.assertRaises(RememberedConsentManagementOutcomeUnknown):
            self.service(storage_provider=LostAcknowledgement()).revoke(
                **self.revoke_arguments(record)
            )
        self.assertEqual(committed, ["revocation committed"])
        (reopened,) = self.service().list(profile_id=self.preset.preset_id)["approvals"]
        self.assertEqual(reopened["state"], "revoked")
        before = self.consent_events()
        self.assertEqual(self.service().revoke(**self.revoke_arguments(record)), reopened)
        self.assertEqual(self.consent_events(), before)
        self.assertEqual(len(before), 2)

    def test_revocation_after_derivation_blocks_the_new_operation_and_preserves_history(self):
        self.choices = (b"CONVERSATION",)
        original = FunctionToolOperationApprovals._readback
        revoked = []

        def after_commit(owner, expected):
            result = original(owner, expected)
            if expected.remembered and expected.payload["state"] == "approved" and not revoked:
                service = self.service()
                (record,) = service.list(profile_id=self.preset.preset_id)["approvals"]
                revoked.append(service.revoke(**self.revoke_arguments(record)))
            return result

        with patch.object(FunctionToolOperationApprovals, "_readback", after_commit):
            turn = self.run_statements([{"operation": "schema"}, insert_contact()])
        self.assertEqual(len(revoked), 1)
        self.assertEqual(self.read_contacts().records, ())
        self.assertEqual(len(self.tool_settlements()), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            approvals = session.tool_approvals.list_for_run(turn.run_id)
            derived = [approval for approval in approvals if approval.remembered]
            self.assertEqual(len(derived), 1)
            self.assertEqual(
                session.tool_approvals.remembered.require_operation(derived[0]).payload["state"],
                "active",
            )
            with self.assertRaises(ValueError):
                session.tool_approvals.remembered.require_operation(derived[0], current=True)

    def test_revocation_during_dispatched_work_preserves_that_effect_and_settlement(self):
        create = tool_service.create_domain_record
        committed = []

        def complete_then_revoke(**values):
            result = create(**values)
            service = self.service()
            (record,) = service.list(profile_id=self.preset.preset_id)["approvals"]
            committed.append(service.revoke(**self.revoke_arguments(record)))
            return result

        self.choices = (b"CONVERSATION", b"DENY")
        with patch.object(tool_service, "create_domain_record", complete_then_revoke):
            turn = self.run_statements([insert_contact(), insert_contact()])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        self.assertEqual(len(committed), 1)
        self.assertEqual(len(self.read_contacts().records), 1)
        (settlement,) = self.tool_settlements()
        self.assertEqual(settlement.payload["settlement"], "succeeded")
        self.assertEqual(settlement.payload["effect_certainty"], "confirmed")
        self.assertEqual(len(self.displays), 2)

    def test_failed_publication_rolls_back_consent_and_its_source_approval(self):
        with self.reopen().session() as session:
            store_type = type(session.tool_approvals.remembered)
        publish = store_type.publish
        attempted = []

        def fail(store, **values):
            result = publish(store, **values)
            attempted.append(result.payload["consent_id"])
            raise RuntimeError("Synthetic failure after canonical publication")

        self.choices = (b"CONVERSATION",)
        with patch.object(store_type, "publish", fail):
            turn = self.run_statements([insert_contact()])
        self.assertEqual(len(attempted), 1)
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(self.consent_events(), ())
        self.assertEqual(self.read_contacts().records, ())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=("kernel.agent_tool.operation_approval.transitioned",)
            )
            self.assertFalse(any(e.payload["to_state"] == "approved" for e in events))

    def test_pagination_and_revisions_use_private_canonical_records(self):
        first = self.grant()
        with self.reopen().session() as session, session.transaction() as scope:
            store = session.tool_approvals.remembered
            source = store.get(first["consent_id"])
            for _ in range(51):
                store.publish(
                    scope=scope,
                    record=RememberedToolApproval(source.payload | {"consent_id": str(uuid4())}),
                )
        service = self.service()
        first_page = service.list(profile_id=self.preset.preset_id)
        self.assertEqual(len(first_page["approvals"]), 50)
        last_page = service.list(
            profile_id=self.preset.preset_id, after_id=first_page["next_cursor"]
        )
        self.assertEqual(len(last_page["approvals"]), 2)
        self.assertIsNone(last_page["next_cursor"])
        ids = [r["consent_id"] for page in (first_page, last_page) for r in page["approvals"]]
        self.assertEqual(ids, sorted(set(ids)))
        before = self.consent_events()
        with self.assertRaises(RememberedConsentManagementUnavailable):
            service.revoke(**(self.revoke_arguments(first) | {"expected_revision": 2}))
        self.assertEqual(self.consent_events(), before)

    def test_supplied_provider_history_and_transaction_participants_are_required(self):
        provider = self.reopen()

        class FalseValuedProvider:
            def __bool__(self):
                return False

            def session(self, **values):
                return provider.session(**values)

        selected = FalseValuedProvider()
        service = self.service(storage_provider=selected)
        self.assertEqual(service.list(profile_id=self.preset.preset_id)["approvals"], [])
        self.assertIs(service.provider, selected)
        wrong = replace(
            service._history, identity=replace(service._history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(RememberedConsentManagementUnavailable):
            self.service(expected_history=wrong).list(profile_id=self.preset.preset_id)
        with provider.session() as first, self.reopen().session() as second:
            with first.transaction() as scope, self.assertRaises(TransactionScopeError):
                second.tool_approvals.remembered.revoke(scope=scope, expected=None, now="invalid")
            with patch.object(
                first.tool_approvals, "_remembered", second.tool_approvals.remembered
            ):
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    self.fail("A foreign consent store joined a read snapshot")
                with self.assertRaises(TransactionScopeError), first.transaction():
                    self.fail("A foreign consent store joined a write transaction")

    def test_cli_lists_and_revokes_owned_consent_with_fresh_native_sessions(self):
        record = self.grant()
        common = ["--home", str(self.home), "--profile", self.preset.preset_id]
        selected = SimpleNamespace(conversation_storage=self.reopen, close=lambda: None)
        with (
            patch("branespace.app.cli.main.select_core_storage", return_value=selected),
            patch(
                "branespace.app.cli.commands.agentic.agent_tool_consents.select_core_storage",
                return_value=selected,
            ),
        ):
            for command in (
                ["list", *common],
                ["revoke", record["consent_id"], "--expected-revision", "1", *common],
                ["list", *common],
            ):
                status, stdout, stderr = run_cli(["agent-tools", "remembered-approvals", *command])
                self.assertEqual(status, 0, stderr)
                result = json.loads(stdout)
        self.assertEqual(result["approvals"][0]["state"], "revoked")


class SQLiteSelectedConsentTests(SelectedConsentContract, unittest.TestCase):
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_records(test_profile.SQLiteProfileTests.setUp)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedConsentTests(SelectedConsentContract, unittest.TestCase):
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def setUp(self):
        self.setup_records(test_profile.PostgreSQLProfileTests.setUp)
