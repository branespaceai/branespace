from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID, uuid4, uuid5

from branespace.app.services.extensions.domain_records import tool_service
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
    core_local_record_storage,
)
from branespace.app.services.extensions.domain_records.commands import (
    DOMAIN_RECORD_CREATE_COMMAND,
    DomainRecordCommandOutcomeUnknown,
)
from branespace.app.services.extensions.domain_records.tool_service import (
    DomainRecordServiceOutcomeUnknown,
    DomainRecordServiceUnavailable,
    prepare_domain_record_service,
    validate_domain_record_service_scope,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.plugin_api.runtime.domain_records.service_v1 import (
    DOMAIN_RECORD_SERVICE_ID,
    DomainRecordServiceV1,
)
from tests.integration.domain_records.external_authority_fixtures import (
    CONNECTION_TYPE_ID,
    MODE_ID,
    RECORD_ID,
    SETTINGS_REVISION,
    _ExternalAuthorityInvocationFixture,
)
from tests.integration.domain_records.external_authority_fixtures import (
    PLUGIN_ID as EXTERNAL_PLUGIN_ID,
)
from tests.integration.domain_records.test_domain_record_commands import (
    PLUGIN_ID,
    RECORD_TYPE_ID,
    _write_plugin,
)
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

_ALL_OPERATIONS = ("describe", "query", "read", "create", "replace", "tombstone")
_ENGINE = "core.fixture_engine"
_ACTOR = "agent.fixture_engine"
_ORIGIN = "agent.tool"


def _scope(record_type=RECORD_TYPE_ID, operations=_ALL_OPERATIONS):
    return {"record_access": [{"record_type_id": record_type, "operations": list(operations)}]}


class _Broker:
    def __init__(self, adapter):
        self.adapter = adapter

    def invoke(self, service_id, payload):
        if service_id != DOMAIN_RECORD_SERVICE_ID:
            raise AssertionError("unexpected service")
        return self.adapter.invoke(payload)


def _open(prepared, *, guard=None):
    effects = []
    invocation_id = str(uuid4())
    adapter = prepared.open(
        invocation_id=invocation_id,
        caller_plugin_id=_ENGINE,
        actor_id=_ACTOR,
        command_origin=_ORIGIN,
        require_current=guard or (lambda: None),
        on_effect=effects.append,
    )
    return adapter, DomainRecordServiceV1(_Broker(adapter)), effects, invocation_id


class DomainRecordToolServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        root = Path(cls.temporary.name)
        cls.home = initialized_home(root)
        cls.sources = root / "sources"
        _write_plugin(cls.sources)
        install_enable_activate_plugin(cls.home, PLUGIN_ID, cls.sources)

    def _prepare(self, *, scope=None, storage_session=None):
        return prepare_domain_record_service(
            home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=None,
            provider_plugin_id=PLUGIN_ID,
            scope=scope or _scope(),
            storage_provider=sqlite_storage_provider(self.home),
            storage_session=storage_session,
        )

    def test_preparation_and_validation_join_the_callers_read_without_retaining_it(self):
        provider = sqlite_storage_provider(self.home)
        with (
            provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(type(provider), "session", side_effect=AssertionError("extra session")),
            patch.object(
                type(provider), "phase_session", side_effect=AssertionError("extra phase")
            ),
        ):
            prepared = self._prepare(storage_session=session)
            prepared.require_current(storage_session=session)
        with self.assertRaises(DomainRecordServiceUnavailable):
            prepared.require_current(storage_session=session)
        prepared.require_current()

    def test_frozen_sdk_descriptor_scope_prepares_the_same_exact_service(self):
        mutable = self._prepare(scope=_scope())
        frozen = self._prepare(scope=freeze_json_like(_scope()))
        self.assertEqual(frozen.fingerprint, mutable.fingerprint)
        self.assertEqual(frozen.authority_descriptor, mutable.authority_descriptor)

    def test_actual_canonical_crud_preserves_engine_actor_and_child_actions(self):
        prepared = self._prepare()
        self.assertEqual(prepared.data_egress_class, "none")
        self.assertEqual(prepared.effect_floor, "non_idempotent_write")
        self.assertEqual(prepared.risk_floor, "high")
        self.assertEqual(prepared.dependencies, (("plugin", PLUGIN_ID),))
        adapter, sdk, effects, invocation = _open(prepared)
        self.addCleanup(adapter.close)
        declaration = sdk.describe()["record_types"][0]
        self.assertEqual(declaration["record_type_id"], RECORD_TYPE_ID)
        self.assertIn("record_schema", declaration)
        self.assertEqual(declaration["record_references"], ())
        self.assertNotIn("manifest_digest", declaration)

        created = sdk.create(
            record_type_id=RECORD_TYPE_ID, document={"title": "From tool", "note": "Original"}
        )
        self.assertEqual(created["result_state"], "created")
        record_id = created["record_id"]
        exact = sdk.read(record_type_id=RECORD_TYPE_ID, record_id=record_id)
        self.assertEqual(exact["document"]["title"], "From tool")
        page = sdk.query(record_type_id=RECORD_TYPE_ID)
        self.assertIn(record_id, [item["record_id"] for item in page["records"]])
        self.assertEqual(page["corpus_revision"], exact["corpus_revision"])
        self.assertNotIn("document", page["records"][0])

        updated = sdk.replace(
            record_type_id=RECORD_TYPE_ID,
            record_id=record_id,
            expected_revision=1,
            document={"title": "From tool", "note": "Changed"},
        )
        self.assertEqual(updated["revision"], 2)
        stale = sdk.replace(
            record_type_id=RECORD_TYPE_ID,
            record_id=record_id,
            expected_revision=1,
            document={"title": "Stale", "note": "Must not write"},
        )
        self.assertEqual(stale["result_state"], "revision_conflict")
        tombstoned = sdk.tombstone(
            record_type_id=RECORD_TYPE_ID, record_id=record_id, expected_revision=2
        )
        self.assertEqual(tombstoned["result_state"], "tombstoned")
        self.assertEqual(effects, ["confirmed", "confirmed", "confirmed"])
        self.assertEqual(adapter.effects[0]["action_id"], invocation)
        self.assertEqual(
            adapter.effects[1]["action_id"],
            str(uuid5(UUID(invocation), DOMAIN_RECORD_SERVICE_ID + ":2")),
        )
        principal = core_local_record_storage(self.home).principal
        with closing(connect_readonly_database(database_path(self.home))) as connection:
            journal = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=CommandIdempotencyScope(
                    command_name=DOMAIN_RECORD_CREATE_COMMAND,
                    command_origin=_ORIGIN,
                    authority_scope=canonical_json_bytes(
                        [
                            f"agent.tool.service:{_ENGINE}:{invocation}",
                            principal.principal_id,
                            principal.private_space_id,
                        ]
                    ).decode("utf-8"),
                    caller_plugin_id=_ENGINE,
                    capability_name=RECORD_TYPE_ID,
                ),
                idempotency_key=invocation,
            )
            self.assertIsNotNone(journal)
            canonical = [
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.payload.get("record_id") == record_id
            ]
        self.assertEqual(len(canonical), 3)
        self.assertEqual({event.actor_id for event in canonical}, {_ACTOR})
        self.assertEqual(canonical[0].payload["action_id"], invocation)

    def test_finite_access_closed_grammar_and_revocation_fail_without_dispatch(self):
        prepared = self._prepare(scope=_scope(operations=("describe", "read")))
        self.assertEqual((prepared.effect_floor, prepared.risk_floor), ("read_only", "low"))
        self.assertNotEqual(prepared.fingerprint, self._prepare().fingerprint)
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        with patch.object(tool_service, "create_domain_record") as create:
            for request in (
                {"operation": "create", "record_type_id": RECORD_TYPE_ID, "document": {}},
                {"operation": "read", "record_type_id": "other.v1", "record_id": str(uuid4())},
                {"operation": "describe", "caller_plugin_id": PLUGIN_ID},
                {"operation": "describe", "authority": "local"},
            ):
                with (
                    self.subTest(request=request),
                    self.assertRaises(DomainRecordServiceUnavailable),
                ):
                    adapter.invoke(request)
            create.assert_not_called()
        adapter.close()
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk.describe()
        self.assertEqual(effects, [])
        with self.assertRaises(DomainRecordServiceUnavailable):
            self._prepare(scope=_scope(record_type="other.v1"))

    def test_uncertain_write_and_confirmed_write_survive_caught_errors(self):
        prepared = self._prepare()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        with (
            patch.object(
                tool_service,
                "create_domain_record",
                side_effect=DomainRecordCommandOutcomeUnknown(),
            ),
            self.assertRaises(DomainRecordServiceOutcomeUnknown),
        ):
            sdk.create(record_type_id=RECORD_TYPE_ID, document={"title": "Unknown", "note": ""})
        self.assertEqual(effects, ["unknown"])

        guard = Mock(side_effect=[None, RuntimeError("private source detail")])
        adapter, sdk, effects, _ = _open(prepared, guard=guard)
        self.addCleanup(adapter.close)
        with self.assertRaisesRegex(
            DomainRecordServiceUnavailable, "^domain_record_service_unavailable$"
        ):
            sdk.create(record_type_id=RECORD_TYPE_ID, document={"title": "Committed", "note": ""})
        self.assertEqual(effects, ["confirmed"])
        self.assertEqual(adapter.effects[0]["certainty"], "confirmed")

    def test_source_switch_is_refused_before_create_or_read(self):
        prepared = self._prepare()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        selected = prepared._source.selected
        with patch.object(
            tool_service,
            "resolve_domain_record_authority",
            return_value=replace(selected, settings_revision="ordinary save"),
        ):
            prepared.require_current()
        changed = replace(selected, mode=replace(selected.mode, id="other"))
        with (
            patch.object(tool_service, "resolve_domain_record_authority", return_value=changed),
            patch.object(tool_service, "create_domain_record") as create,
            patch.object(tool_service, "read_domain_record") as read,
        ):
            with self.assertRaises(DomainRecordServiceUnavailable):
                sdk.create(record_type_id=RECORD_TYPE_ID, document={"title": "Stale", "note": ""})
            with self.assertRaises(DomainRecordServiceUnavailable):
                sdk.read(record_type_id=RECORD_TYPE_ID, record_id=str(uuid4()))
            create.assert_not_called()
            read.assert_not_called()
        self.assertEqual(effects, [])

    def test_scope_is_closed_and_has_no_wildcards(self):
        for scope in ({}, _scope(operations=("*",)), _scope() | {"caller": _ENGINE}):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                validate_domain_record_service_scope(scope)

    def test_rejected_source_inputs_cannot_be_paired_with_original_records_on_retry(self):
        prepared = self._prepare()
        original_inputs = prepared._source_inputs = object()
        changed_inputs = (None, ())
        changed_records = tuple(
            replace(record, declaration_digest="sha256:" + "f" * 64)
            for record in prepared._source.records
        )
        with (
            patch.object(
                tool_service,
                "_list_activated_domain_record_types_from_sources",
                return_value=changed_records,
            ),
            patch.object(
                prepared,
                "_capture",
                side_effect=lambda: prepared._capture_with_sources(changed_inputs),
            ),
        ):
            for _ in range(2):
                with self.assertRaises(DomainRecordServiceUnavailable):
                    prepared.require_current()
                self.assertIs(prepared._source_inputs, original_inputs)


