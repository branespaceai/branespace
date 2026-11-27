"""Actual host discovery with activated plugins, SQLite, terminal seam and HTTPS wire."""

from __future__ import annotations

import hashlib
import json
import socket as network_socket
import sqlite3
import time
import unittest
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.oauth.discovery_http import _ProbeTransport
from branespace.app.runtime.oauth.metadata_http import OAuthMetadataHttpTransport
from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.app.services.governance.authorizations.ceremony import review as review_module
from branespace.app.services.governance.authorizations.ceremony.review import (
    OAuthDiscoveryOptions,
    OAuthDiscoveryReviewUnavailable,
)
from branespace.app.services.governance.authorizations.custody.pending import OAuthPrivateVault
from branespace.app.services.governance.connections import update_connection
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthPublicMetadataDocument,
)
from tests.contract.authorization.protocol.test_oauth_contracts import frozen
from tests.support.extensions.mcp_gateway import public_dns
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response

from . import test_discovery_sources as source_fixture


def forbidden(*args):
    raise AssertionError("inspection attempted authority")


class PendingVault:
    def __init__(self):
        self.values = {}

    def has_secret(self, ref):
        return ref in self.values

    def store_secret(self, ref, value):
        if ref in self.values:
            raise ValueError("duplicate pending fixture")
        self.values[ref] = value

    def read_secret(self, ref):
        return self.values[ref]

    def delete_secret(self, ref):
        del self.values[ref]


