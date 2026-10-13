"""Explicit local catalog authority and recipient review on selected persistence."""

import asyncio
import os
import shutil
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.governance.connections.remote_tools import AppRemoteToolEndpoint
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityConflict,
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.recipient_acceptance import (
    RecipientAcceptanceConflict,
    RecipientAcceptancePersistenceError,
)
from tests.integration.extensions.catalogs import test_selected_client_selections as choices
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.extensions.mcp_gateway.commands import test_recipient_review as recipient
from tools.repository.repository_paths import REPOSITORY_ROOT


class SelectedCatalogGrantContract:
    initialize = choices.SelectedClientSelectionContract.initialize
    events = choices.SelectedClientSelectionContract.events
    new_catalog = choices.SelectedClientSelectionContract.new_catalog
    proof = recipient.StaticRecipientReviewTests.proof

    def prepare(self, *, static=False):
        choices.SelectedClientSelectionContract.prepare(self)
        self.catalog.close()
        asyncio.run(self.mounted.stop())
        caller = "ai.branespace.core.remote_tool_catalog_caller"
        name = "core.remote_tool_catalog_caller"
        shutil.copytree(REPOSITORY_ROOT / "plugins" / name, self.root / name)
        values = dict(
            home=self.home,
            plugin_id=caller,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        install_plugin(plugin_source_roots=(self.root,), **values)
        enable_plugin(**values)
        self.assertTrue(activate_plugin(plugin_source_roots=(self.root,), **values).activated)
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=self.runtime
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.generation = str(uuid4())
        scope = "app_home:" + str(self.home.resolve())
        self.presenters = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=recipient.ORIGIN,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(self.presenters.close)
        self.session = self.presenters.redeem(
            bootstrap=WebShellPresenterBootstrap(self.presenters.handoff_code),
            shell_origin=recipient.ORIGIN,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=self.generation,
        )
        if static:
            self.connection = create_connection(
                home=self.home,
                plugin_source_roots=(self.root,),
                connection_type_id=choices.OWNER + ".static_bearer",
                display_name="Synthetic recipient",
                settings={"endpoint": "https://mcp.example/synthetic"},
                secret_refs={"bearer_token": "env:SYNTHETIC_MCP_NEVER_READ"},
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
            self.query = dict(
                source_id=choices.OWNER + ".source.static_bearer",
                connection_id=self.connection.connection_id,
            )
        self.authority = self.new_authority()
        options = self.authority.client_options(**self.query)
        self.authority.save_client_selection(
            **self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
            expected_revision=0,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def new_authority(self, **kwargs):
        result = RemoteCatalogAuthority(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            monotonic=lambda: self.now[0],
            **({"storage_provider": self.reopen()} | kwargs),
        )
        self.addCleanup(result.close)
        return result

    def command(self, review, *, action="authorize", authority=None, **kwargs):
        return getattr(authority or self.authority, action)(
            **(
                dict(
                    self.query,
                    authority_requirement_id=review.authority_requirement_id,
                    expected_selection_revision=review.selection_revision,
                    expected_grant_revision=review.grant_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.http",
                )
                | kwargs
            )
        )

    def test_actual_public_grant_reopens_and_revokes_without_network(self):
        self.prepare()
        before = self.events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("grant did DNS")):
            review = self.authority.inspect_saved(**self.query)
            self.assertEqual(review.grant_status, "missing")
            self.assertFalse(self.command(review).duplicate)
            reopened = self.new_authority()
            current = reopened.inspect_saved(**self.query)
            self.assertEqual(current.grant_status, "active")
            self.assertEqual(current.grant, review.grant)
            self.assertFalse(self.command(current, action="revoke", authority=reopened).duplicate)
            self.assertEqual(
                reopened.inspect_requirement(
                    authority_requirement_id=current.authority_requirement_id
                ).grant_status,
                "revoked",
            )
        self.assertEqual(len(self.events()), len(before) + 2)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            grant = storage.scoped_permissions.get(**asdict(review.grant))
            self.assertEqual(grant.status.value, "revoked")

    def test_exact_signed_recipient_review_commits_grant_and_consent_without_credentials(self):
        self.prepare(static=True)
        before = self.events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("recipient review did DNS")):
            review = self.authority.inspect_saved(**self.query)
            self.assertEqual(review.grant_status, "missing")
            self.assertNotIn("SYNTHETIC_MCP_NEVER_READ", str(asdict(review)))
            result = self.command(review, presenter_proof=self.proof(review))
            self.assertFalse(result.duplicate)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            consent = storage.recipient_acceptance.get(
                static_mcp_recipient_acceptance_id(**self.query)
            )
            self.assertEqual(storage.recipient_acceptance.require_current(consent), consent)
            self.assertEqual(consent.payload["revision"], 1)
            grant, revision = storage.scoped_permissions.get_current_with_event_revision(
                **asdict(review.grant)
            )
            self.assertEqual(grant.status.value, "active")
            self.assertEqual(
                grant.authority_scope["recipient_confidentiality_acceptance_digest"], consent.digest
            )
            event = storage.events.get_event_at_sequence(revision)
            self.assertEqual(event.id, storage.events.get_event(event.id).id)
        self.assertEqual(len(self.events()), len(before) + 2)
        reread = self.new_authority().inspect_saved(**self.query)
        self.assertEqual(reread.grant, review.grant)
        self.assertEqual(reread.grant_status, "active")

    def record(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.recipient_acceptance.get(
                static_mcp_recipient_acceptance_id(**self.query)
            )

    def test_missing_or_forged_presenter_proof_never_creates_authority(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        before = self.events()
        for proof in (
            None,
            self.proof(review, host_generation_id=str(uuid4())),
            self.proof(review, shell_origin="http://127.0.0.1:8767"),
            self.proof(review, canonical_request_digest="sha256:" + "a" * 64),
            self.proof(review) | {"mac": "hmac-sha256:" + "0" * 64},
        ):
            with self.assertRaises(RemoteCatalogAuthorityUnavailable):
                self.command(review, presenter_proof=proof)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.record())
        self.command(review, presenter_proof=self.proof(review))

    def test_connection_revision_drift_cannot_accept_an_old_review(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        update_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection.connection_id,
            display_name="Changed connection",
            settings=dict(self.connection.settings),
            secret_refs=dict(self.connection.secret_refs),
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        before = self.events()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(review, presenter_proof=self.proof(review))
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.record())

    def test_clearing_saved_selection_prevents_an_issued_recipient_review(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        self.authority.clear_client_selection(
            **self.query,
            expected_revision=1,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        before = self.events()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(review, presenter_proof=self.proof(review))
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.record())

    def test_recipient_store_requires_the_exact_earlier_catalog_grant(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        candidate = self.authority._requirements[review.authority_requirement_id].recipient
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            with self.assertRaises(RecipientAcceptancePersistenceError):
                storage.recipient_acceptance.accept(
                    scope=scope,
                    expected=None,
                    replacement=candidate.record,
                    presenter_origin="web_shell",
                    presenter_decision_proof_digest="sha256:" + "a" * 64,
                    catalog_grant_event_id=candidate.record.payload["connection_event_id"],
                )
            self.assertIsNone(
                storage.recipient_acceptance.get(candidate.record.payload["acceptance_id"])
            )
        self.assertEqual(self.events(), before)
        self.command(review, presenter_proof=self.proof(review))
        self.assertIsNotNone(self.record())

    def test_consumed_nonce_survives_atomic_acceptance_failure(self):
        self.prepare(static=True)
        provider = self.reopen()

        class FailedAcceptance:
            @contextmanager
            def session(self, *, readonly=False):
                with (
                    provider.session(readonly=readonly) as storage,
                    patch.object(
                        storage.recipient_acceptance,
                        "accept",
                        side_effect=RuntimeError("synthetic acceptance failure"),
                    ),
                ):
                    yield storage

        authority = self.new_authority(storage_provider=FailedAcceptance())
        review = authority.inspect_saved(**self.query)
        proof, key = self.proof(review), str(uuid4())
        before = self.events()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(review, authority=authority, presenter_proof=proof, idempotency_key=key)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.record())
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(review, authority=authority, presenter_proof=proof, idempotency_key=key)
        self.assertEqual(self.events(), before)
        fresh = self.authority.inspect_saved(**self.query)
        self.command(fresh, presenter_proof=self.proof(fresh))
        self.assertIsNotNone(self.record())

    def test_provider_exit_after_commit_is_unknown_and_exact_duplicate_never_regrants(self):
        self.prepare(static=True)
        provider = self.reopen()

        class LostAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    yield storage
                if not readonly:
                    raise RuntimeError("synthetic lost grant acknowledgement")

        authority = self.new_authority(storage_provider=LostAcknowledgement())
        review = authority.inspect_saved(**self.query)
        proof, key = self.proof(review), str(uuid4())
        with self.assertRaises(RemoteCatalogAuthorityOutcomeUnknown):
            self.command(review, authority=authority, presenter_proof=proof, idempotency_key=key)
        current = self.authority.inspect_saved(**self.query)
        self.assertEqual(current.grant_status, "active")
        self.command(current, action="revoke")
        before = self.events()
        self.assertTrue(self.command(review, presenter_proof=proof, idempotency_key=key).duplicate)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.authority.inspect_saved(**self.query).grant_status, "revoked")

    def test_partial_commit_keeps_unknown_reservation_without_replay(self):
        self.prepare(static=True)
        provider = self.reopen()

        class PartialCommit:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    append = storage.recipient_acceptance._events.append

                    def lose_acknowledgement(**values):
                        event = append(**values)
                        if values["event_type"] == RECIPIENT_ACCEPTANCE_EVENTS[0]:
                            storage._connection.commit()
                            raise RuntimeError("synthetic partial grant commit")
                        return event

                    with patch.object(
                        storage.recipient_acceptance._events, "append", lose_acknowledgement
                    ):
                        yield storage

        authority = self.new_authority(storage_provider=PartialCommit())
        review = authority.inspect_saved(**self.query)
        proof, key = self.proof(review), str(uuid4())
        with self.assertRaises(RemoteCatalogAuthorityOutcomeUnknown):
            self.command(review, authority=authority, presenter_proof=proof, idempotency_key=key)
        before = self.events()
        self.assertEqual(sum(e.event_type == RECIPIENT_ACCEPTANCE_EVENTS[0] for e in before), 1)
        with self.assertRaises(RemoteCatalogAuthorityOutcomeUnknown):
            self.command(review, presenter_proof=proof, idempotency_key=key)
        self.assertEqual(self.events(), before)

    def test_late_participant_loss_rolls_back_grant_consent_and_receipt(self):
        self.prepare(static=True)
        provider = self.reopen()

        class LostParticipant:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    complete = storage.idempotency.complete

                    def lose(**values):
                        result = complete(**values)
                        storage.recipient_acceptance._connection = object()
                        return result

                    with patch.object(storage.idempotency, "complete", lose):
                        yield storage

        authority = self.new_authority(storage_provider=LostParticipant())
        review = authority.inspect_saved(**self.query)
        before = self.events()
        with self.assertRaises(RemoteCatalogAuthorityUnavailable):
            self.command(review, authority=authority, presenter_proof=self.proof(review))
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.record())
        self.assertEqual(self.authority.inspect_saved(**self.query).grant_status, "missing")

    def test_two_review_owners_share_one_canonical_grant_revision(self):
        self.prepare()
        owners = (self.authority, self.new_authority())
        reviews = tuple(owner.inspect_saved(**self.query) for owner in owners)
        barrier = threading.Barrier(2)

        def authorize(i):
            barrier.wait(timeout=5)
            try:
                return self.command(reviews[i], authority=owners[i])
            except RemoteCatalogAuthorityConflict:
                return None

        before = self.events()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(authorize, (0, 1)))
        self.assertEqual(sum(v is None for v in outcomes), 1)
        self.assertEqual(len(self.events()), len(before) + 1)

    def test_invalidated_consent_needs_new_proof_and_replay_cannot_repair_it(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        proof, key = self.proof(review), str(uuid4())
        self.command(review, presenter_proof=proof, idempotency_key=key)
        accepted = self.record()
        with self.reopen().session() as storage, storage.transaction() as scope:
            invalidated = storage.recipient_acceptance.invalidate(scope=scope, expected=accepted)
            self.assertEqual(
                storage.recipient_acceptance.invalidate(scope=scope, expected=accepted), invalidated
            )
        before = self.events()
        self.assertTrue(self.command(review, presenter_proof=proof, idempotency_key=key).duplicate)
        self.assertEqual(self.record(), invalidated)
        self.assertEqual(self.events(), before)
        with (
            self.reopen().session(readonly=True) as storage,
            storage.read_snapshot(),
            self.assertRaises(RecipientAcceptanceConflict),
        ):
            storage.recipient_acceptance.require_current(accepted)
        fresh = self.authority.inspect_saved(**self.query)
        self.command(fresh, presenter_proof=self.proof(fresh))
        self.assertEqual(self.record().payload["revision"], 3)

    def test_graph_rebuild_restores_only_metadata_and_forged_actor_refuses_read(self):
        self.prepare(static=True)
        review = self.authority.inspect_saved(**self.query)
        self.command(review, presenter_proof=self.proof(review))
        record = self.record()
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            placeholder = "%s" if hasattr(self, "destination") else "?"
            storage._connection.execute(
                "DELETE FROM relations WHERE id=" + placeholder, (record.relation_id,)
            )
            with self.assertRaises(RecipientAcceptancePersistenceError):
                storage.recipient_acceptance.get(record.payload["acceptance_id"])
            self.assertEqual(
                storage.recipient_acceptance.rebuild(
                    scope=scope, acceptance_id=record.payload["acceptance_id"]
                ),
                record,
            )
        self.assertEqual(self.events(), before)
        fact = next(e for e in before if e.event_type == RECIPIENT_ACCEPTANCE_EVENTS[0])
        with self.reopen().session() as storage, storage.transaction():
            storage.events.append(
                event_type=fact.event_type,
                source=fact.source,
                actor_id="foreign.actor",
                payload=fact.payload,
            )
        with self.assertRaises(RecipientAcceptancePersistenceError):
            self.record()

    def test_foreign_recipient_store_and_inexact_event_revision_are_refused(self):
        self.prepare()
        with self.reopen().session() as first, self.reopen().session() as second:
            first.recipient_acceptance = second.recipient_acceptance
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign recipient entered snapshot")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign recipient entered writer")
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertIsNone(storage.events.get_event_at_sequence(2**63 - 1))
            for value in (None, False, 0, -1, "1", 1.5, 2**63):
                with self.assertRaises(ValueError):
                    storage.events.get_event_at_sequence(value)

    def test_actual_http_signed_review_authorizes_and_revokes_selected_grant(self):
        self.prepare(static=True)
        endpoint = AppRemoteToolEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            storage_provider=self.reopen(),
        )
        self.addCleanup(endpoint.close)
        client = http.TestClient(
            http.create_asgi_app(
                services=http.HttpServices(
                    status_service=http.StaticStatusService(http.KernelStatus(checks=())),
                    local_http_command_authority_verifier=http.FakeAuthorityVerifier(allowed=True),
                    remote_tool_endpoint=endpoint,
                )
            ),
            headers=http.AUTHORIZATION,
        )
        self.addCleanup(client.close)
        route = (
            "/api/v1/agent-tool-remote-sources/" + self.query["source_id"] + "/catalog-authority"
        )
        params = {"connection_id": self.connection.connection_id}
        response = client.get(route, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        review = response.json()
        body = dict(
            params,
            authority_requirement_id=review["authority_requirement_id"],
            expected_selection_revision=review["selection_revision"],
            expected_grant_revision=review["grant_revision"],
            idempotency_key=str(uuid4()),
        )
        before = self.events()
        self.assertNotEqual(client.put(route, json=body).status_code, 200)
        self.assertEqual(self.events(), before)
        body["presenter_proof"] = self.proof(
            SimpleNamespace(recipient_review=review["recipient_review"])
        )
        response = client.put(route, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("mac", response.text)
        self.assertIsNotNone(self.record())
        current = client.get(route + "/" + review["authority_requirement_id"], params=params).json()
        revoked = client.request(
            "DELETE",
            route,
            json=dict(
                params,
                authority_requirement_id=review["authority_requirement_id"],
                expected_selection_revision=current["selection_revision"],
                expected_grant_revision=current["grant_revision"],
                idempotency_key=str(uuid4()),
            ),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(
            client.get(route + "/" + review["authority_requirement_id"], params=params).json()[
                "grant_status"
            ],
            "revoked",
        )


class SQLiteCatalogGrantTests(SelectedCatalogGrantContract, unittest.TestCase):
    setUp = choices.SQLiteClientSelectionTests.setUp
    reopen = choices.SQLiteClientSelectionTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCatalogGrantTests(SelectedCatalogGrantContract, unittest.TestCase):
    setUp = choices.PostgreSQLClientSelectionTests.setUp
    reopen = choices.PostgreSQLClientSelectionTests.reopen

    def test_actual_public_grant_reopens_and_revokes_without_network(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_actual_public_grant_reopens_and_revokes_without_network()
        opened.assert_not_called()

    def test_exact_signed_recipient_review_commits_grant_and_consent_without_credentials(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_exact_signed_recipient_review_commits_grant_and_consent_without_credentials()
        opened.assert_not_called()

    def test_actual_http_signed_review_authorizes_and_revokes_selected_grant(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_actual_http_signed_review_authorizes_and_revokes_selected_grant()
        opened.assert_not_called()