class ExternalDomainRecordToolServiceTests(_ExternalAuthorityInvocationFixture):
    def _prepare_service(self):
        self._patches.enter_context(
            patch.object(
                tool_service, "list_activated_domain_record_types", return_value=self.activated
            )
        )
        self._patches.enter_context(
            patch.object(
                tool_service,
                "resolve_domain_record_authority",
                return_value=ResolvedDomainRecordAuthority(
                    mode=self.authority.mode(MODE_ID), settings_revision=SETTINGS_REVISION
                ),
            )
        )
        return prepare_domain_record_service(
            home=self.app_home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.runtime,
            provider_plugin_id=EXTERNAL_PLUGIN_ID,
            scope=_scope(self.declarations[0].record_type_id),
            vault=self.vault,
            storage_provider=self.storage_provider,
        )

    def test_remote_route_floors_read_and_mutation_use_existing_authority(self):
        prepared = self._prepare_service()
        self.assertFalse(prepared.accepts_binding_fingerprint("sha256:" + "f" * 64))
        self.assertEqual(prepared.data_egress_class, "user_owned_remote")
        self.assertEqual(prepared.risk_floor, "high")
        self.assertIn(("connection_type", CONNECTION_TYPE_ID), prepared.dependencies)
        self.assertEqual(self.vault.read_calls, [])
        self.assertEqual(self.handler_calls, [])
        with patch.object(
            tool_service,
            "inspect_external_domain_record_route",
            wraps=tool_service.inspect_external_domain_record_route,
        ) as inspect:
            prepared.require_current()
            prepared.require_current()
        self.assertEqual(inspect.call_count, 2)
        adapter, sdk, effects, invocation = _open(prepared)
        self.addCleanup(adapter.close)
        record_type = self.declarations[0].record_type_id
        page = sdk.query(record_type_id=record_type)
        self.assertEqual(page["records"][0]["record_id"], RECORD_ID)
        exact = sdk.read(record_type_id=record_type, record_id=RECORD_ID)
        self.assertEqual(exact["document"], {"title": "Alpha title"})
        created = sdk.create(record_type_id=record_type, document={"title": "Alpha title"})
        self.assertEqual(created["result_state"], "created")
        self.assertEqual(self.handler_calls[-1].payload["action_id"], invocation)
        self.assertEqual(effects, ["confirmed"])
        for key in ("authority_scope_digest", "caller_plugin_id", "connection_id"):
            self.assertNotIn(key, self.handler_calls[-1].payload)

    def test_preparation_needs_no_grant_but_dispatch_keeps_source_grant(self):
        self._set_grant(active=False)
        prepared = self._prepare_service()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk.create(
                record_type_id=self.declarations[0].record_type_id,
                document={"title": "Alpha title"},
            )
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(effects, [])

    def test_remote_unknown_is_host_evidence_after_provider_failure(self):
        prepared = self._prepare_service()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        self.behavior = Mock(side_effect=RuntimeError("private remote failure"))
        with self.assertRaises(DomainRecordServiceOutcomeUnknown):
            sdk.create(
                record_type_id=self.declarations[0].record_type_id,
                document={"title": "Alpha title"},
            )
        self.assertEqual(effects, ["unknown"])
        self.assertEqual(len(self.handler_calls), 1)

    def test_same_record_ids_in_replaced_remote_connection_cannot_be_read_or_written(self):
        prepared = self._prepare_service()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        self._create_default_connection("conn_" + "2" * 32)
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk.read(record_type_id=self.declarations[0].record_type_id, record_id=RECORD_ID)
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk.replace(
                record_type_id=self.declarations[0].record_type_id,
                record_id=RECORD_ID,
                expected_revision=1,
                document={"title": "Alpha title"},
            )
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(effects, [])


