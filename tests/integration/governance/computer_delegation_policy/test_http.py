"""Authenticated capability policy lifecycle, canonical revisions, and failure handling."""

import asyncio
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.governance.computer_delegation_policy import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyConflict,
    ComputerDelegationPolicyRejected,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    computer_delegation_policy_from_value,
    computer_delegation_policy_schema,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

PATH = "/api/v1/computer-delegation-policy"
HEADERS = {"Authorization": "Bearer disposable-policy-authority"}
BASELINE = {
    "maximum_computer_allowance": 16,
    "maximum_delegation_lifetime_seconds": 1800,
}
CUSTOM = {
    "maximum_computer_allowance": 42,
    "maximum_delegation_lifetime_seconds": 7200,
}


class ComputerDelegationPolicyHttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        initialize_selected_core(self.home)
        self.selected = self.enterContext(select_core_storage(self.home))
        self.provider = self.selected.conversation_storage()
        self.endpoint = AppComputerDelegationPolicyEndpoint(storage_provider=self.provider)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            computer_delegation_policy_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def put(self, values, revision=None):
        return self.client.put(
            PATH, headers=HEADERS, json={"expected_revision": revision, "policy": values}
        )

    def events(self):
        with closing(connect_readonly_database(database_path(self.home))) as db:
            return tuple(
                db.execute(
                    "SELECT event_type, payload_json FROM events "
                    "WHERE event_type = 'kernel.setting.set' ORDER BY sequence"
                )
            )

    def test_absent_read_is_pure_and_save_survives_fresh_endpoint_and_cas(self):
        response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_id": "computer.delegation.policy.v1",
                "revision": None,
                "capability_name": "computer.execute",
                "authority_profile_id": "computer.execute.policy.run_delegated.v1",
                "policy": BASELINE,
                "policy_schema": computer_delegation_policy_schema(),
            },
        )
        self.assertEqual(self.events(), ())
        saved = self.put(CUSTOM)
        self.assertEqual(saved.status_code, 200, saved.text)
        revision = saved.json()["revision"]
        self.assertGreater(revision, 0)
        with select_core_storage(self.home) as reopened:
            recovered = AppComputerDelegationPolicyEndpoint(
                storage_provider=reopened.conversation_storage()
            ).inspect()
        self.assertEqual((recovered.revision, recovered.policy), (revision, CUSTOM))
        self.assertEqual(self.put(BASELINE).status_code, 409)
        self.assertEqual(self.put(CUSTOM, revision).json(), saved.json())
        self.assertEqual(len(self.events()), 1)
        replaced = self.put(BASELINE, revision)
        self.assertEqual(replaced.status_code, 200)
        self.assertGreater(replaced.json()["revision"], revision)
        self.assertEqual([row[0] for row in self.events()], ["kernel.setting.set"] * 2)
        payload = json.loads(self.events()[-1][1])
        self.assertEqual(
            payload,
            {
                "scope_type": "capability_policy",
                "scope_id": "computer.execute",
                "key": "run_delegated.v1",
                "value": BASELINE,
            },
        )

    def test_policy_schema_is_read_only_and_matches_owner_validation(self):
        response = self.client.get(PATH, headers=HEADERS)
        schema = response.json()["policy_schema"]
        self.assertEqual(schema, computer_delegation_policy_schema())
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(BASELINE))
        self.assertEqual(set(schema["properties"]), set(BASELINE))
        for name, definition in schema["properties"].items():
            self.assertEqual(set(definition), {"type", "title", "description", "minimum"})
            self.assertEqual(definition["type"], "integer")
            self.assertTrue(definition["title"])
            self.assertTrue(definition["description"])
            for value in (definition["minimum"], CUSTOM[name], MAX_EXACT_INTEGER):
                values = BASELINE | {name: value}
                self.assertEqual(computer_delegation_policy_from_value(values).value(), values)
            for value in (
                definition["minimum"] - 1,
                MAX_EXACT_INTEGER + 1,
                True,
                float(definition["minimum"]),
            ):
                values = BASELINE | {name: value}
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ValueError):
                        computer_delegation_policy_from_value(values)
                    self.assertEqual(self.put(values).status_code, 422)

        modified = computer_delegation_policy_schema()
        modified["properties"]["maximum_computer_allowance"]["maximum"] = 100_000
        self.assertEqual(computer_delegation_policy_schema(), schema)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy_schema"], schema)
        self.assertEqual(
            self.client.put(
                PATH,
                headers=HEADERS,
                json={"expected_revision": None, "policy": BASELINE, "policy_schema": modified},
            ).status_code,
            422,
        )
        self.assertEqual(self.put(BASELINE | {"policy_schema": modified}).status_code, 422)
        self.assertEqual(self.events(), ())
        self.assertEqual(self.put(CUSTOM).json()["policy_schema"], schema)

    def test_schema_projection_failure_after_write_stays_unknown(self):
        with patch(
            "branespace.surfaces.http.features.governance.computer_delegation_policy."
            "routes.computer_delegation_policy_schema",
            side_effect=ValueError("unavailable schema projection"),
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)

    def test_production_composition_binds_authenticated_policy_to_selected_home(self):
        from branespace.app.server.application.main import create_server_app

        with (
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="disposable-policy-authority",
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")),
        ):
            app = create_server_app(app_home=self.home)
            with TestClient(app) as client:
                self.assertEqual(client.get(PATH).status_code, 401)
                self.assertEqual(client.put(PATH, content="PRIVATE_NOT_JSON").status_code, 401)
                response = client.get(PATH, headers=HEADERS)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["policy"], BASELINE)
                self.assertIsNone(response.json()["revision"])
                saved = client.put(
                    PATH, headers=HEADERS, json={"expected_revision": None, "policy": CUSTOM}
                )
                self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(
            inspect_computer_delegation_policy(storage_provider=self.provider).policy.value(),
            CUSTOM,
        )
        self.assertEqual(len(self.events()), 1)

    def test_initial_policy_is_saved_and_retired_endpoint_is_absent(self):
        first = self.put(BASELINE).json()
        self.assertIsInstance(first["revision"], int)
        self.assertEqual(
            self.client.get("/api/v1/agent-run-defaults", headers=HEADERS).status_code, 404
        )

    def test_closed_ranges_and_identifiers_reject_before_write(self):
        for update in (
            {"maximum_computer_allowance": True},
            {"maximum_computer_allowance": 0},
            {"maximum_computer_allowance": MAX_EXACT_INTEGER + 1},
            {"maximum_computer_allowance": 1.0},
            {"maximum_delegation_lifetime_seconds": MAX_EXACT_INTEGER + 1},
            {"extra": True},
        ):
            with self.subTest(update=update):
                self.assertEqual(self.put(BASELINE | update).status_code, 422)
        self.assertEqual(self.put(BASELINE, True).status_code, 422)
        self.assertEqual(self.put(BASELINE, 2**53).status_code, 422)
        self.assertEqual(self.events(), ())
        with self.assertRaises(ComputerDelegationPolicyRejected):
            replace_computer_delegation_policy(
                storage_provider=self.provider,
                expected_revision=None,
                policy=BASELINE,
                command_origin="plugin",
            )
        self.assertEqual(self.events(), ())

    def test_authority_precedes_body_and_nonclosed_transport_is_rejected(self):
        with patch.object(
            self.endpoint, "replace", side_effect=AssertionError("untrusted dispatch")
        ):
            self.assertEqual(self.client.put(PATH, content="x" * 20_000).status_code, 401)
        self.assertEqual(
            self.client.get(PATH + "?scope_id=other", headers=HEADERS).status_code, 422
        )
        self.assertEqual(
            self.client.request("GET", PATH, headers=HEADERS, content="{}").status_code, 422
        )
        response = self.client.put(
            PATH,
            headers=HEADERS | {"Idempotency-Key": "unaccepted"},
            json={"expected_revision": None, "policy": BASELINE},
        )
        self.assertEqual(response.status_code, 422)
        raw = json.dumps({"expected_revision": None, "policy": BASELINE})
        duplicate = raw.replace(
            '"expected_revision": null', '"expected_revision": null, "expected_revision": 1'
        )
        self.assertEqual(self.client.put(PATH, headers=HEADERS, content=duplicate).status_code, 400)
        self.assertEqual(
            self.client.put(PATH, headers=HEADERS, content="x" * 20_000).status_code, 413
        )
        self.assertEqual(self.events(), ())

    def test_projection_corruption_never_becomes_policy_or_a_repair_write(self):
        saved = self.put(CUSTOM).json()
        with closing(connect_existing_database(database_path(self.home))) as db:
            db.execute("UPDATE settings SET value_json = ?", (json.dumps(BASELINE),))
        before = self.events()
        read = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(read.status_code, 503)
        self.assertEqual(read.json()["detail"], "computer_delegation_policy_unavailable")
        self.assertEqual(self.put(BASELINE, saved["revision"]).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_concurrent_same_revision_has_one_winner(self):
        barrier = Barrier(2)

        def attempt(allowance):
            barrier.wait()
            try:
                with select_core_storage(self.home) as selected:
                    return replace_computer_delegation_policy(
                        storage_provider=selected.conversation_storage(),
                        expected_revision=None,
                        policy=BASELINE | {"maximum_computer_allowance": allowance},
                        command_origin="local.http",
                    )
            except ComputerDelegationPolicyConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(attempt, 2), pool.submit(attempt, 3)
            values = (a.result(), b.result())
        self.assertEqual(sum(value is not None for value in values), 1)
        self.assertEqual(len(self.events()), 1)

    def test_consistent_invalid_document_is_not_silently_replaced(self):
        self.assertEqual(self.put(BASELINE).status_code, 200)
        invalid = BASELINE | {"maximum_computer_allowance": MAX_EXACT_INTEGER + 1}
        with closing(connect_existing_database(database_path(self.home))) as db:
            # Deliberately corrupt custody below the typed policy service.
            store = SQLiteComputerDelegationPolicyStore(db)
            _, current_revision = store.get_current()
            store.replace(
                expected_revision=current_revision,
                value=invalid,
                require_valid_current=lambda value: None,
            )
            revision = db.execute("SELECT max(sequence) FROM events").fetchone()[0]
        before = self.events()
        self.assertEqual(self.client.get(PATH, headers=HEADERS).status_code, 503)
        self.assertEqual(self.put(BASELINE, revision).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_unknown_commit_is_inspectable_and_never_retried(self):
        real_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain(unit, *, defer_unstarted: bool = False):
            with real_transaction(unit, defer_unstarted=defer_unstarted) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement lost")

        with patch.object(SQLiteUnitOfWork, "transaction", uncertain):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        with select_core_storage(self.home) as selected:
            inspected = inspect_computer_delegation_policy(
                storage_provider=selected.conversation_storage()
            )
        self.assertEqual(inspected.policy.value(), CUSTOM)
        self.assertEqual(self.put(CUSTOM).status_code, 409)
        self.assertEqual(len(self.events()), 1)

    def test_database_or_unconfigured_service_errors_never_fallback(self):
        with patch.object(
            type(self.provider),
            "session",
            side_effect=OSError("synthetic private failure"),
        ):
            response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        with TestClient(
            create_asgi_app(
                services=replace(self.services, computer_delegation_policy_endpoint=None)
            )
        ) as client:
            self.assertEqual(client.get(PATH, headers=HEADERS).status_code, 503)

    def test_invalid_write_acknowledgement_stays_unknown(self):
        saved = self.put(BASELINE).json()
        self.assertIsInstance(saved["revision"], int)
        with patch.object(
            self.endpoint, "replace", return_value=SimpleNamespace(revision=None, policy=BASELINE)
        ):
            response = self.put(BASELINE, saved["revision"])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)

    def test_post_commit_projection_failure_stays_unknown(self):
        operation = replace_computer_delegation_policy

        def lost_projection(**arguments):
            result = operation(**arguments)
            return SimpleNamespace(revision=result.revision, policy=None)

        with patch(
            "branespace.app.server.features.governance.computer_delegation_policy.endpoint."
            "replace_computer_delegation_policy",
            side_effect=lost_projection,
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)
        self.assertEqual(len(self.events()), 1)

    def test_response_encoding_failure_after_commit_stays_unknown(self):
        with patch(
            "branespace.surfaces.http.features.governance.computer_delegation_policy.routes.no_store_model",
            side_effect=RuntimeError("synthetic encoding failure"),
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)

    def test_cancelled_write_acknowledgement_stays_unknown(self):
        operation = self.endpoint.replace

        def cancelled_after_commit(**arguments):
            operation(**arguments)
            raise asyncio.CancelledError

        with patch.object(self.endpoint, "replace", side_effect=cancelled_after_commit):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "computer_delegation_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)
