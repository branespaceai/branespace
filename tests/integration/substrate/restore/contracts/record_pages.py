"""Portable selected-provider record-page proof used by all five native fixtures."""

import json
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.domain_records import queries
from branespace.kernel.domain.domain_records.pages import RecordPageRequest


def require_record_page_proof(case):
    case.prepare()
    first, _ = case.create("First")
    case.create("Second")
    case.create("Third")
    case.foreign_record(first["record_id"])
    response = case.send(
        "replace",
        action_id=str(uuid4()),
        record_id=first["record_id"],
        expected_revision=1,
        document={"title": "Replaced", "note": ""},
    )
    case.assertEqual(response.status_code, 200, response.text)
    request = RecordPageRequest(
        case.declaration.schema_request,
        case.declaration.declaration.record_type_id,
        case.declaration.declaration_digest,
        2,
    )
    with case.endpoint._storage() as owner, owner.snapshot() as session:
        evidence = session.domain_records.read_page_evidence(request)
        principal = owner.principal
        case.assertEqual(evidence.rows, session.domain_records.list_page(**request.selection()))
    queries._validate_record_evidence(
        evidence,
        activated=case.declaration,
        reference_target_types={},
        principal=principal,
    )
    case.assertEqual(len(evidence.rows), 2)
    case.assertEqual(evidence.rows[0].revision, 2)
    case.assertEqual(evidence.documents[0].document["note"], "")
    case.assertNotEqual(
        next(
            event for event in evidence.events if event.id == evidence.rows[0].created_event_id
        ).payload["version_brane_id"],
        evidence.rows[0].current_version_brane_id,
    )
    witness = evidence.rows[-1]
    incomplete = replace(
        evidence,
        relations=tuple(
            relation
            for relation in evidence.relations
            if not any(
                part.target_id == witness.current_version_brane_id for part in relation.participants
            )
        ),
    )
    with case.assertRaises(queries.DomainRecordQueryUnavailable):
        queries._validate_record_evidence(
            incomplete,
            activated=case.declaration,
            reference_target_types={},
            principal=principal,
        )