class OAuthDiscoveryScenario:
    @classmethod
    def setUpClass(cls):
        source_fixture.OAuthDiscoverySourceTests.setUpClass.__func__(cls)

    setUp = source_fixture.OAuthDiscoverySourceTests.setUp

    commands_for = source_fixture.OAuthDiscoverySourceTests.commands_for

    new_connection = source_fixture.OAuthDiscoverySourceTests.new_connection

    registration_command = source_fixture.OAuthDiscoverySourceTests.registration_command

    selection_setup = source_fixture.OAuthDiscoverySourceTests.selection_setup

    selected = source_fixture.OAuthDiscoverySourceTests.selected

    resolve = source_fixture.OAuthDiscoverySourceTests.resolve

    review_patch = staticmethod(source_fixture.OAuthDiscoverySourceTests.review_patch)

    selection_patch = staticmethod(source_fixture.OAuthDiscoverySourceTests.selection_patch)

    def captured_provider(self):
        runtime = self.commands._mounted.loading_result_for_host(
            app_home=self.home, source_roots=self.roots
        )
        return sqlite_storage_provider(
            self.home, expected_history=runtime._publication_metadata.history
        )

    def open_attempt(self, source, *, replace_existing=False):
        return discovery.open_oauth_metadata_discovery(
            storage_provider=self.captured_provider(),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            source_id=source.source_brane_id,
            expected_source_revision=source.revision,
            replace_existing=replace_existing,
        )

    @contextmanager
    def presenter(self, *, accept=True, choose=None, during_review=None):
        self.shown = []

        def select(*, snapshot):
            self.shown.append(snapshot)
            return snapshot["options"][0]["option_id"] if choose is None else choose(snapshot)

        def review(*, display, approval):
            self.shown.append((display, approval))
            if during_review is not None:
                during_review(approval)
            return accept

        with (
            patch.object(discovery, "select_oauth_metadata_adapter", side_effect=select),
            patch.object(discovery, "review_oauth_metadata_discovery", side_effect=review),
        ):
            yield

    def inspect(self):
        with closing(connect_existing_database(database_path(self.home))) as db:
            store = SQLiteAuthorizationCeremonyStore(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=forbidden,
                require_presenter_decision=forbidden,
                require_coordinator_start=forbidden,
            )
            return store.get_for_connection(
                self.connection.connection_id,
                "connection.authorization.oauth.authorization_code_pkce.v1",
            )

    def assert_durable_current(self, current, *, history=None):
        """Compare bounded command facts with independently audited history."""
        history = self.inspect() if history is None else history
        for field in (
            "authorization_id",
            "lifecycle",
            "lease",
            "binding",
            "pointer",
            "binding_revision",
            "pointer_revision",
            "disconnect_requested",
        ):
            self.assertEqual(getattr(current, field), getattr(history, field), field)
        for field in (
            "operations",
            "approvals",
            "effects",
            "custody",
            "callbacks",
            "validations",
            "quarantines",
            "disconnects",
        ):
            for item in getattr(current, field):
                self.assertIn(item, getattr(history, field), field)
        self.assertEqual(
            current.initial_operation_id, history.operations[0].record.payload["operation_id"]
        )
        self.assertEqual(
            current.latest_operation_id, history.operations[-1].record.payload["operation_id"]
        )
        self.assertEqual(
            current.maximum_generation,
            max((item.record["generation"] for item in history.custody), default=0),
        )

    def documents(self):
        return (
            {
                "resource": "https://mcp.example/mcp",
                "authorization_servers": ["https://other.example", "https://issuer.example"],
                "unknown_extension": "private-raw-marker",
            },
            {
                "issuer": "https://issuer.example",
                "authorization_endpoint": "https://issuer.example/authorize",
                "token_endpoint": "https://issuer.example/token",
                "response_types_supported": ["code"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "authorization_response_iss_parameter_supported": True,
            },
        )

    @contextmanager
    def network(self, documents=None):
        documents = self.documents() if documents is None else documents
        self.sockets = []

        def connect(pin):
            current = self.inspect()
            self.assertEqual(current.effects[-1].state.stage, "dispatched")
            self.assertEqual(current.approvals[-1].payload["state"], "consumed")
            wire = response(json.dumps(documents[len(self.sockets)]).encode())
            socket = FakeTlsSocket(wire, chunk_size=11)
            self.sockets.append((pin, socket))
            return socket

        def probe(transport):
            transport._require_dispatch()
            return 401, b"", None

        with (
            patch.object(_ProbeTransport, "probe_once", probe),
            # Keep the native storage driver's DNS real. Only OAuth's public
            # HTTPS transport belongs to this simulated network.
            patch(
                "branespace.app.runtime.oauth.metadata_http.socket",
                SimpleNamespace(**(vars(network_socket) | {"getaddrinfo": public_dns})),
            ),
            patch.object(OAuthMetadataHttpTransport, "_open_connection", side_effect=connect),
        ):
            yield

    def _exchange_case(
        self, token, *, vault=None, source=None, replace_existing=False, allow_refresh=False
    ):
        from urllib.parse import parse_qs, urlencode, urlsplit

        from branespace.app.services.governance.authorizations.ceremony import (
            exchange as token_attempt,
        )
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )

        if source is None:
            source, *_ = self.selected()
        self.exchange_source = source
        vault = PendingVault() if vault is None else vault
        urls = []
        with (
            self.presenter(),
            self.network((*self.documents(), token)),
            patch.object(discovery, "review_oauth_ceremony", return_value=True),
            patch.object(
                discovery, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                token_attempt,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch.object(
                discovery.webbrowser, "open", side_effect=lambda url, **_: urls.append(url) or True
            ),
            self.open_attempt(source, replace_existing=replace_existing) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            attempt.approve_ceremony(allow_refresh=allow_refresh)
            attempt.start_browser()
            params = parse_qs(urlsplit(urls[0]).query)
            validated = attempt.accept_callback(
                query=urlencode(
                    {
                        "iss": "https://issuer.example",
                        "state": params["state"][0],
                        "code": "failure-case-code",
                    }
                ).encode(),
                callback_uri=params["redirect_uri"][0],
            )
            result = token_attempt.exchange_authorization_code(attempt, validated)
        self.assert_durable_current(result)
        self.assertEqual(len(self.sockets), 3)
        self.assertEqual(len(self.sockets[-1][1].sent), 1)
        return result, vault

    def assert_lost_commit(self, stage):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        source, *_ = self.selected()
        owner = (
            SQLiteAuthorizationCeremonyStore
            if stage == "consume"
            else AuthorizationMetadataEffectStore
        )
        original = getattr(owner, stage)
        commit = SQLiteUnitOfWork._execute_owned_transaction
        lost_manager = None

        def lose(store, **kwargs):
            nonlocal lost_manager
            result = original(store, **kwargs)
            journal = store if stage == "consume" else store._journal
            lost_manager = journal._transactions
            return result

        def lose_acknowledgement(manager, statement):
            nonlocal lost_manager
            result = commit(manager, statement)
            if manager is lost_manager and statement == "COMMIT":
                lost_manager = None
                raise sqlite3.OperationalError("synthetic_commit_acknowledgement_lost")
            return result

        with (
            self.presenter(),
            self.network(),
            patch.object(SQLiteUnitOfWork, "_execute_owned_transaction", lose_acknowledgement),
            patch.object(owner, stage, lose),
            self.assertRaises(discovery.OAuthDiscoveryOutcomeUnknown) as caught,
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
        current = self.inspect()
        self.assertEqual(current.lifecycle.state, "authorizing")
        self.assertEqual(current.lease.operation_id, caught.exception.operation_id)
        self.assertEqual(current.approvals[-1].payload["state"], "consumed")
        self.assertEqual(len(self.sockets), 1 if stage == "trace" else 0)
        self.assertEqual(len(current.effects), 0 if stage == "consume" else 1)
        if current.effects:
            self.assertEqual(
                current.effects[0].state.stage, "traced" if stage == "trace" else "dispatched"
            )
        with (
            self.presenter(),
            patch("socket.getaddrinfo", side_effect=AssertionError("unknown attempt replayed")),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.open_attempt(source),
        ):
            self.fail("held writer was stolen")
        self.assertEqual(self.inspect(), current)

    def assert_recovery(self, *, replace_existing=False, after_deadline=False):
        from branespace.app.services.governance.authorizations.ceremony import (
            callback as callback_attempt,
        )
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation

        class SimulatedProcessExit(BaseException):
            pass

        vault = PendingVault()
        prior = source = None
        if replace_existing:
            prior, _ = self._exchange_case(
                {
                    "access_token": "private.predecessor",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
            )
            source = self.exchange_source

        def interrupt_publication(**kwargs):
            with (
                patch.object(
                    OAuthCredentialVault,
                    "read_candidate",
                    side_effect=AssertionError("live recovery opened vault"),
                ) as read,
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            ):
                reconciliation.reconcile_oauth_operation(
                    storage_provider=self.captured_provider(),
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.commands._mounted,
                    core_port=8765,
                    operation_id=kwargs["validation"].payload["operation_id"],
                )
            read.assert_not_called()
            raise SimulatedProcessExit

        with (
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "publish_candidate",
                side_effect=interrupt_publication,
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self._exchange_case(
                {
                    "access_token": "private.recovery",
                    "refresh_token": "private.refresh",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
                vault=vault,
                source=source,
                replace_existing=replace_existing,
            )
        interrupted = self.inspect()
        self.assertEqual(interrupted.operations[-1].state.stage, "exchanging")
        self.assertEqual(len(interrupted.validations), 2 if replace_existing else 1)
        self.assertEqual(interrupted.pointer, None if prior is None else prior.pointer)
        self.assertEqual(interrupted.custody[-1].state.status, "written")
        operation_id = interrupted.operations[-1].record.payload["operation_id"]
        with (
            patch.object(
                time,
                "time_ns",
                return_value=(interrupted.operations[-1].record.payload["deadline_epoch_ms"] + 1)
                * 1_000_000,
            )
            if after_deadline
            else nullcontext(),
            patch.object(
                callback_attempt, "OAuthPrivateVault", side_effect=lambda: OAuthPrivateVault(vault)
            ),
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("reconciliation did DNS")),
        ):
            result = reconciliation.reconcile_oauth_operation(
                storage_provider=self.captured_provider(),
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=operation_id,
            )
            self.assertEqual(result.lifecycle.state, "ready")
            audited = self.inspect()
            self.assertEqual(audited.validations, interrupted.validations)
            self.assertEqual(audited.effects, interrupted.effects)
            self.assert_durable_current(result, history=audited)
            self.assertEqual(len(vault.values), 2 if replace_existing else 1)
            with patch.object(
                OAuthCredentialVault,
                "read_candidate",
                side_effect=AssertionError("settled read opened vault"),
            ):
                again = reconciliation.reconcile_oauth_operation(
                    storage_provider=self.captured_provider(),
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.commands._mounted,
                    core_port=8765,
                    operation_id=operation_id,
                )
            self.assertEqual(again, audited)
            self.assert_durable_current(result, history=again)


class OAuthDiscoveryAttemptTests(OAuthDiscoveryScenario, unittest.TestCase):
    def test_actual_two_read_path_keeps_all_candidates_and_cleans_up_without_credentials(self):
        source, *_ = self.selected()
        with self.presenter(), self.network(), self.open_attempt(source) as attempt:
            resource = attempt.read("protected_resource")
            server = attempt.read("authorization_server")
            self.assertEqual(len(resource.payload["public_document"]["authorization_servers"]), 2)
            self.assertEqual(server.payload["public_document"]["issuer"], "https://issuer.example")
            current = self.inspect()
            self.assertEqual(current.lifecycle.state, "authorizing")
            self.assertEqual(
                [e.trace["terminal_state"] for e in current.effects], ["succeeded", "succeeded"]
            )
            self.assertEqual(current.lease.operation_id, attempt.operation_id)
            candidates = current.effects[1].candidates
            proof = attempt.issuer_selection_proof
            self.assertEqual(
                proof.payload["authorization_server_candidates_digest"], candidates.digest
            )
            self.assertEqual(proof.payload["authorization_server_metadata_record"], server.payload)
            self.assertEqual(
                proof.payload["metadata_result_commitment_digest"],
                current.effects[1].trace["private_result_commitment_digest"],
            )
            self.assertEqual(
                tuple(candidates.payload["authorization_servers"]),
                ("https://issuer.example", "https://other.example"),
            )
            self.assertEqual(
                candidates.payload["protected_resource_metadata_record"], resource.payload
            )
            self.assertEqual(
                candidates.payload["metadata_result_commitment_digest"],
                current.effects[0].trace["private_result_commitment_digest"],
            )
            self.assertEqual(
                current.effects[0].record.payload["deadline_epoch_ms"],
                current.effects[1].record.payload["deadline_epoch_ms"],
            )
        settled = self.inspect()
        self.assertEqual(settled.lifecycle.state, "absent")
        self.assertIsNone(settled.lease.operation_id)
        self.assertEqual(settled.effects[1].candidates, candidates)
        self.assertEqual(len(self.sockets), 2)
        for _, socket in self.sockets:
            self.assertEqual(len(socket.sent), 1)
            self.assertNotIn(b"Authorization:", socket.sent[0])
            self.assertTrue(socket.closed)
        display, approval = self.shown[1]
        self.assertIn(b"https://mcp.example/.well-known/oauth-protected-resource/mcp", display)
        self.assertIn(b"https://issuer.example/.well-known/oauth-authorization-server", display)
        self.assertIn(approval.payload["approval_id"].encode(), display)
        with closing(connect_existing_database(database_path(self.home))) as db:
            persisted = json.dumps(
                [to_json_compatible(e.payload) for e in SQLiteEventStore(db).list_events()],
                sort_keys=True,
            )
        self.assertNotIn("private-raw-marker", persisted)

    def test_replaced_private_document_cannot_authorize_the_second_request(self):
        source, *_ = self.selected()
        with (
            self.presenter(),
            self.network(),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.open_attempt(source) as attempt,
        ):
            document = attempt.read("protected_resource")
            public = to_json_compatible(document.payload["public_document"])
            public["authorization_servers"] = ["https://issuer.example"]
            attempt._resource_document = OAuthPublicMetadataDocument.from_bytes(
                json.dumps(public).encode(),
                metadata_role="protected_resource",
                source_uri=document.payload["source_uri"],
            )
            attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 1)
        settled = self.inspect()
        self.assertEqual(len(settled.effects), 1)
        self.assertEqual(settled.effects[0].trace["terminal_state"], "succeeded")
        self.assertIsNone(settled.lease.operation_id)

    def test_incompatible_bearer_method_and_missing_pkce_end_discovery_without_credentials(self):
        source, *_ = self.selected()
        resource, server = self.documents()
        missing_pkce = dict(server)
        del missing_pkce["code_challenge_methods_supported"]
        for documents, expected_reads in (
            ((resource | {"bearer_methods_supported": ["query"]}, server), 1),
            ((resource, missing_pkce), 2),
        ):
            with (
                self.subTest(reads=expected_reads),
                self.presenter(),
                self.network(documents),
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
                self.open_attempt(source) as attempt,
            ):
                operation_id = attempt.operation_id
                attempt.read("protected_resource")
                attempt.read("authorization_server")
            self.assertEqual(len(self.sockets), expected_reads)
            settled = self.inspect()
            observed = [
                e for e in settled.effects if e.record.payload["operation_id"] == operation_id
            ]
            self.assertEqual(len(observed), expected_reads)
            self.assertTrue(all(e.trace["terminal_state"] == "succeeded" for e in observed))
            self.assertEqual(settled.lifecycle.state, "absent")
            self.assertIsNone(settled.lease.operation_id)

    def test_issuer_proof_window_retains_its_monotonic_cutoff_after_wall_clock_rollback(self):
        source, *_ = self.selected()
        with self.presenter(), self.network(), self.open_attempt(source) as attempt:
            attempt.read("protected_resource")
            attempt.read("authorization_server")
            proof = attempt.issuer_selection_proof
            with (
                patch.object(
                    discovery.time, "monotonic", return_value=attempt._issuer_proof_monotonic_end
                ),
                patch.object(
                    discovery.time,
                    "time_ns",
                    return_value=proof.payload["issued_at_epoch_ms"] * 1_000_000,
                ),
                self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            ):
                _ = attempt.issuer_selection_proof
        self.assertEqual(len(self.sockets), 2)
        self.assertEqual(self.inspect().lifecycle.state, "absent")

    def test_cancel_and_deny_do_no_dns_and_the_next_attempt_reuses_the_authorization_identity(self):
        source, *_ = self.selected()
        with patch("socket.getaddrinfo", side_effect=AssertionError("denial did DNS")):
            with (
                self.presenter(choose=lambda snapshot: None),
                self.assertRaises(discovery.OAuthDiscoveryDeclined),
                self.open_attempt(source),
            ):
                self.fail("cancel entered discovery")
            self.assertIsNone(self.inspect())
            with (
                self.presenter(accept=False),
                self.assertRaises(discovery.OAuthDiscoveryDeclined),
                self.open_attempt(source),
            ):
                self.fail("denial entered discovery")
            first = self.inspect()
            self.assertEqual(first.approvals[-1].payload["state"], "denied")
            self.assertEqual(first.lifecycle.state, "absent")
            self.assertIsNone(first.lease.operation_id)
            with self.presenter(), self.open_attempt(source):
                second = self.inspect()
                self.assertEqual(first.authorization_id, second.authorization_id)
                self.assertEqual(second.lease.generation, first.lease.generation + 1)
                self.assertEqual(
                    second.operations[-1].record.payload["expected_authorization_revision"],
                    first.lifecycle.revision,
                )
        self.assertEqual(len(self.inspect().effects), 0)

    def test_live_parent_change_during_review_rejects_without_a_network_effect(self):
        source, *_ = self.selected()

        def change(approval):
            update_connection(
                storage_provider=self.captured_provider(),
                home=self.home,
                plugin_source_roots=self.roots,
                connection_id=self.connection.connection_id,
                display_name="Changed during discovery review",
                settings={"endpoint": "https://mcp.example/mcp"},
                secret_refs={},
                command_origin="local.cli",
            )

        with (
            self.presenter(during_review=change),
            patch("socket.getaddrinfo", side_effect=AssertionError("stale review did DNS")),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.open_attempt(source),
        ):
            self.fail("stale review consumed")
        current = self.inspect()
        self.assertEqual(current.approvals[-1].payload["state"], "invalidated")
        self.assertIsNone(current.lease.operation_id)
        self.assertEqual(current.effects, ())

    def test_host_options_are_explicit_and_expire_under_wall_clock_rollback(self):
        source, *_ = self.selected()
        inputs = self.resolve(source)
        options = OAuthDiscoveryOptions.prepare(inputs, None)
        for selection in (True, 0, "missing", options.snapshot["snapshot_id"]):
            with self.assertRaises(OAuthDiscoveryReviewUnavailable):
                options.choose(selection)
        with (
            patch.object(review_module.time, "monotonic", return_value=options.monotonic_end + 1),
            patch.object(
                review_module.time,
                "time_ns",
                return_value=options.snapshot["issued_at_epoch_ms"] * 1_000_000,
            ),
            self.assertRaises(OAuthDiscoveryReviewUnavailable),
        ):
            options.choose(options.snapshot["options"][0]["option_id"])
        with patch.object(
            review_module, "value_digest", wraps=review_module.value_digest
        ) as hashes:
            review = options.choose(options.snapshot["options"][0]["option_id"])
        expected = frozen("Frozen terminal discovery review")
        preimages = {
            call.args[0]: to_json_compatible(call.args[1]) for call in hashes.call_args_list
        }
        for name in ("options", "request", "owner"):
            protocol = expected[name + "_schema_id"]
            self.assertEqual(sorted(preimages[protocol]), expected[name + "_fields"])
        self.assertEqual(sorted(review.rendering), expected["rendering_fields"])
        for name, actual in (
            ("options", review.approval.payload["options_snapshot_digest"]),
            ("request", review.operation.payload["request_commitment_digest"]),
            ("owner", review.operation.payload["owner_digest"]),
            ("rendering", review.approval.payload["trusted_rendering_digest"]),
        ):
            protocol = expected[name + "_schema_id"]
            encoded = json.dumps(
                {"protocol": protocol, "value": preimages[protocol]},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            if name == "rendering":
                # The canonical contract uses Unicode escapes for controls.
                # This fixture has LF formatting, with no literal backslash-n.
                self.assertNotIn("\\n", preimages[protocol]["display_text"])
                encoded = encoded.replace(b"\\n", b"\\u000a")
            self.assertEqual(actual, "sha256:" + hashlib.sha256(encoded).hexdigest(), name)
        changed = replace(review, display=review.display + b"altered")
        with self.assertRaises(OAuthDiscoveryReviewUnavailable):
            changed.require_records(review.operation, review.approval)

    def test_wrong_resource_or_missing_registered_issuer_blocks_the_second_read(self):
        source, *_ = self.selected()
        resource, server = self.documents()
        documents = (resource | {"authorization_servers": ["https://other.example"]}, server)
        with (
            self.presenter(),
            self.network(documents),
            self.assertRaises(discovery.OAuthDiscoveryUnavailable),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(len(self.inspect().effects), 1)
        self.assertEqual(self.inspect().lifecycle.state, "absent")

    def test_repeated_read_and_optional_issuer_response_never_produce_extra_requests(self):
        source, *_ = self.selected()
        resource, server = self.documents()
        with (
            self.presenter(),
            self.network(
                (resource, server | {"authorization_response_iss_parameter_supported": False})
            ),
            self.open_attempt(source) as attempt,
        ):
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt.read("authorization_server")
            attempt.read("protected_resource")
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt.read("protected_resource")
            server = attempt.read("authorization_server")
            self.assertIs(
                server.payload["public_document"]["authorization_response_iss_parameter_supported"],
                False,
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 2)
        self.assertEqual(len(self.inspect().effects), 2)

    def test_changed_issuer_identity_is_rejected_after_second_metadata_read(self):
        source, *_ = self.selected()
        resource, server = self.documents()
        with (
            self.presenter(),
            self.network((resource, server | {"issuer": "https://other.example"})),
            self.open_attempt(source) as attempt,
        ):
            attempt.read("protected_resource")
            with self.assertRaises(discovery.OAuthDiscoveryUnavailable):
                attempt.read("authorization_server")
        self.assertEqual(len(self.sockets), 2)
        self.assertEqual(len(self.inspect().effects), 2)

    def test_lost_consumption_commit_starts_no_network_and_retains_the_owner(self):
        self.assert_lost_commit("consume")

    def test_lost_dispatch_commit_does_no_dns_and_retains_the_marker(self):
        self.assert_lost_commit("dispatch")

    def test_lost_trace_commit_retains_the_result_without_repeating_the_read(self):
        self.assert_lost_commit("trace")

    def test_discovery_cannot_restart_its_budget_for_the_second_read_after_clock_rollback(self):
        source, *_ = self.selected()
        with self.presenter(), self.network(), self.open_attempt(source) as attempt:
            attempt.read("protected_resource")
            first = self.inspect().effects[0].record
            rolled_back_ms = first.payload["deadline_epoch_ms"] - 59999
            later_monotonic = time.monotonic() + 61
            second_denied = False
            with (
                patch.object(time, "time_ns", return_value=rolled_back_ms * 1_000_000),
                patch.object(time, "monotonic", return_value=later_monotonic),
            ):
                try:
                    attempt.read("authorization_server")
                except discovery.OAuthDiscoveryUnavailable:
                    second_denied = True
        self.assertTrue(second_denied, "The second read restarted the expired discovery budget")
        self.assertEqual(len(self.sockets), 1)
        self.assertEqual(len(self.inspect().effects), 1)
        self.assertIsNone(self.inspect().lease.operation_id)
