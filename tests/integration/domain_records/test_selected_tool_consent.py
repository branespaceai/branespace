"""Remembered consent through installed tools and either native Core store."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    RememberedConsentManagementOutcomeUnknown,
    RememberedToolConsentService,
)
from branespace.app.services.extensions.domain_records import tool_service
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.integration.domain_records.selected_tool_fixture import (
    SelectedRecordToolFixture,
    insert_contact,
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
