"""Selected catalog history and exact non-authorizing saved editor coordinates."""

import json
import os
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import Context
from dataclasses import asdict
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.selection import saved_tool_connection_ids
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    CatalogOperationRecord,
    catalog_observed_fact,
)
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.catalog_operations import (
    CatalogBindingRows,
    CatalogCompareAndSetLost,
    CatalogObservationChanged,
    CatalogPersistenceUnavailable,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.catalogs import test_selected_catalog_grants as grants
from tests.integration.extensions.catalogs.test_selected_client_selections import (
    graph_acquisitions,
    write_graph_fixture,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def definition(identity, description="Selected definition"):
    schema = AgentToolArgumentsSchema(
        {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
    )
    return {
        "remote_tool_id": identity,
        "public_name": "Example",
        "public_description": description,
        "arguments_schema_canonical_json": schema.canonical_json,
        "arguments_schema_digest": schema.digest,
    }


def selected(definitions):
    response = McpCatalogReadResponse.from_definitions(definitions)
    return tuple(
        (item["remote_tool_id"], item["definition_digest"])
        for item in json.loads(response.payload["catalog_canonical_json"])
    )


class SelectedCatalogEquivalenceContract:
    def test_selected_catalog_ignores_unselected_add_remove_and_change(self):
        self.prepare()
        chosen, other = definition("chosen"), definition("other")
        original, revision = self.observe(definitions=(chosen, other))
        for definitions in (
            (chosen,),
            (chosen, definition("other", "Changed unselected")),
            (chosen, other, definition("new")),
        ):
            self.fresh_record()
            refreshed, latest = self.observe(definitions=definitions)
            self.assertEqual(
                self.read(
                    "saved_observation_with_readiness",
                    revision,
                    selected_definitions=selected([chosen]),
                ),
                (original, latest, refreshed),
            )
        # Whole-catalog consumers retain their earlier stricter contract.
        with self.assertRaises(CatalogObservationChanged):
            self.read("require_observation_current", original)
        # The contract's largest set is one acquisition, including native
        # drivers whose ordinary short string binds stop at 4 KiB.
        full = [definition(f"tool_{index:03}") for index in range(128)]
        self.fresh_record()
        wide, wide_revision = self.observe(definitions=full)
        self.fresh_record()
        refreshed, latest = self.observe(definitions=full)
        self.assertEqual(
            self.read(
                "saved_observation_with_readiness",
                wide_revision,
                selected_definitions=selected(full),
            ),
            (wide, latest, refreshed),
        )

    def test_selected_catalog_change_and_removal_survive_change_back(self):
        self.prepare()
        chosen = definition("chosen")
        original, revision = self.observe(definitions=(chosen,))
        self.fresh_record()
        self.observe(definitions=(definition("chosen", "Changed permission-relevant description"),))
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                revision,
                selected_definitions=selected([chosen]),
            )
        # A new reviewed selection may start a new lineage; removal then also
        # permanently invalidates that newly selected lineage.
        reviewed_revision = self.events()[-1].sequence
        self.fresh_record()
        self.observe()
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                reviewed_revision,
                selected_definitions=selected([chosen]),
            )
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def test_selected_catalog_rejects_legacy_mismatch(self):
        self.prepare()
        chosen = definition("chosen")
        original, revision = self.observe(definitions=(chosen,))
        with self.reopen().session(readonly=True) as storage:
            module = import_module(type(storage.catalog_operations).__module__)
        create = module.catalog_observed_fact

        def legacy(*args, **kwargs):
            fact = create(*args, **kwargs)
            return {
                key: (1 if key == "schema_version" else value)
                for key, value in fact.items()
                if key not in {"tool_definition_digests", "tool_inventory_digest"}
            }

        self.fresh_record()
        with patch.object(module, "catalog_observed_fact", side_effect=legacy):
            self.observe(definitions=(chosen, definition("unselected")))
        self.fresh_record()
        self.observe(definitions=(chosen,))
        with self.assertRaises(CatalogObservationChanged):
            self.read(
                "saved_observation_with_readiness",
                revision,
                selected_definitions=selected([chosen]),
            )
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def _corrupt_catalog_between_valid_observations(
        self, revision, definitions, change, *, append_valid=True
    ):
        class RollbackFixture(Exception):
            pass

        with (
            self.assertRaises(RollbackFixture),
            self.reopen().session() as storage,
            storage.transaction() as scope,
        ):
            store = storage.catalog_operations
            original = store.historical_observation_at(revision)
            head = storage.events.head_sequence()

            def dispatched():
                record = CatalogOperationRecord(
                    dict(self.record.payload)
                    | {
                        "operation_id": str(uuid4()),
                        "nonce": str(uuid4()),
                    }
                )
                return store.mark_dispatch_started(
                    scope=scope,
                    expected=store.reserve(scope=scope, record=record),
                    dispatched_at_epoch_ms=1_000_001,
                )

            response = McpCatalogReadResponse.from_definitions(definitions)
            fact = catalog_observed_fact(
                dispatched(),
                response=response,
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=None,
            )
            fact.update(change(fact))
            later = (
                catalog_observed_fact(
                    dispatched(),
                    response=response,
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=None,
                )
                if append_valid
                else None
            )
            # Adversarial storage fixture bypasses the closed catalog writer;
            # a later valid observation must not hide this malformed fact.
            for value in (fact, later) if later is not None else (fact,):
                statement = (
                    "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                    "SELECT ?,?,actor_id,source,?,created_at FROM events WHERE sequence=?"
                )
                values = (
                    str(uuid4()),
                    CATALOG_EVENTS[2],
                    json.dumps(value, separators=(",", ":")),
                    storage.events.head_sequence(),
                )
                if type(storage.transactions).__module__.split(".")[2] == "postgresql" and any(
                    type(item) is str and "\0" in item for item in value["tool_definition_digests"]
                ):
                    from psycopg.errors import UntranslatableCharacter

                    # The canonical event's generated JSONB columns reject NUL
                    # at insertion, before this corrupted state can exist.
                    with self.assertRaises(UntranslatableCharacter):
                        write_graph_fixture(storage, statement, values)
                    raise RollbackFixture
                write_graph_fixture(storage, statement, values)
            with patch.object(store, "get", wraps=store.get) as get:
                with self.assertRaises(CatalogPersistenceUnavailable):
                    store.saved_observation_with_readiness(
                        revision, selected_definitions=selected([definitions[0]])
                    )
                # Require this malformed intermediate to be the first rejected
                # journal, rather than merely failing the later fixture graph.
                if type(fact["schema_version"]) is float:
                    # The bounded JSON decoder rejects this primitive before
                    # it can obtain a conflicting operation locator.
                    self.assertEqual(get.call_count, 1)
                else:
                    self.assertEqual(get.call_args.args, (fact["operation_id"],))
            raise RollbackFixture
        self.assertEqual(self.events()[-1].sequence, head)
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def test_selected_catalog_rejects_malformed_intermediate_inventory(self):
        self.prepare()
        definitions = [definition("chosen"), definition("other")]
        _, revision = self.observe(definitions=definitions)
        chosen_hash = selected([definitions[0]])[0][1]
        changes = (
            lambda fact: {
                "tool_definition_digests": list(reversed(fact["tool_definition_digests"]))
            },
            lambda fact: {"tool_definition_digests": [chosen_hash] * 2},
            lambda fact: {"tool_definition_digests": [7, chosen_hash]},
            lambda fact: {
                "tool_definition_digests": ["sha256:" + "1" * 31 + "\0" + "1" * 32, chosen_hash]
            },
            lambda fact: {"accepted_count": "2"},
            lambda fact: {"schema_version": 2.0},
        )
        for change in changes:
            with self.subTest(change=changes.index(change)):
                self._corrupt_catalog_between_valid_observations(revision, definitions, change)

    def test_selected_catalog_rejects_latest_inventory_checksum(self):
        self.prepare()
        chosen = definition("chosen")
        _, revision = self.observe(definitions=(chosen,))
        self._corrupt_catalog_between_valid_observations(
            revision,
            [chosen],
            lambda fact: {"tool_inventory_digest": "sha256:" + "0" * 64},
            append_valid=False,
        )


class SelectedCatalogJournalContract(SelectedCatalogEquivalenceContract):
    expected_commit_cleanup_error = None

    @staticmethod
    def commit_fixture(storage):
        storage._connection.commit()

    initialize = grants.SelectedCatalogGrantContract.initialize
    events = grants.SelectedCatalogGrantContract.events
    new_catalog = grants.SelectedCatalogGrantContract.new_catalog
    new_authority = grants.SelectedCatalogGrantContract.new_authority
    command = grants.SelectedCatalogGrantContract.command
    proof = grants.SelectedCatalogGrantContract.proof

    def no_remote_resolution(self, diagnostic):
        return patch("socket.getaddrinfo", side_effect=AssertionError(diagnostic))

    def prepare(self, *, static=False):
        grants.SelectedCatalogGrantContract.prepare(self, static=static)
        self.review = self.authority.inspect_saved(**self.query)
        fields = {"presenter_proof": self.proof(self.review)} if static else {}
        self.command(self.review, **fields)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            _, connection_revision = storage.connections.get_active_with_event_revision(
                self.connection.connection_id
            )
            grant, grant_revision = storage.scoped_permissions.get_current_with_event_revision(
                **asdict(self.review.grant)
            )
        self.record = CatalogOperationRecord(
            {
                "schema_id": "agent.tool.catalog_operation.v1",
                "schema_version": 1,
                "operation_id": str(uuid4()),
                "authority_scope": grant.authority_scope,
                "risk_class": grant.risk_class.value,
                "connection_id": self.connection.connection_id,
                "connection_revision": connection_revision,
                "grant_event_revision": grant_revision,
                "request_commitment_digest": McpCatalogReadRequest({"schema_version": 1}).digest,
                "issued_at_epoch_ms": 1_000_000,
                "deadline_epoch_ms": 1_060_000,
                "nonce": str(uuid4()),
                "credential_fences": {
                    "credential_revision": None,
                    "access_token_release_seal_digest": None,
                    "credential_use_fence_digest": None,
                },
            }
        )

    def mutate(self, method, **fields):
        with self.reopen().session() as storage, storage.transaction() as scope:
            return getattr(storage.catalog_operations, method)(scope=scope, **fields)

    def read(self, method="get", *args, **kwargs):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            if method == "get" and not args:
                args = (self.record.payload["operation_id"],)
            return getattr(storage.catalog_operations, method)(*args, **kwargs)

    def reserve(self):
        return self.mutate("reserve", record=self.record)

    def dispatch(self, expected):
        return self.mutate(
            "mark_dispatch_started", expected=expected, dispatched_at_epoch_ms=1_000_001
        )

    def observe(self, expected=None, *, definitions=()):
        observed = self.mutate(
            "observe",
            expected=expected or self.dispatch(self.reserve()),
            response=McpCatalogReadResponse.from_definitions(list(definitions)),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=(
                "sha256:" + "a" * 64
                if self.record.payload["authority_scope"]["bearer_response_guard_digest"]
                else None
            ),
        )
        return observed, self.events()[-1].sequence

    def binding(self, observed, revision):
        authority = observed.record.payload["authority_scope"]
        return {
            "binding_id": str(uuid4()),
            "source_class": "remote_mcp",
            "source_id": authority["remote_source_id"],
            "remote_source_binding_digest": authority["remote_source_binding_digest"],
            "remote_client_binding_digest": authority["remote_client_binding_digest"],
            "connection_binding_digest": authority["connection_binding_digest"],
            "observed_catalog_digest": observed.terminal_fact["catalog_digest"],
            "observed_catalog_revision": revision,
        }

    def fresh_record(self):
        self.record = CatalogOperationRecord(
            dict(self.record.payload) | {"operation_id": str(uuid4()), "nonce": str(uuid4())}
        )

    def raw(self, sql, parameters):
        with self.reopen().session() as storage, storage.transaction():
            connection = storage._connection
            native = getattr(connection, "native_for_validation", lambda: connection)()
            if type(native) is not sqlite3.Connection:
                sql = sql.replace("?", "%s")
            connection.execute(sql, parameters)

    def test_real_saved_editor_retains_exact_history_without_network_or_live_authority(self):
        self.prepare()
        with self.no_remote_resolution("journal issued DNS"):
            observed, revision = self.observe()
            self.assertEqual(self.read(), observed)
            self.assertEqual(self.read("historical_observation_at", revision), observed)
            binding = self.binding(observed, revision)
            review = self.authority.inspect_saved(**self.query)
            self.command(review, action="revoke")
            before = self.events()
            self.assertEqual(
                saved_tool_connection_ids(
                    home=self.home, bindings=(binding,), storage_provider=self.reopen()
                ),
                {binding["binding_id"]: self.connection.connection_id},
            )
            self.assertEqual(self.events(), before)

    def test_saved_currentness_hydrates_once_and_public_currentness_reloads(self):
        self.prepare()
        observed, revision = self.observe()
        identity = observed.record.payload["operation_id"]
        reads = (
            ("observation_at", {}),
            ("saved_observation_with_readiness_and_authorization", {}),
            (
                "saved_observation_with_readiness_and_authorization",
                {"readiness_revision": revision},
            ),
        )
        with self.no_remote_resolution("saved currentness issued DNS"):
            for method, fields in reads:
                with (
                    self.subTest(method=method, pinned=bool(fields)),
                    self.reopen().session(readonly=True) as storage,
                    storage.read_snapshot(),
                ):
                    store = storage.catalog_operations
                    with patch.object(store, "get", wraps=store.get) as get:
                        result = getattr(store, method)(revision, **fields)
                    get.assert_called_once_with(identity)
                    self.assertEqual(result if method == "observation_at" else result[0], observed)
                    if method != "observation_at":
                        self.assertEqual(result[1:3], (revision, observed))

            # Detached facts from an earlier observation do not authorize reuse
            # in a new snapshot: this public entry must hydrate independently.
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                store = storage.catalog_operations
                with patch.object(store, "get", wraps=store.get) as get:
                    self.assertEqual(store.require_observation_current(observed), revision)
                get.assert_called_once_with(identity)

    def test_split_saved_lineage_keeps_one_fresh_binding_set(self):
        self.prepare()
        observed, revision = self.observe()
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            store = storage.catalog_operations
            self.assertEqual(
                store.saved_observation_lineage(revision), (observed, revision, observed)
            )
            self.assertIsNone(store.require_saved_observation_authorization(observed))
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            store = storage.catalog_operations
            with meter.enabled(), meter.measure("binding"):
                before = store.saved_binding_guard(observed)
                self.assertEqual(store.saved_binding_guard(observed), before)
                self.assertEqual(
                    storage.connections.get_active_with_event_revision(
                        self.connection.connection_id
                    ),
                    (before.connection, before.connection_revision),
                )
            self.assertIs(type(before), CatalogBindingRows)
            self.assertEqual(before.connection.connection_id, self.connection.connection_id)
        self.assertEqual(
            graph_acquisitions(
                meter,
                "binding",
                "/graph_sets/catalog_bindings.py:",
                "_read_binding_rows",
            ),
            1,
        )
        self.assertEqual(
            graph_acquisitions(
                meter,
                "binding",
                "/governance/connections/store.py:",
                "_read_active_with_event_revision",
            ),
            0,
        )
        saved = self.authority._options.read_selection(**self.query)
        self.authority._options.clear_selection(
            **self.query,
            expected_revision=saved.payload["revision"],
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            after = storage.catalog_operations.saved_binding_guard(observed)
            self.assertIs(type(after), CatalogBindingRows)
            self.assertEqual(after.connection, before.connection)
            self.assertNotEqual(after.heads, before.heads)

    def test_same_writer_raw_binding_change_discards_guard_and_related_connection(self):
        self.prepare()
        observed, _ = self.observe()
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        binding_read_args = (
            meter,
            "writer",
            "/graph_sets/catalog_bindings.py:",
            "_read_binding_rows",
        )
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.reopen().phase_session() as owner,
            owner.admitted_transaction() as (storage, _, _),
            meter.enabled(),
            meter.measure("writer"),
        ):
            store = storage.catalog_operations
            first = store.saved_binding_guard(observed)
            self.assertEqual(store.saved_binding_guard(observed), first)
            before_change = graph_acquisitions(*binding_read_args)
            # Only the SQLite fixture excludes all writers through BEGIN IMMEDIATE.
            self.assertEqual(before_change, 1 if isinstance(self, SQLiteCatalogJournalTests) else 2)
            write_graph_fixture(
                storage,
                "UPDATE connections SET display_name=? WHERE connection_id=?",
                ("Unpublished change", self.connection.connection_id),
            )
            with self.assertRaises(CatalogPersistenceUnavailable):
                store.saved_binding_guard(observed)
            self.assertEqual(graph_acquisitions(*binding_read_args) - before_change, 1)
            with self.assertRaises(ValueError):
                storage.connections.get_active_with_event_revision(self.connection.connection_id)
            raise RuntimeError("fixture rollback")
        self.assertEqual(graph_acquisitions(*binding_read_args), before_change + 1)
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            self.assertEqual(storage.catalog_operations.saved_binding_guard(observed), first)

    def test_interrupted_dispatch_reopens_and_rejection_never_claims_no_request(self):
        self.prepare()
        dispatched = self.dispatch(self.reserve())
        self.assertEqual(self.read(), dispatched)
        self.assertEqual(self.read("latest_for_source", **self.query), dispatched)
        self.assertEqual(self.read("require_dispatch_current", dispatched), dispatched)
        self.command(self.authority.inspect_saved(**self.query), action="revoke")
        before = self.events()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.observe(dispatched)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.read(), dispatched)
        rejected = self.mutate(
            "reject", expected=dispatched, diagnostic_code="authorization_required"
        )
        self.assertTrue(rejected.dispatched)
        self.assertEqual(rejected.state, "rejected")
        with self.assertRaises(ValueError):
            self.dispatch(dispatched)
        self.assertEqual(self.read(), rejected)

    def test_competing_writers_cannot_dispatch_the_same_prefix_twice(self):
        self.prepare()
        reserved = self.reserve()
        before = self.events()
        barrier = threading.Barrier(2)

        def dispatch(_):
            barrier.wait(timeout=10)
            try:
                return self.dispatch(reserved)
            except CatalogCompareAndSetLost:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(dispatch, range(2)))
        self.assertEqual(sum(value is not None for value in results), 1)
        self.assertEqual(len(self.events()), len(before) + 1)
        self.assertEqual(self.read().state, "dispatch_started")

    def test_changed_connection_and_regranted_revision_cannot_consume_old_reservation(self):
        self.prepare()
        reserved = self.reserve()
        review = self.authority.inspect_saved(**self.query)
        self.command(review, action="revoke")
        self.command(self.authority.inspect_saved(**self.query))
        before = self.events()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.read(), reserved)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            _, revision = storage.scoped_permissions.get_current_with_event_revision(
                **asdict(self.record.grant)
            )
        self.record = CatalogOperationRecord(
            dict(self.record.payload) | {"grant_event_revision": revision}
        )
        self.fresh_record()
        reserved = self.reserve()
        update_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection.connection_id,
            display_name="Changed connection",
            settings={"endpoint": "https://different.example/mcp"},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        self.assertEqual(self.read(), reserved)

    def test_invalidated_static_recipient_blocks_currentness_but_keeps_saved_history(self):
        self.prepare(static=True)
        with patch(
            "branespace.bootstrap.adapters.secrets.env.EnvironmentSecretVault.read_secret",
            side_effect=AssertionError("journal resolved a credential"),
        ):
            observed, revision = self.observe()
            self.assertEqual(self.read("require_observation_current", observed), revision)
        self.fresh_record()
        reserved = self.reserve()
        with self.reopen().session() as storage, storage.transaction() as scope:
            acceptance = storage.recipient_acceptance.get(
                static_mcp_recipient_acceptance_id(**self.query)
            )
            storage.recipient_acceptance.invalidate(scope=scope, expected=acceptance)
        before = self.events()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read("require_observation_current", observed)
        self.assertEqual(self.read("historical_observation_at", revision), observed)
        binding = self.binding(observed, revision)
        self.assertEqual(
            saved_tool_connection_ids(
                home=self.home, bindings=(binding,), storage_provider=self.reopen()
            ),
            {binding["binding_id"]: self.connection.connection_id},
        )
        self.assertEqual(self.events(), before)

    def test_equivalent_readiness_does_not_erase_a_later_catalog_mismatch(self):
        self.prepare()
        original, revision = self.observe()
        self.fresh_record()
        refreshed, latest = self.observe()
        self.assertEqual(
            self.read("saved_observation_with_readiness", revision), (original, latest, refreshed)
        )
        self.assertEqual(
            self.read("saved_observation_with_readiness", revision, readiness_revision=revision),
            (original, revision, original),
        )
        schema = AgentToolArgumentsSchema(
            {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        )
        definition = {
            "remote_tool_id": "changed",
            "public_name": "Changed",
            "public_description": "Synthetic test definition",
            "arguments_schema_canonical_json": schema.canonical_json,
            "arguments_schema_digest": schema.digest,
        }
        self.fresh_record()
        self.observe(definitions=(definition,))
        self.fresh_record()
        self.observe()
        for method, argument in (
            ("require_observation_current", original),
            ("saved_observation_with_readiness", revision),
        ):
            with self.subTest(method=method), self.assertRaises(CatalogObservationChanged):
                self.read(method, argument)
        self.assertEqual(self.read("historical_observation_at", revision), original)

    def test_batch_preserves_duplicates_missing_coordinates_and_exact_bounds(self):
        self.prepare()
        observed, _ = self.observe()
        self.fresh_record()
        reserved = self.reserve()
        absent = str(uuid4())
        identities = (
            observed.record.payload["operation_id"],
            absent,
            self.record.payload["operation_id"],
        )
        self.assertEqual(
            self.read("get_many", identities + identities), (observed, None, reserved) * 2
        )
        self.assertEqual(self.read("get_many", (identities[0],) * 64), (observed,) * 64)
        self.assertEqual(self.read("get_many", ()), ())
        for invalid in ([identities[0]], (identities[0],) * 65, ("invalid",)):
            with self.subTest(invalid=type(invalid)), self.assertRaises(ValueError):
                self.read("get_many", invalid)

    def test_graph_corruption_removes_editor_coordinate_and_rebuild_only_restores_metadata(self):
        self.prepare()
        observed, revision = self.observe()
        binding = self.binding(observed, revision)
        identity = self.record.payload["operation_id"]
        before = self.events()
        self.raw("DELETE FROM relations WHERE id = ?", (identity,))
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read("get_many", (identity,))
        self.assertEqual(
            saved_tool_connection_ids(
                home=self.home, bindings=(binding,), storage_provider=self.reopen()
            ),
            {},
        )
        with self.no_remote_resolution("rebuild dispatched"):
            self.assertEqual(self.mutate("rebuild", operation_id=identity), observed)
        self.assertEqual(self.events(), before)
        with self.reopen().session() as storage, storage.transaction():
            relation = storage.relations.get_relation(identity)
            storage.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=relation.relation_type,
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.mutate("rebuild", operation_id=identity)
        self.assertEqual(self.events(), before)

    def test_owned_catalog_reads_retain_only_readonly_graphs_on_mysql(self):
        self.prepare()
        expected, revision = self.observe()
        identity = expected.record.payload["operation_id"]
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        for readonly in (True, False):
            with self.reopen().phase_session(readonly=readonly) as owner:
                phase = owner.admitted_read() if readonly else owner.admitted_transaction()
                with phase as values, meter.enabled():
                    storage = values[0]
                    dialect = type(storage.transactions).__module__.split(".")[2]
                    for method, argument, result in (
                        ("get_many", (identity,), (expected,)),
                        ("historical_observation_at", revision, expected),
                    ):
                        previous = None
                        for index in range(2):
                            window = f"{readonly}:{method}:{index}"
                            with meter.measure(window):
                                actual = getattr(storage.catalog_operations, method)(argument)
                            self.assertEqual(actual, result)
                            self.assertIsNot(actual, result)
                            self.assertIsNot(actual, previous)
                            previous = actual
                            expected_reads = int(index == 0 or not readonly and dialect == "mysql")
                            with self.subTest(readonly=readonly, method=method, index=index):
                                self.assertEqual(
                                    graph_acquisitions(
                                        meter,
                                        window,
                                        "/graph_sets/catalogs.py:",
                                        "_acquire",
                                    ),
                                    expected_reads,
                                )
        self.assertTrue(meter.report()["valid"])

    def test_owned_catalog_writer_refuses_same_head_projection_damage(self):
        self.prepare()
        expected, revision = self.observe()
        identity = expected.record.payload["operation_id"]

        class RollbackFixture(Exception):
            pass

        with self.reopen().phase_session() as owner:
            with (
                self.assertRaises(RollbackFixture),
                owner.admitted_transaction() as (storage, scope, _),
            ):
                checkpoint = storage.transactions.phase_checkpoint(scope)
                head = storage.events.head_sequence()
                self.assertEqual(storage.catalog_operations.get_many((identity,)), (expected,))
                self.assertEqual(
                    storage.catalog_operations.historical_observation_at(revision), expected
                )
                write_graph_fixture(
                    storage,
                    "DELETE FROM relation_participants WHERE relation_id=?",
                    (identity,),
                )
                self.assertEqual(storage.events.head_sequence(), head)
                for method, argument in (
                    ("get_many", (identity,)),
                    ("historical_observation_at", revision),
                ):
                    with (
                        self.subTest(method=method),
                        self.assertRaises(CatalogPersistenceUnavailable),
                    ):
                        getattr(storage.catalog_operations, method)(argument)
                with self.assertRaises(TransactionScopeError):
                    storage.transactions.require_phase_unchanged(scope, checkpoint)
                raise RollbackFixture
            storage.transactions.require_rolled_back(scope)
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            self.assertEqual(storage.events.head_sequence(), head)
            self.assertEqual(storage.catalog_operations.get_many((identity,)), (expected,))
            self.assertEqual(
                storage.catalog_operations.historical_observation_at(revision), expected
            )

    def test_parent_projection_locators_cannot_replace_canonical_revisions(self):
        self.prepare()
        observed, revision = self.observe()
        identity = observed.record.payload["operation_id"]
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            relation = storage.relations.get_relation(identity)
        before = self.events()
        targets = {part.target_id for part in relation.participants}
        wrong_parent = next(event.id for event in before if event.id not in targets)
        for part in relation.participants:
            if part.role not in ("connection", "grant"):
                continue
            with self.subTest(role=part.role):
                # Point at an existing event, but not the canonical parent named
                # by the reservation. Projection IDs are only row locators.
                self.raw(
                    "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND role=?",
                    (wrong_parent, identity, part.role),
                )
                try:
                    for method, args in (
                        ("get", (identity,)),
                        ("get_many", ((identity,),)),
                        ("historical_observation_at", (revision,)),
                    ):
                        with (
                            self.subTest(method=method),
                            self.assertRaises(CatalogPersistenceUnavailable),
                        ):
                            self.read(method, *args)
                finally:
                    self.raw(
                        "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND role=?",
                        (part.target_id, identity, part.role),
                    )
                self.assertEqual(self.read("historical_observation_at", revision), observed)
        self.assertEqual(self.events(), before)

    def test_exact_revision_and_saved_binding_drift_never_guess_a_connection(self):
        self.prepare()
        observed, revision = self.observe()
        binding = self.binding(observed, revision)
        for invalid in (
            True,
            0,
            -1,
            2**63,
            str(revision),
            float(revision),
            revision - 1,
            revision + 1,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(CatalogPersistenceUnavailable):
                self.read("historical_observation_at", invalid)
        for key in (
            "source_id",
            "remote_source_binding_digest",
            "remote_client_binding_digest",
            "connection_binding_digest",
            "observed_catalog_digest",
        ):
            with self.subTest(key=key):
                self.assertEqual(
                    saved_tool_connection_ids(
                        home=self.home,
                        bindings=(binding | {key: "sha256:" + "0" * 64},),
                        storage_provider=self.reopen(),
                    ),
                    {},
                )

    def test_wrong_parent_revision_fails_without_a_partial_journal(self):
        self.prepare()
        before = self.events()
        for field in ("connection_revision", "grant_event_revision"):
            changed = CatalogOperationRecord(dict(self.record.payload) | {field: 1})
            with self.subTest(field=field), self.assertRaises(CatalogPersistenceUnavailable):
                self.mutate("reserve", record=changed)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.read())

    def test_repeated_canonical_transition_is_not_a_rebuild_or_retry(self):
        self.prepare()
        self.dispatch(self.reserve())
        event = self.events()[-1]
        # Corrupt storage directly: normal appends already refuse this duplicate.
        self.raw(
            "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
            "SELECT ?,event_type,actor_id,source,payload_json,created_at FROM events WHERE id=?",
            (str(uuid4()), event.id),
        )
        before = self.events()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.read()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.mutate("rebuild", operation_id=self.record.payload["operation_id"])
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.reserve()
        self.assertEqual(self.events(), before)

    def test_caught_projection_failure_rolls_back_its_savepoint(self):
        self.prepare()
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            store = storage.catalog_operations
            original = store._relations.create_relation

            def fail(**fields):
                original(**fields)
                raise RuntimeError("synthetic graph acknowledgement loss")

            with (
                patch.object(store._relations, "create_relation", fail),
                self.assertRaises(RuntimeError),
            ):
                store.reserve(scope=scope, record=self.record)
            self.assertIsNone(store.get(self.record.payload["operation_id"]))
        self.assertEqual(self.events(), before)

    def test_commit_acknowledgement_loss_keeps_reserved_history_without_dispatch(self):
        self.prepare()
        before = self.events()
        reached = []
        fault = RuntimeError("synthetic commit acknowledgement loss")
        rollback_uncertain, cleanup_error = False, None
        try:
            with self.reopen().session() as storage:
                store = storage.catalog_operations
                original = store._readback

                def lose_acknowledgement(expected):
                    original(expected)
                    self.commit_fixture(storage)
                    reached.append(fault)
                    raise fault

                with (
                    patch.object(store, "_readback", lose_acknowledgement),
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    storage.transaction() as scope,
                ):
                    store.reserve(scope=scope, record=self.record)
                with self.assertRaises(TransactionScopeError):
                    storage.require_rolled_back(scope)
                rollback_uncertain = True
        except TransactionOutcomeUnknownError as error:
            cleanup_error = error
        self.assertTrue(rollback_uncertain)
        self.assertEqual(reached, [fault])
        if self.expected_commit_cleanup_error is None:
            self.assertIsNone(cleanup_error)
        else:
            self.assertIs(type(cleanup_error), TransactionOutcomeUnknownError)
            self.assertEqual(cleanup_error.args, (self.expected_commit_cleanup_error,))
        reserved = self.read()
        self.assertEqual(reserved.state, "reserved")
        self.assertFalse(reserved.dispatched)
        self.assertEqual(len(self.events()), len(before) + 1)
        with self.assertRaises(CatalogCompareAndSetLost):
            self.reserve()
        self.assertEqual(self.read(), reserved)

    def test_foreign_and_late_participant_changes_cannot_escape_the_envelope(self):
        self.prepare()
        before = self.events()
        with self.reopen().session() as first, self.reopen().session(readonly=True) as second:
            self.assertIsNot(first._connection, second._connection)
            self.assertIsNot(first.transactions, second.transactions)
            with patch.object(first, "catalog_operations", second.catalog_operations):
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    pass
                with self.assertRaises(TransactionScopeError), first.transaction():
                    pass
            original = first.catalog_operations
            try:
                with self.assertRaises(TransactionScopeError), first.transaction() as scope:
                    original.reserve(scope=scope, record=self.record)
                    first.catalog_operations = second.catalog_operations
            finally:
                first.catalog_operations = original
            first.require_rolled_back(scope)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.read())

    def test_provider_exit_failure_does_not_publish_a_saved_editor_coordinate(self):
        self.prepare()
        observed, revision = self.observe()
        provider = self.reopen()

        class LostReadAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    yield storage
                raise RuntimeError("synthetic read acknowledgement loss")

        with self.assertRaises(RuntimeError):
            saved_tool_connection_ids(
                home=self.home,
                bindings=(self.binding(observed, revision),),
                storage_provider=LostReadAcknowledgement(),
            )

    def test_disabled_custom_source_blocks_dispatch_without_changing_reserved_history(self):
        self.prepare()
        sources = CustomRemoteSourceCommands(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        source = sources.create(
            connection_id=self.connection.connection_id,
            public_name="Synthetic custom source",
            endpoint_setting_field="endpoint",
            authentication_class="none",
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        ).source
        self.query["source_id"] = source.source_brane_id
        options = self.authority.client_options(**self.query)
        self.authority.save_client_selection(
            **self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
            expected_revision=0,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        review = self.authority.inspect_saved(**self.query)
        self.command(review)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            grant, revision = storage.scoped_permissions.get_current_with_event_revision(
                **asdict(review.grant)
            )
        self.record = CatalogOperationRecord(
            dict(self.record.payload)
            | {
                "authority_scope": grant.authority_scope,
                "risk_class": grant.risk_class.value,
                "grant_event_revision": revision,
            }
        )
        self.fresh_record()
        reserved = self.reserve()
        sources.disable(
            source_brane_id=source.source_brane_id,
            expected_revision=source.revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        before = self.events()
        with self.assertRaises(CatalogPersistenceUnavailable):
            self.dispatch(reserved)
        self.assertEqual(self.read(), reserved)
        self.assertEqual(self.events(), before)


class SQLiteCatalogJournalTests(SelectedCatalogJournalContract, unittest.TestCase):
    setUp = grants.SQLiteCatalogGrantTests.setUp
    reopen = grants.SQLiteCatalogGrantTests.reopen

    @staticmethod
    def commit_fixture(storage):
        # Inject actual acknowledgement loss through the transaction owner's
        # native seam. Direct COMMIT is now correctly denied by its authorizer.
        storage.transactions._execute_owned_transaction("COMMIT")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCatalogJournalTests(SelectedCatalogJournalContract, unittest.TestCase):
    expected_commit_cleanup_error = "PostgreSQL storage cleanup is unconfirmed."

    setUp = grants.PostgreSQLCatalogGrantTests.setUp
    reopen = grants.PostgreSQLCatalogGrantTests.reopen

    def test_native_batch_and_history_are_one_read_and_keep_snapshot_across_commit(self):
        self.prepare()
        first = self.reserve()
        self.fresh_record()
        second, revision = self.observe()
        identities = (first.record.payload["operation_id"], self.record.payload["operation_id"])
        expected = (first, second)
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            with meter.enabled(), meter.measure("batch"):
                self.assertEqual(
                    storage.catalog_operations.get_many(identities * 32), expected * 32
                )
            self.assertEqual(meter.report()["windows"]["batch"]["product"]["execute"], 1)
            with meter.enabled(), meter.measure("history"):
                self.assertEqual(
                    storage.catalog_operations.historical_observation_at(revision), second
                )
            self.assertEqual(meter.report()["windows"]["history"]["product"]["execute"], 1)
            # Commit under a separate root while this exact snapshot stays open.
            with ThreadPoolExecutor(max_workers=1) as pool:
                dispatched = pool.submit(Context().run, self.dispatch, first).result(timeout=30)
            self.assertEqual(storage.catalog_operations.get_many(identities), expected)
        self.assertEqual(self.read("get_many", identities), (dispatched, second))
        self.assertTrue(meter.report()["valid"])

    def test_native_oauth_admission_requires_canonical_authorization(self):
        from tests.contract.tools.remote.test_catalog_operations import record_payload

        record = CatalogOperationRecord(record_payload("oauth_bearer"))
        before = self.events()
        with self.assertRaisesRegex(
            CatalogPersistenceUnavailable, "catalog_operation_persistence_unavailable"
        ):
            self.mutate("reserve", record=record)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.read("get", record.payload["operation_id"]))