class GenericApplicationContract:
    """Public declaration/service behavior shared by selected native adapters."""

    def test_cross_owner_record_declaration_identity_collision_is_rejected(self):
        self.prepare_generic_apps(collide_declarations=True)

    def test_settings_absence_creation_and_shared_authority_change_refresh_warm_apps(self):
        from contextlib import ExitStack, closing

        apps = self.prepare_generic_apps()
        with ExitStack() as resources:
            clients = []
            for index in range(2):
                adapter, sdk, _ = apps.open(index)
                resources.enter_context(closing(adapter))
                clients.append(sdk)
                sdk.describe()
                self.assertIsNone(apps.settings(index))
                self.assertIsNone(apps.settings(index))
            created = apps.replace_settings(0, 7)
            self.assertEqual(apps.settings(0).revision, created.revision)
            self.assertEqual(apps.settings(0).settings["precision"], 7)
            self.assertIsNone(apps.settings(1))
            # A settings creation preserves the same local authority contract.
            clients[0].describe()
            clients[1].describe()
            apps.make_shared_private_owner_ambiguous()
            for sdk in clients:
                with self.assertRaises(DomainRecordServiceUnavailable):
                    sdk.describe()

    def test_two_apps_concurrently_reuse_local_action_ids_without_cross_owner_results(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing
        from threading import Barrier

        apps = self.prepare_generic_apps()
        ready, invocation = Barrier(2), str(uuid4())

        def create(index):
            adapter, sdk, _ = apps.open(index, invocation=invocation)
            with closing(adapter):
                ready.wait(timeout=10)
                return sdk.create(
                    record_type_id=apps.type_id(index, apps.SAMPLE),
                    document=apps.document(str(index)),
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(create, index) for index in range(2)]
            results = [future.result(timeout=30) for future in futures]
        self.assertEqual([row["result_state"] for row in results], ["created", "created"])
        self.assertNotEqual(results[0]["record_id"], results[1]["record_id"])
        for index in range(2):
            adapter, sdk, _ = apps.open(index)
            with closing(adapter):
                rows = sdk.query(record_type_id=apps.type_id(index, apps.SAMPLE))["records"]
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["record_id"], results[index]["record_id"])

    def test_record_snapshot_rejects_foreign_identity_and_retired_views(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        apps = self.prepare_generic_apps()
        storage = apps.prepared[0]._storage
        with apps.provider.session(readonly=True) as foreign, storage.snapshot() as session:
            old_identity = session.local_identity
            old_ownership = session.ownership
            with (
                patch.object(old_ownership, "_local_identity", foreign.local_identity),
                self.assertRaises(TransactionScopeError),
            ):
                old_ownership.require_private_scope(storage.principal)
            old_ownership.require_private_scope(storage.principal)
        with storage.snapshot() as current:
            self.assertEqual(
                current.local_identity.read().principal_id, storage.principal.principal_id
            )
            with self.assertRaises(TransactionScopeError):
                old_identity.read()
            with self.assertRaises(TransactionScopeError):
                old_ownership.require_private_scope(storage.principal)

    def test_record_snapshot_rejects_raw_mutation_and_preserves_foreign_scope_validation(self):
        from types import SimpleNamespace

        from branespace.app.services.extensions.domain_records.authority import (
            DomainRecordAuthorityUnavailable,
        )
        from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.substrate.persistence.test_conversation_storage import (
            ConversationStorageContract,
        )

        apps = self.prepare_generic_apps()
        storage = apps.prepared[0]._storage
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=apps.provider)
        )
        with (
            storage.snapshot() as session,
            patch.object(
                session.local_identity, "read", side_effect=LocalIdentityUnavailable("fixture")
            ),
        ):
            session.ownership.require_private_scope(foreign)
        with (
            self.assertRaises((DomainRecordAuthorityUnavailable, TransactionScopeError)),
            storage.snapshot() as session,
            closing(session._connection.cursor()) as cursor,
        ):
            cursor.execute("DELETE FROM local_identity_bindings")
        with storage.snapshot() as session:
            self.assertEqual(
                session.local_identity.read().principal_id, storage.principal.principal_id
            )

    def test_unfamiliar_apps_preserve_public_crud_references_versions_and_owner_isolation(self):
        from contextlib import closing

        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture

        apps = self.prepare_generic_apps()
        invocation = str(uuid4())
        adapter_a, sdk_a, _ = apps.open(0, invocation=invocation)
        adapter_b, sdk_b, _ = apps.open(1, invocation=invocation)
        with closing(adapter_a), closing(adapter_b):
            self.assertEqual(sdk_a.query(record_type_id=apps.SAMPLE)["records"], ())
            self.assertEqual(
                sdk_b.query(record_type_id=apps.type_id(1, apps.SAMPLE))["records"], ()
            )
            first = sdk_a.create(record_type_id=apps.SAMPLE, document=apps.document("a"))
            other = sdk_b.create(
                record_type_id=apps.type_id(1, apps.SAMPLE), document=apps.document("b")
            )
            self.assertEqual((first["result_state"], other["result_state"]), ("created", "created"))
            self.assertNotEqual(first["record_id"], other["record_id"])
            self.assertIsNone(sdk_a.read(record_type_id=apps.SAMPLE, record_id=other["record_id"]))
            self.assertIsNone(
                sdk_b.read(
                    record_type_id=apps.type_id(1, apps.SAMPLE), record_id=first["record_id"]
                )
            )
            observed = sdk_a.create(
                record_type_id=apps.OBSERVATION,
                document=apps.document("observed") | {"anchor_id": first["record_id"]},
            )
            self.assertEqual(observed["result_state"], "created")
            update = sdk_a.replace(
                record_type_id=apps.SAMPLE,
                record_id=first["record_id"],
                expected_revision=1,
                document=apps.document("updated"),
            )
            self.assertEqual(update["revision"], 2)
            conflict = sdk_a.replace(
                record_type_id=apps.SAMPLE,
                record_id=first["record_id"],
                expected_revision=1,
                document=apps.document("stale"),
            )
            self.assertEqual(conflict["result_state"], "revision_conflict")
            self.assertEqual(
                apps.historical(0, first["record_id"], 1), GenericApplicationFixture.document("a")
            )
            self.assertEqual(
                apps.historical(0, first["record_id"], 2),
                GenericApplicationFixture.document("updated"),
            )
            deleted = sdk_a.tombstone(
                record_type_id=apps.SAMPLE, record_id=first["record_id"], expected_revision=2
            )
            self.assertEqual(deleted["result_state"], "tombstoned")
            tombstone = sdk_a.read(record_type_id=apps.SAMPLE, record_id=first["record_id"])
            self.assertEqual(tombstone["lifecycle_state"], "tombstoned")
            self.assertIsNone(tombstone["document"])
            self.assertEqual(sdk_a.query(record_type_id=apps.SAMPLE)["records"], ())
            self.assertEqual(
                sdk_a.read(record_type_id=apps.OBSERVATION, record_id=observed["record_id"])[
                    "document"
                ]["anchor_id"],
                first["record_id"],
            )
            self.assertEqual(
                apps.historical(0, first["record_id"], 1), GenericApplicationFixture.document("a")
            )
            fresh_adapter, fresh_sdk, _ = apps.open(1)
            with closing(fresh_adapter):
                self.assertEqual(
                    fresh_sdk.read(
                        record_type_id=apps.type_id(1, apps.SAMPLE), record_id=other["record_id"]
                    )["document"],
                    apps.document("b"),
                )
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk_a.describe()


