"""Focused detached-page proof; native query shape is not live-engine qualification."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.domain_records import queries
from branespace.app.services.extensions.domain_records.authority import CoreLocalRecordStorage
from branespace.app.services.extensions.domain_records.commands import (
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from branespace.data_layer.common.domain_record_fields.page_graph import relation_statement
from branespace.data_layer.common.domain_record_fields.page_native import PageBudget, PageNative
from branespace.kernel.domain.domain_records.pages import RecordPageRequest
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from tests.integration.domain_records.test_domain_record_commands import (
    PLUGIN_ID,
    _write_relational_plugin,
)
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin

ACCOUNT, CONTACT = "example.account.v1", "example.contact.v1"


class RecordPageEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="brane-record-page-proof-")
        cls.addClassCleanup(cls.temporary.cleanup)
        root = Path(cls.temporary.name)
        cls.home = initialized_home(root)
        cls.sources = root / "sources"
        _write_relational_plugin(cls.sources)
        path = cls.sources / "catalog_item" / "plugin.json"
        manifest = json.loads(path.read_text())
        declaration = manifest["domain_record_types"][1]
        declaration["record_schema"]["properties"].pop("account_id")
        declaration["record_schema"]["properties"]["captures"] = {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "record_id": {"type": "string", "minLength": 36, "maxLength": 36},
                    "revision": {"type": "integer", "minimum": 1},
                },
                "required": ["record_id", "revision"],
            },
        }
        declaration["record_schema"]["required"] = ["name", "captures"]
        declaration["record_references"] = [
            {
                "record_id_path": ["captures", None, "record_id"],
                "revision_path": ["captures", None, "revision"],
                "target_record_type_id": ACCOUNT,
                "relation_type": "example.contact.belongs_to_account",
            }
        ]
        path.write_text(json.dumps(manifest))
        install_enable_activate_plugin(cls.home, PLUGIN_ID, cls.sources)
        cls.owner = CoreLocalRecordStorage(cls.home)
        cls.addClassCleanup(cls.owner.close)
        cls.catalog = {
            item.declaration.record_type_id: item
            for item in queries.list_domain_record_types(
                app_home=cls.home,
                plugin_source_roots=(cls.sources,),
                storage=cls.owner,
            )
        }
        cls.target = cls.mutate(create_domain_record, ACCOUNT, document={"name": "Original"})
        cls.mutate(
            replace_domain_record,
            ACCOUNT,
            record_id=cls.target.record_id,
            expected_revision=1,
            document={"name": "Changed"},
        )
        cls.mutate(
            tombstone_domain_record, ACCOUNT, record_id=cls.target.record_id, expected_revision=2
        )
        for index in range(3):
            cls.mutate(create_domain_record, ACCOUNT, document={"name": f"Account {index}"})
            cls.mutate(
                create_domain_record,
                CONTACT,
                document={
                    "name": f"Report {index}",
                    "captures": [
                        {"record_id": cls.target.record_id, "revision": revision}
                        for revision in (1, 2, 1)
                    ],
                },
            )

    @classmethod
    def mutate(cls, operation, kind, **values):
        action = str(uuid4())
        return operation(
            app_home=cls.home,
            plugin_source_roots=(cls.sources,),
            storage=cls.owner,
            declaring_plugin_id=PLUGIN_ID,
            record_type_id=kind,
            declaration_digest=cls.catalog[kind].declaration_digest,
            action_id=action,
            idempotency_key=action,
            authority_scope="local-test-authority",
            **values,
        )

    def acquire(self, kind=CONTACT, limit=3, **cursor):
        activated = self.catalog[kind]
        request = RecordPageRequest(
            activated.schema_request, kind, activated.declaration_digest, limit, **cursor
        )
        with self.owner.snapshot() as session:
            return session.domain_records.read_page_evidence(request)

    def validate(self, evidence):
        queries._validate_record_evidence(
            evidence,
            activated=self.catalog[evidence.request.record_type_id],
            reference_target_types={},
            principal=self.owner.principal,
        )

    def test_public_query_requires_its_exact_page_acquisition_selector(self):
        from branespace.data_layer.sqlite.extensions.domain_records.store import (
            SQLiteDomainRecordProjectionStore,
        )

        other_page = self.acquire(limit=3)
        with (
            patch.object(
                SQLiteDomainRecordProjectionStore, "read_page_evidence", return_value=other_page
            ),
            self.assertRaises(queries.DomainRecordQueryUnavailable),
        ):
            queries.query_domain_records(
                app_home=self.home,
                plugin_source_roots=(self.sources,),
                storage=self.owner,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=CONTACT,
                declaration_digest=self.catalog[CONTACT].declaration_digest,
                limit=1,
                cursor=None,
            )

    def test_complete_page_and_witness_preserve_historical_arrays_and_old_target_versions(self):
        evidence = self.acquire(limit=2)
        self.validate(evidence)  # The detached proof performs no I/O after snapshot exit.
        self.assertEqual(len(evidence.rows), 2)
        self.assertEqual({item.version.revision for item in evidence.historical_versions}, {1, 2})
        captures = [
            relation
            for relation in evidence.relations
            if relation.relation_type.endswith("belongs_to_account")
        ]
        self.assertEqual(len(captures), 6)
        self.assertEqual(
            {relation.participants[0].role for relation in captures},
            {"version[0]", "version[1]", "version[2]"},
        )
        with self.assertRaises(TypeError):
            evidence.documents[0].document["name"] = "Mutated"

    def test_cursor_retains_exact_order_and_extra_row(self):
        first = self.acquire(limit=2)
        second = self.acquire(
            limit=2,
            after_changed_event_sequence=first.rows[0].changed_event_sequence,
            after_record_id=first.rows[0].record_id,
        )
        self.validate(second)
        self.assertEqual(second.rows[0], first.rows[1])
        self.assertEqual(len(second.rows), 2)

    def test_corrupt_pagination_witness_graph_fails_the_whole_page(self):
        evidence = self.acquire(limit=2)
        witness = evidence.rows[1]
        bad = replace(
            evidence,
            relations=tuple(
                relation
                for relation in evidence.relations
                if not any(
                    part.target_id == witness.current_version_brane_id
                    for part in relation.participants
                )
            ),
        )
        with self.assertRaises(queries.DomainRecordQueryUnavailable):
            self.validate(bad)

    def test_missing_historical_position_or_wrong_owner_cannot_pass(self):
        evidence = self.acquire(limit=2)
        variants = (
            replace(
                evidence,
                relations=tuple(
                    relation
                    for relation in evidence.relations
                    if relation.participants[0].role != "version[2]"
                ),
            ),
            replace(
                evidence,
                ownerships=tuple(
                    owner
                    for owner in evidence.ownerships
                    if owner.resource_id != self.target.record_id
                ),
            ),
            replace(
                evidence,
                events=tuple(
                    event
                    for event in evidence.events
                    if event.id != evidence.historical_versions[0].version.lifecycle_event_id
                ),
            ),
            replace(evidence, rows=tuple(reversed(evidence.rows))),
        )
        for index, bad in enumerate(variants):
            with (
                self.subTest(index=index),
                self.assertRaises(
                    (queries.DomainRecordQueryUnavailable, RecordFieldsIntegrityError)
                ),
            ):
                self.validate(bad)

    def test_acquisition_enforces_cumulative_bytes_and_count(self):
        for name in ("MAX_RECORD_PAGE_EVIDENCE_BYTES", "MAX_RECORD_PAGE_FACTS"):
            with (
                patch("branespace.data_layer.common.domain_record_fields.page_native." + name, 100),
                self.subTest(bound=name),
                self.assertRaisesRegex(RecordFieldsIntegrityError, "budget"),
            ):
                self.acquire()

    def test_graph_source_event_substitution_is_rejected(self):
        evidence = self.acquire(limit=2)
        source_id = evidence.relations[0].source_event_id
        corrupt = replace(
            evidence,
            events=tuple(
                replace(event, source="fixture.unrelated") if event.id == source_id else event
                for event in evidence.events
            ),
        )
        with self.assertRaises(queries.DomainRecordQueryUnavailable):
            self.validate(corrupt)

    def test_existing_page_keeps_its_row_and_owner_behavior(self):
        evidence = self.acquire(ACCOUNT)
        self.validate(evidence)
        with self.owner.snapshot() as session:
            self.assertEqual(
                session.domain_records.list_page(**evidence.request.selection()), evidence.rows
            )

    def test_set_overflow_falls_back_only_inside_original_owner_with_full_scalar_validation(self):
        from branespace.kernel.domain.domain_records.pages import (
            RecordEvidenceBudgetExceeded,
            RecordSetRequest,
        )

        activated = self.catalog[CONTACT]
        page = self.acquire()
        with self.owner.snapshot() as session:
            store = session.domain_records
            values = dict(
                activated=activated, reference_target_types={}, principal=self.owner.principal
            )
            normal = queries._read_verified_record_set(session, page.rows, **values)
            with (
                patch.object(
                    store, "read_set_evidence", side_effect=RecordEvidenceBudgetExceeded("small")
                ),
                patch.object(
                    queries, "_read_exact_document", wraps=queries._read_exact_document
                ) as scalar,
            ):
                fallback = queries._read_verified_record_set(session, page.rows, **values)
            self.assertEqual(normal, fallback)
            self.assertEqual(scalar.call_count, len(page.rows))
            with (
                patch.object(
                    store, "read_set_evidence", side_effect=RecordFieldsIntegrityError("corrupt")
                ),
                patch.object(
                    queries, "_read_exact_document", wraps=queries._read_exact_document
                ) as scalar,
                self.assertRaises(queries.DomainRecordQueryUnavailable),
            ):
                queries._read_verified_record_set(session, page.rows, **values)
            self.assertEqual(scalar.call_count, 0)
            other = store.read_set_evidence(
                RecordSetRequest(
                    activated.schema_request,
                    CONTACT,
                    activated.declaration_digest,
                    tuple(row.record_id for row in reversed(page.rows)),
                )
            )
            with (
                patch.object(store, "read_set_evidence", return_value=other),
                self.assertRaises(queries.DomainRecordQueryUnavailable),
            ):
                queries._read_verified_record_set(session, page.rows, **values)

    def test_page_and_exact_set_request_types_cannot_be_substituted(self):
        from branespace.kernel.domain.domain_records.pages import RecordSetRequest

        evidence = self.acquire(limit=2)
        wrong = RecordSetRequest(
            evidence.request.schema,
            evidence.request.record_type_id,
            evidence.request.declaration_digest,
            tuple(row.record_id for row in evidence.rows),
        )
        with self.assertRaises(RecordFieldsIntegrityError):
            replace(evidence, request=wrong)

    def test_record_material_set_rejects_a_different_valid_requested_coordinate(self):
        from branespace.app.services.extensions.domain_records.semantic_snapshots import (
            _read_relevance_sources_in_snapshot,
        )

        first, other = self.acquire(limit=2).rows
        selector = (first.declaring_plugin_id, first.record_type_id, first.record_id)
        with (
            self.owner.snapshot() as session,
            patch.object(session.domain_records, "get_many", return_value=(other,)),
            self.assertRaisesRegex(queries.DomainRecordQueryUnavailable, "selector"),
        ):
            _read_relevance_sources_in_snapshot(
                session,
                app_home=self.home,
                source_roots=(self.sources,),
                records=tuple(self.catalog.values()),
                selectors=(selector,),
                principal=self.owner.principal,
            )

    def test_native_semantic_selection_cannot_hide_a_corrupt_duplicate_coordinate(self):
        from contextlib import nullcontext
        from dataclasses import asdict
        from importlib import import_module

        from branespace.kernel.domain.domain_records.projections import (
            DomainRecordProjectionConflict,
        )

        value = self.acquire(limit=1).rows[0]
        for dialect, name in (("mysql", "MySQL"), ("oracle", "Oracle"), ("sqlserver", "SQLServer")):
            with self.subTest(dialect=dialect):
                adapter = import_module(
                    f"branespace.data_layer.{dialect}.extensions.domain_records"
                )
                key = adapter._key(value.declaring_plugin_id, value.record_type_id, value.record_id)
                wrong = adapter._key(value.declaring_plugin_id, value.record_type_id, str(uuid4()))
                selected = dict(
                    storage_key=wrong,
                    declaring_plugin_id=value.declaring_plugin_id,
                    record_type_id=value.record_type_id,
                    record_id=value.record_id,
                    changed_event_sequence=value.changed_event_sequence,
                )
                raw = asdict(value) | dict(
                    summary_chars=len(value.summary), semantic_text_chars=len(value.semantic_text)
                )
                store = getattr(adapter, name + "DomainRecordProjectionStore")(
                    None, transactions=SimpleNamespace(coherent_read=nullcontext)
                )

                def fetched(connection, sql, parameters, raw=raw, wrong=wrong, key=key):
                    return raw | {"storage_key": wrong if parameters["key"] == wrong else key}

                with (
                    patch.object(
                        adapter,
                        "iter_rows",
                        side_effect=lambda *a, selected=selected, **k: (r for r in (selected,)),
                    ),
                    patch.object(adapter, "native_row", side_effect=fetched),
                    patch.object(store, "get_many", return_value=(value,)),
                    self.assertRaises(DomainRecordProjectionConflict),
                ):
                    store._semantic_page("", {}, (), 1)
                selected = selected | {"storage_key": key}
                with (
                    patch.object(
                        adapter,
                        "iter_rows",
                        side_effect=lambda *a, selected=selected, **k: (r for r in (selected,)),
                    ),
                    patch.object(adapter, "native_row", return_value=raw | {"storage_key": key}),
                    patch.object(store, "get", return_value=value),
                    patch.object(
                        store,
                        "get_many",
                        side_effect=AssertionError("Unbound Core read must retain scalar custody"),
                    ),
                ):
                    self.assertEqual(store._semantic_page("", {}, (), 1), (value,))

    def test_native_current_decoders_reject_swapped_storage_keys(self):
        from dataclasses import asdict
        from importlib import import_module

        from branespace.kernel.domain.domain_records.projections import (
            DomainRecordProjectionConflict,
        )

        first, second = self.acquire(limit=2).rows
        for dialect, name in (("mysql", "MySQL"), ("oracle", "Oracle"), ("sqlserver", "SQLServer")):
            with self.subTest(dialect=dialect):
                adapter = import_module(
                    f"branespace.data_layer.{dialect}.extensions.domain_records"
                )
                decode = getattr(adapter, name + "DomainRecordProjectionStore")._decode_row
                raw = asdict(first) | {
                    "storage_key": adapter._key(
                        first.declaring_plugin_id, first.record_type_id, first.record_id
                    ),
                    "summary_chars": len(first.summary),
                    "semantic_text_chars": len(first.semantic_text),
                }
                self.assertEqual(decode(raw), first)
                raw["storage_key"] = adapter._key(
                    second.declaring_plugin_id, second.record_type_id, second.record_id
                )
                with self.assertRaises(DomainRecordProjectionConflict):
                    decode(raw)


class RecordPageNativeShapeTests(unittest.TestCase):
    def test_acquisition_budget_accumulates_across_individually_valid_sets(self):
        budget = PageBudget()
        with patch(
            "branespace.data_layer.common.domain_record_fields.page_native.MAX_RECORD_PAGE_EVIDENCE_BYTES",
            300,
        ):
            budget.add("x" * 200)
            with self.assertRaisesRegex(RecordFieldsIntegrityError, "budget"):
                budget.add("y" * 200)
        budget = PageBudget()
        with patch(
            "branespace.data_layer.common.domain_record_fields.page_native.MAX_RECORD_PAGE_FACTS", 3
        ):
            budget.add((1,))
            with self.assertRaisesRegex(RecordFieldsIntegrityError, "budget"):
                budget.add((2,))

    def test_all_five_engines_use_exact_participant_sets_and_bounded_earliest_matches(self):
        selector = (
            "fixture.has_version",
            (
                RelationParticipant("record", RelationTargetType.BRANE, str(uuid4()), 1),
                RelationParticipant("version", RelationTargetType.BRANE, str(uuid4()), 2),
            ),
        )
        for engine in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(engine=engine):
                native = PageNative(engine, SimpleNamespace(_connection=None))
                statement, values = relation_statement(native, (selector,))
                self.assertIn("COUNT(*)", statement)
                self.assertIn("ORDER BY r.created_at,r.id", statement)
                self.assertEqual(len(values), 9)
                self.assertEqual(values["s0_1_target_id"], selector[1][1].target_id)
                self.assertNotIn(selector[1][1].target_id, statement)
                self.assertIn(
                    "FETCH NEXT 1 ROWS ONLY"
                    if engine == "sqlserver"
                    else "FETCH FIRST 1 ROWS ONLY"
                    if engine == "oracle"
                    else "LIMIT 1",
                    statement,
                )


if __name__ == "__main__":
    unittest.main()
