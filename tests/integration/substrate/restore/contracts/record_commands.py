"""Actual record command ownership, replay and failed-publication contracts."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.domain_records.authority import (
    CoreLocalRecordStorage,
    DomainRecordAuthorityUnavailable,
)
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.unit.extensions.test_native_record_fields import PLUGIN, sample_document


class RecordWriterContract:
    def test_record_read_withholds_unconfirmed_cleanup_and_preserves_body_failure(self):
        self.prepare()
        storage = self.endpoint._storage()
        provider_type = type(storage.provider)
        original = provider_type.phase_session
        with storage.snapshot():
            pass

        @contextmanager
        def unconfirmed(provider, **options):
            session = None
            try:
                with original(provider, **options) as owner:
                    session = owner._session
                    yield owner
            finally:
                if session is not None:
                    session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with patch.object(provider_type, "phase_session", unconfirmed):
            with self.assertRaises(DomainRecordAuthorityUnavailable), storage.snapshot():
                pass
            with (
                self.assertRaisesRegex(RuntimeError, "original record read failure"),
                storage.snapshot(),
            ):
                raise RuntimeError("original record read failure")

    def test_record_command_writer_preserves_native_lifecycle_and_replay(self):
        self.test_http_replace_tombstone_replay_and_new_endpoint_recover_durable_state()

    def test_record_command_writer_preserves_rollback_history_and_cleanup_uncertainty(self):
        self.prepare()
        storage = self.endpoint._storage()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            adapter = type(session.domain_records)
            before = session.domain_records.corpus_revision()
        action = str(uuid4())
        values = dict(action_id=action, document={"title": "Rollback", "note": "Synthetic"})
        original_create = adapter.create
        inserted = []

        def fail_after_native_insert(owner, row):
            result = original_create(owner, row)
            inserted.append(result.record_id)
            raise RuntimeError("Synthetic failure after record insertion.")

        with patch.object(adapter, "create", fail_after_native_insert):
            response = self.send("create", **values)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(inserted), 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.domain_records.corpus_revision(), before)
            self.assertEqual(session.domain_records.list_semantic_snapshot(limit=1), ())
            self.assertFalse(
                any(
                    event.source == "kernel.domain_records"
                    for event in session.events.list_events()
                )
            )

        history_id = str(uuid4())
        wrong = replace(
            storage.history,
            history_id=history_id,
            identity=replace(storage.history.identity, history_id=history_id),
        )
        with patch.object(storage, "history", wrong):
            response = self.send("create", **values)
        self.assertEqual(response.status_code, 503, response.text)

        sessions, lost = [], []
        writer = CoreLocalRecordStorage.command_writer
        provider_type = type(storage.provider)
        provider_session = provider_type.session

        @contextmanager
        def close_without_ack(provider, **options):
            with provider_session(provider, **options) as session:
                yield session
            if sessions and session is sessions[-1]:
                lost.append(session)
                raise CoreStorageUnavailable("Synthetic owner cleanup failure after commit.")

        @contextmanager
        def remember_writer(owner):
            with writer(owner) as (session, scope):
                sessions.append(session)
                yield session, scope

        with (
            patch.object(provider_type, "session", close_without_ack),
            patch.object(CoreLocalRecordStorage, "command_writer", remember_writer),
        ):
            response = self.send("create", **values)
        self.assertEqual(len(lost), 1)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertIn("Do not retry automatically", response.text)
        retry = self.send("create", **values)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["result_state"], "duplicate_completed")
        page = self.send("query", limit=10)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(len(page.json()["records"]), 1)


def create_owned_record(session, scope, declaration, principal):
    from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
    from branespace.kernel.services.branes.service import BraneRegistryService

    registry = BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )
    record = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=declaration.stable_brane_type,
        actor_id=principal.principal_id,
    )
    record_resource_ownership(
        registry=registry,
        ownership=session.ownership,
        transaction_scope=scope,
        principal_scope=principal,
        resource_id=record.id,
        actor_id=principal.principal_id,
    )
    return registry, record


def create_record_version(session, scope, layout, principal, document):
    from branespace.data_layer.common.domain_record_fields.rows import content_identity
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.domain_records.storage import RecordVersion

    registry, record = create_owned_record(session, scope, layout.declaration, principal)
    version = registry.create_brane_in_current_transaction(
        scope=scope,
        brane_type=layout.declaration.version_brane_type,
        actor_id=principal.principal_id,
    )
    session.structured_content.publish(
        brane_id=version.id,
        schema_id=layout.declaration.record_schema_id,
        scope=scope,
        content=canonical_json_bytes(
            {"record_schema_id": layout.declaration.record_schema_id, "value": document}
        ),
    )
    event = session.events.append(
        event_type=layout.declaration.created_event_type,
        actor_id=principal.principal_id,
        source="fixture.native",
        payload={"record_id": record.id},
    )
    return RecordVersion(record.id, 1, version.id, content_identity(layout, document), event.id)


class NativeRecordFieldContract:
    def test_exact_historical_child_foreign_key_and_selected_resolution(self):
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from tests.unit.extensions.test_historical_record_references import report_declaration

        self.layout = compile_record_layout(PLUGIN, report_declaration())
        self.prepare_layouts((self.layout, self.target))
        target = self.publish({"label": "Target"}, layout=self.target)
        document = {"label": "Report", "captures": [{"record_id": target.record_id, "revision": 1}]}
        report = self.publish(document)
        self.assertEqual(dict(self.read(report)), document)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.record_fields.for_private_scope(self.principal).resolve_version(
                    request=self.request,
                    record_type_id=self.target.declaration.record_type_id,
                    record_id=target.record_id,
                    revision=1,
                ),
                target,
            )
        with self.native_failure():
            self.publish(document | {"captures": [{"record_id": target.record_id, "revision": 2}]})

    def test_native_values_preserve_empty_null_unicode_order_and_exact_numbers(self):
        for document in (
            sample_document(),
            {"label": "Empty", "text": "", "detail": {}, "tags": []},
            {"label": "Absent"},
        ):
            version = self.publish(document)
            self.assertEqual(dict(self.read(version)), document)

    def test_foreign_keys_reject_missing_wrong_type_and_foreign_owner(self):
        from types import SimpleNamespace

        from tests.integration.substrate.persistence.test_conversation_storage import (
            ConversationStorageContract,
        )

        target = self.publish({"label": "Correct"}, layout=self.target)
        wrong = self.publish({"label": "Wrong type"})
        linked = self.publish({"label": "Linked", "target": target.record_id})
        self.assertEqual(self.read(linked)["target"], target.record_id)
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        other = self.publish({"label": "Foreign"}, layout=self.target, principal=foreign)
        for record_id in (str(uuid4()), wrong.record_id, other.record_id):
            with self.native_failure():
                self.publish({"label": "Invalid", "target": record_id})
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(other, layout=self.target)