class GenericApplicationCostContract:
    """Selected driver observation is supplied explicitly by the native test."""

    def test_warm_app_work_does_not_grow_with_unrelated_app_records_and_settings(self):
        from collections import Counter
        from contextlib import closing

        from tests.integration.domain_records.selected_tool_fixture import application_work_observer

        meter = self.application_meter()
        measured, work, label = [], [], None
        with meter.enabled():
            try:
                apps = self.prepare_generic_apps()
                adapter_a, sdk_a, _ = apps.open(0)
                adapter_b, sdk_b, _ = apps.open(1)
                with closing(adapter_a), closing(adapter_b):
                    row = sdk_a.create(record_type_id=apps.SAMPLE, document=apps.document("a"))
                    for _ in range(2):
                        sdk_a.describe()
                        sdk_a.read(record_type_id=apps.SAMPLE, record_id=row["record_id"])
                    with application_work_observer(apps, window=lambda: label) as (
                        counts,
                        boundaries,
                    ):
                        for amount in (0, 1, 8, 32):
                            for index in range(amount):
                                sdk_b.create(
                                    record_type_id=apps.type_id(1, apps.SAMPLE),
                                    document=apps.document("unrelated"),
                                )
                                apps.replace_settings(1, index)
                            counts.clear()
                            label = f"a_after_b_{amount}"
                            with meter.measure(label) as observed:
                                sdk_a.describe()
                                self.assertEqual(
                                    sdk_a.read(
                                        record_type_id=apps.SAMPLE, record_id=row["record_id"]
                                    )["document"],
                                    apps.document("a"),
                                )
                            measured.append(observed)
                            work.append(dict(counts))
                            label = None
                        contexts = boundaries.report()["contexts"]
                        for index, observed in enumerate(measured):
                            work[index]["boundaries"] = dict(
                                Counter(
                                    item["kind"]
                                    for item in contexts
                                    if item["window_entered"] == observed["name"]
                                )
                            )
            finally:
                # The collector must observe explicit fixture closure before disarming.
                self.doCleanups()
        self.generic_app_cost_evidence = meter.report() | {"application_work": work}
        self.assertTrue(self.generic_app_cost_evidence["valid"])
        self.assertTrue(all(item["connections_opened"] == 0 for item in measured))
        self.assertTrue(all(item.get("catalog_rebuilds", 0) == 0 for item in work), work)
        self.assertTrue(all(item.get("settings_payload_reads", 0) == 0 for item in work), work)
        self.assertTrue(all(item.get("fact_payload_rows", 0) == 0 for item in work), work)
        self.assertTrue(all(item == work[0] for item in work), work)

        def feed_statements(item):
            return sum(
                count
                for site, count in item["read_sites"].items()
                if "preparation_changes.py:_read" in site
            )

        # An advanced frontier requires its bounded feed observation. Separate
        # that real work from A's unchanged catalog, payload and resource reads.
        base = sum(measured[0]["statements"].values()) - feed_statements(measured[0])
        self.assertTrue(
            all(
                sum(item["statements"].values()) - feed_statements(item) == base
                for item in measured
            ),
            measured,
        )
        changed = sum(measured[1]["statements"].values())
        self.assertTrue(
            all(sum(item["statements"].values()) == changed for item in measured[1:]), measured
        )


class SQLiteGenericApplicationTests(
    GenericApplicationContract, GenericApplicationCostContract, unittest.TestCase
):
    def application_meter(self):
        from tests.integration.relevance.performance.meter import SQLiteMeter

        return SQLiteMeter()

    def prepare_generic_apps(self, *, collide_declarations=False):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from tests.integration.domain_records.selected_tool_fixture import GenericApplicationFixture

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = root / "home"
        initialize_selected_core(home)
        selected = self.enterContext(select_core_storage(home))

        def prepare(request):
            with personal_storage_maintenance(home) as custody:
                custody.require(home)
                return selected.record_schema_maintenance().prepare(request)

        return GenericApplicationFixture(
            self,
            home=home,
            provider=selected.conversation_storage(),
            prepare_schema=prepare,
            collide_declarations=collide_declarations,
        )


if __name__ == "__main__":
    unittest.main()
