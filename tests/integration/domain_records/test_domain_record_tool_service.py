from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID, uuid4, uuid5

from branespace.app.services.extensions.domain_records import (
    external_authority_admission as admission,
)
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

    def _prepare(self, *, scope=None):
        return prepare_domain_record_service(
            home=self.home,
            plugin_source_roots=(self.sources,),
            mounted_runtime=None,
            provider_plugin_id=PLUGIN_ID,
            scope=scope or _scope(),
            storage_provider=sqlite_storage_provider(self.home),
        )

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
    def setUp(self):
        super().setUp()
        from branespace.app.runtime.storage.selection import initialize_selected_core

        initialize_selected_core(self.app_home)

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
            storage_provider=sqlite_storage_provider(self.app_home),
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
        self._grant_patch.side_effect = lambda *_args, **_kwargs: (None,)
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
        connection = replace(self.connection, connection_id="conn_" + "2" * 32)
        changed = replace(
            self.default_connection,
            default_connection_id=connection.connection_id,
            connection=connection,
        )
        with patch.object(
            admission, "resolve_global_default_connection_in_session", return_value=changed
        ):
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


if __name__ == "__main__":
    unittest.main()