def _historical_plugin(root):
    from tests.integration.domain_records.test_domain_record_commands import (
        _write_relational_plugin,
    )

    _write_relational_plugin(root)
    path = root / "catalog_item" / "plugin.json"
    manifest = json.loads(path.read_text())
    contact = manifest["domain_record_types"][1]
    contact["record_schema"]["properties"].pop("account_id")
    contact["record_schema"]["properties"]["captures"] = {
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
    contact["record_schema"]["required"] = ["name", "captures"]
    contact["record_references"] = [
        {
            "record_id_path": ["captures", None, "record_id"],
            "revision_path": ["captures", None, "revision"],
            "target_record_type_id": "example.account.v1",
            "relation_type": "example.contact.belongs_to_account",
        }
    ]
    path.write_text(json.dumps(manifest))


def require_historical_page_proof(case, *, exact_set=False):
    from tests.integration.domain_records import test_selected_records as fixture

    catalog = fixture.list_activated_domain_record_types

    def report_catalog(**values):
        return tuple(
            item
            for item in catalog(**values)
            if item.declaration.record_type_id == "example.contact.v1"
        )

    with (
        patch.object(fixture.fixture, "_write_plugin", _historical_plugin),
        patch.object(fixture, "list_activated_domain_record_types", report_catalog),
    ):
        case.prepare()
    report_identity = case.record_identity
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        declarations = catalog(
            app_home=case.home, plugin_source_roots=(case.root,), storage_session=session
        )
    target = next(
        item for item in declarations if item.declaration.record_type_id == "example.account.v1"
    )
    case.record_identity = dict(
        declaring_plugin_id=target.declaring_plugin_id,
        record_type_id=target.declaration.record_type_id,
        declaration_digest=target.declaration_digest,
    )
    response = case.send("create", action_id=str(uuid4()), document={"name": "Original"})
    case.assertEqual(response.status_code, 201, response.text)
    record_id = response.json()["record_id"]
    response = case.send(
        "replace",
        action_id=str(uuid4()),
        record_id=record_id,
        expected_revision=1,
        document={"name": "Replaced"},
    )
    case.assertEqual(response.status_code, 200, response.text)
    response = case.send(
        "tombstone", action_id=str(uuid4()), record_id=record_id, expected_revision=2
    )
    case.assertEqual(response.status_code, 200, response.text)
    case.record_identity = report_identity
    created_ids = []
    for index in range(2):
        response = case.send(
            "create",
            action_id=str(uuid4()),
            document={
                "name": f"Report {index}",
                "captures": [
                    {"record_id": record_id, "revision": revision} for revision in (1, 2, 1)
                ],
            },
        )
        case.assertEqual(response.status_code, 201, response.text)
        created_ids.append(response.json()["record_id"])
    request = RecordPageRequest(
        case.declaration.schema_request,
        case.declaration.declaration.record_type_id,
        case.declaration.declaration_digest,
        2,
    )
    with case.endpoint._storage() as owner, owner.snapshot() as session:
        if exact_set:
            from branespace.kernel.domain.domain_records.pages import RecordSetRequest

            request = RecordSetRequest(
                request.schema,
                request.record_type_id,
                request.declaration_digest,
                tuple(created_ids),
            )
            evidence = session.domain_records.read_set_evidence(request)
        else:
            evidence = session.domain_records.read_page_evidence(request)
        principal = owner.principal
    queries._validate_record_evidence(
        evidence, activated=case.declaration, reference_target_types={}, principal=principal
    )
    case.assertEqual({item.version.revision for item in evidence.historical_versions}, {1, 2})
    relations = [
        relation
        for relation in evidence.relations
        if relation.relation_type == "example.contact.belongs_to_account"
    ]
    case.assertEqual(len(relations), 6)
    case.assertEqual(
        {relation.participants[0].role for relation in relations},
        {"version[0]", "version[1]", "version[2]"},
    )
    incomplete = replace(
        evidence,
        relations=tuple(
            relation
            for relation in evidence.relations
            if relation.participants[0].role != "version[2]"
        ),
    )
    with case.assertRaises(queries.DomainRecordQueryUnavailable):
        queries._validate_record_evidence(
            incomplete, activated=case.declaration, reference_target_types={}, principal=principal
        )


def require_record_set_proof(case):
    from branespace.data_layer.common.domain_record_fields import page_graph, page_native
    from branespace.kernel.domain.domain_records.pages import (
        RecordEvidenceBudgetExceeded,
        RecordSetRequest,
    )
    from branespace.kernel.domain.domain_records.projections import DomainRecordLifecycleState
    from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    case.prepare()
    first, _ = case.create("First")
    deleted, _ = case.create("Deleted")
    foreign = case.foreign_record(first["record_id"])
    response = case.send(
        "tombstone", action_id=str(uuid4()), record_id=deleted["record_id"], expected_revision=1
    )
    case.assertEqual(response.status_code, 200, response.text)
    missing = str(uuid4())
    request = RecordSetRequest(
        case.declaration.schema_request,
        case.declaration.declaration.record_type_id,
        case.declaration.declaration_digest,
        (deleted["record_id"], missing, first["record_id"]),
    )
    with case.endpoint._storage() as owner, owner.snapshot() as session:
        principal = owner.principal
        store = session.domain_records
        expected = tuple(
            store.get(declaring_plugin_id=plugin, record_type_id=kind, record_id=identity)
            for plugin, kind, identity in request.selectors
        )
        case.assertEqual(store.get_many(request.selectors), expected)
        case.assertEqual(store.get_many(()), ())
        with case.assertRaises(RecordFieldsIntegrityError):
            store.get_many((request.selectors[0], request.selectors[0]))
        evidence = store.read_set_evidence(request)
        case.assertEqual(evidence.rows, tuple(row for row in expected if row is not None))
        case.assertEqual(evidence.missing_record_ids, (missing,))
        case.assertIs(evidence.rows[0].lifecycle_state, DomainRecordLifecycleState.TOMBSTONED)
        if foreign is not None:
            foreign_request = replace(request, record_ids=(foreign.record_id,))
            case.assertEqual(
                store.read_set_evidence(foreign_request).missing_record_ids, (foreign.record_id,)
            )
        # A budget refusal retains the same owner, and cannot masquerade as corruption.
        with (
            patch.object(page_native, "MAX_RECORD_PAGE_FACTS", 2),
            case.assertRaises(RecordEvidenceBudgetExceeded),
        ):
            store.read_set_evidence(request)
        case.assertEqual(store.read_set_evidence(request), evidence)
        with patch.object(store, "_connection", object()), case.assertRaises(TransactionScopeError):
            store.read_set_evidence(request)
        with patch.object(page_graph, "events", side_effect=RecordFieldsIntegrityError("corrupt")):
            with case.assertRaises(RecordFieldsIntegrityError) as failure:
                store.read_set_evidence(request)
            case.assertNotIsInstance(failure.exception, RecordEvidenceBudgetExceeded)
    queries._validate_record_evidence(
        evidence, activated=case.declaration, reference_target_types={}, principal=principal
    )
    incomplete = replace(evidence, relations=evidence.relations[:-1])
    with case.assertRaises(queries.DomainRecordQueryUnavailable):
        queries._validate_record_evidence(
            incomplete, activated=case.declaration, reference_target_types={}, principal=principal
        )

    from branespace.app.services.extensions.domain_records.authority import CoreLocalRecordStorage

    marker = "fixture.record-set.unowned-mutation"
    with CoreLocalRecordStorage(case.home, provider=case.storage) as owner:
        # Generic callback snapshots preserve their scalar path when SQLite has
        # intentionally issued no trustworthy transaction identity.
        with owner.open(readonly=True) as session, session.read_snapshot():
            case.assertEqual(session.domain_records.get_many(request.selectors), expected)
            wanted = tuple(row.record_id for row in expected if row is not None)
            case.assertEqual(
                session.ownership.get_owned_many(wanted, owner.principal),
                tuple(session.ownership.get_owned(value, owner.principal) for value in wanted),
            )
        with (
            case.assertRaises(TransactionScopeError),
            owner.open() as session,
            owner.transaction(session),
        ):
            original = page_graph.events

            def mutate(native, identities):
                found = original(native, identities)
                session.events.append(
                    event_type=marker, source="fixture", actor_id=None, payload={}
                )
                return found

            with patch.object(page_graph, "events", side_effect=mutate):
                session.domain_records.read_set_evidence(request)
        with owner.snapshot() as session:
            case.assertFalse(session.events.list_events_by_type(event_types=(marker,)))


class RecordPageContract:
    def test_detached_record_page_preserves_native_historical_reference_positions(self):
        require_historical_page_proof(self)

    def test_detached_record_page_preserves_native_graph_and_pagination_witness(self):
        require_record_page_proof(self)

    def test_exact_record_set_preserves_missing_tombstones_and_original_owner(self):
        require_record_set_proof(self)

    def test_exact_record_set_preserves_native_historical_reference_positions(self):
        require_historical_page_proof(self, exact_set=True)
