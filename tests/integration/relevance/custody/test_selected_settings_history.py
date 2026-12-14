"""Historical source settings retain canonical Job/event bounds on both engines."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.app.services.relevance.sources import compatibility
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.extensions.plugin_settings.service import PluginSettingsService
from tests.integration.relevance.custody.test_selected_projection_coordination import (
    SelectedProjectionContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.unit.app.services.relevance._route_fixtures import source as source_fixture

PLUGIN = "crm.records"
ARTIFACT = PluginSettingsSchemaArtifact(
    plugin_id=PLUGIN,
    plugin_version="1.0.0",
    manifest_digest="sha256:" + "a" * 64,
    schema={
        "type": "object",
        "properties": {"storage_mode": {"type": "string", "enum": ["local", "remote"]}},
        "required": ["storage_mode"],
        "additionalProperties": False,
    },
)


class SelectedSettingsHistoryContract:
    commits_during_snapshot = False
    create = SelectedProjectionContract.create
    runtime_service = SelectedProjectionContract.runtime_service

    def save(self, session, mode="local"):
        previous = session.settings.get(plugin_id=PLUGIN)
        return PluginSettingsService(
            settings=session.settings, events=session.events, transactions=session.transactions
        ).replace(
            schema_artifact=ARTIFACT,
            document=validate_plugin_settings_document({"storage_mode": mode}, ARTIFACT.schema),
            expected_revision=None if previous is None else previous.revision,
            actor_id="local.node.operator",
            current_schema_artifact=lambda: ARTIFACT,
        )

    def endpoints(self, session, job):
        return session.relevance_projections.source_settings_at_job(
            job=job, source_plugin_id=PLUGIN
        )

    def prepare(self):
        with self.storage.session() as session:
            saved = self.save(session)
            record = self.create(session)
            job = session.runtime.get_job(record.job_id)
        return record, job, saved

    def test_defaults_at_job_and_current_explicit_settings_are_distinct_endpoints(self):
        with self.storage.session() as session:
            record = self.create(session)
            saved = self.save(session)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(record.job_id)
            historical, current = self.endpoints(session, job)
            self.assertIsNone(historical)
            self.assertEqual(current.revision, saved.revision)
            self.assertEqual(current.settings, saved.settings)

    def test_later_resaves_and_mode_round_trip_preserve_exact_historical_endpoint(self):
        with self.storage.session() as session:
            old = self.save(session)
            record = self.create(session)
            self.save(session, "remote")
            current = self.save(session)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(record.job_id)
            historical, latest = self.endpoints(session, job)
            self.assertEqual(historical.revision, old.revision)
            self.assertEqual(historical.settings, old.settings)
            self.assertEqual(latest.revision, current.revision)
            self.assertNotEqual(historical.revision, latest.revision)

    def test_no_settings_before_or_after_job_proves_two_default_endpoints(self):
        with self.storage.session() as session:
            record = self.create(session)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                self.endpoints(session, session.runtime.get_job(record.job_id)), (None, None)
            )

    def test_missing_or_substituted_job_cannot_choose_the_historical_cutoff(self):
        _, job, _ = self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for value in (
                replace(job, id=str(uuid4())),
                replace(job, job_type="test.foreign"),
                replace(job, payload={}),
                None,
            ):
                with self.subTest(value=value is None), self.assertRaises(ValueError):
                    self.endpoints(session, value)

    def test_duplicate_canonical_job_creation_is_not_a_historical_cutoff(self):
        _, job, _ = self.prepare()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=JOB_CREATED_EVENT_TYPE,
                source=RUNTIME_EVENT_SOURCE,
                actor_id=None,
                payload={
                    "job_id": job.id,
                    "job_type": job.job_type,
                    "state": "queued",
                    "payload": job.payload,
                },
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ValueError, "Job creation evidence"),
        ):
            self.endpoints(session, job)

    def append_settings_event(self, *, previous_revision, source=PLUGIN_SETTINGS_EVENT_SOURCE):
        with self.storage.session() as session, session.transaction():
            return session.events.append(
                event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                source=source,
                actor_id=None,
                payload={
                    "plugin_id": PLUGIN,
                    "plugin_version": ARTIFACT.plugin_version,
                    "manifest_digest": ARTIFACT.manifest_digest,
                    "previous_revision": previous_revision,
                    "settings": {"storage_mode": "local"},
                },
            )

    def test_wrong_predecessor_revision_cannot_be_historical_evidence(self):
        _, job, _ = self.prepare()
        self.append_settings_event(previous_revision=str(uuid4()))
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ValueError, "settings event is invalid"),
        ):
            self.endpoints(session, job)

    def test_foreign_source_cannot_be_historical_settings_evidence(self):
        _, job, saved = self.prepare()
        self.append_settings_event(previous_revision=saved.revision, source="test.foreign")
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ValueError, "settings event is invalid"),
        ):
            self.endpoints(session, job)

    def test_projection_alone_cannot_change_a_canonical_settings_endpoint(self):
        _, job, saved = self.prepare()
        with self.storage.session() as session, session.transaction():
            session.settings.upsert(
                plugin_id=PLUGIN,
                plugin_version=ARTIFACT.plugin_version,
                manifest_digest=ARTIFACT.manifest_digest,
                revision=saved.revision,
                settings={"storage_mode": "remote"},
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ValueError, "projection differs"),
        ):
            self.endpoints(session, job)

    def test_canonical_settings_without_its_projection_are_unavailable(self):
        with self.storage.session() as session:
            record = self.create(session)
            job = session.runtime.get_job(record.job_id)
        self.append_settings_event(previous_revision=None)
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ValueError, "projection differs"),
        ):
            self.endpoints(session, job)

    def test_decoding_is_bounded_by_endpoints_not_the_settings_history(self):
        _, job, saved = self.prepare()
        with self.storage.session() as session:
            for _ in range(20):
                latest = self.save(session)
        module = self.reader_module()
        name = "event_from_row" if hasattr(module, "event_from_row") else "_event"
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(module, name, wraps=getattr(module, name)) as decode,
        ):
            historical, current = self.endpoints(session, job)
            self.assertLessEqual(decode.call_count, 3)
        self.assertEqual(historical.revision, saved.revision)
        self.assertEqual(current.revision, latest.revision)

    def test_read_requires_a_snapshot_or_selected_writer(self):
        _, job, saved = self.prepare()
        with self.storage.session() as session:
            with self.assertRaisesRegex(ValueError, "coherent snapshot"):
                self.endpoints(session, job)
            with session.transaction():
                historical, current = self.endpoints(session, job)
                self.assertEqual(historical.revision, saved.revision)
                self.assertEqual(current.revision, saved.revision)

    def test_concurrent_settings_change_cannot_split_events_from_projection(self):
        _, job, saved = self.prepare()
        module = self.reader_module()
        decode = module._settings_endpoint
        pending = []
        appended = Event()

        def update():
            with self.storage.session() as writer:
                append = writer.events.append

                def observed_append(**values):
                    event = append(**values)
                    appended.set()
                    return event

                with patch.object(writer.events, "append", observed_append):
                    return self.save(writer, "remote")

        def save_after_event_read(row, plugin_id):
            if not pending:
                pending.append(pool.submit(update))
                self.assertTrue(appended.wait(5), "concurrent writer did not reach its event")
                if self.commits_during_snapshot:
                    pending[0].result(timeout=5)
            return decode(row, plugin_id)

        with ThreadPoolExecutor(1) as pool:
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                with patch.object(module, "_settings_endpoint", save_after_event_read):
                    historical, current = self.endpoints(session, job)
                self.assertEqual(historical.revision, saved.revision)
                self.assertEqual(current.revision, saved.revision)
            updated = pending[0].result(timeout=5)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            historical, current = self.endpoints(session, job)
            self.assertEqual(historical.revision, saved.revision)
            self.assertEqual(current.revision, updated.revision)

    def test_application_historical_reader_uses_the_selected_snapshot(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        record, _, old = self.prepare()
        with self.storage.session() as session:
            current = self.save(session)
        snapshots = []

        @contextmanager
        def selected_session(*, readonly=False):
            self.assertTrue(readonly)
            with self.storage.session(readonly=readonly) as session:
                snapshot = session.read_snapshot

                @contextmanager
                def counted_snapshot():
                    snapshots.append(True)
                    with snapshot():
                        yield

                with patch.object(session, "read_snapshot", counted_snapshot):
                    yield session

        @contextmanager
        def selected_phase(*, readonly=False, expected_history=None):
            self.assertTrue(readonly)
            with self.storage.phase_session(
                readonly=readonly, expected_history=expected_history
            ) as owner:

                @contextmanager
                def counted_snapshot():
                    snapshots.append(True)
                    with owner.admitted_read() as selected:
                        yield selected

                yield SimpleNamespace(admitted_read=counted_snapshot)

        owner = RelevanceProjectionStorage(
            self.home,
            storage_provider=SimpleNamespace(
                session=selected_session, phase_session=selected_phase
            ),
        )
        self.assertEqual(len(snapshots), 1)
        source = replace(
            source_fixture(),
            source_plugin_id=PLUGIN,
            source_plugin_version=ARTIFACT.plugin_version,
            source_manifest_digest=ARTIFACT.manifest_digest,
        )
        selected = SimpleNamespace(
            settings_revision=current.revision, mode=SimpleNamespace(id="local")
        )
        with owner.read() as storage:
            revision = compatibility._historical_settings_revision(
                self.home, source, selected, source, record, storage=storage
            )
        self.assertEqual(revision, old.revision)
        self.assertEqual(len(snapshots), 2)

    def test_application_read_failure_releases_snapshot_and_next_read_is_fresh(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        with self.storage.session() as session:
            old = self.save(session)
        owner = RelevanceProjectionStorage(self.home, storage_provider=self.storage)
        failure = RuntimeError("synthetic read failure")
        with self.assertRaises(RuntimeError) as observed, owner.read() as storage:
            self.assertEqual(storage.source.session.settings.get(plugin_id=PLUGIN), old)
            raise failure
        self.assertIs(observed.exception, failure)
        with self.storage.session() as session:
            updated = self.save(session, "remote")
        with owner.read() as storage:
            self.assertEqual(storage.source.session.settings.get(plugin_id=PLUGIN), updated)

    def test_application_read_rejects_foreign_captured_history_and_personal_owner(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        owner = RelevanceProjectionStorage(self.home, storage_provider=self.storage)
        foreign_history = replace(
            owner.history, identity=replace(owner.history.identity, store_id=str(uuid4()))
        )
        for field, value in (
            ("_history", foreign_history),
            ("_principal", PrincipalScope(str(uuid4()), str(uuid4()))),
        ):
            with (
                self.subTest(field=field),
                patch.object(owner, field, value),
                self.assertRaises(CoreStorageUnavailable),
                owner.read(),
            ):
                self.fail("Foreign source ownership reached the read body")


class SQLiteSelectedSettingsHistoryTests(SelectedSettingsHistoryContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def reader_module(self):
        from branespace.data_layer.sqlite.relevance.projections import source_settings

        return source_settings


class PostgreSQLSelectedSettingsHistoryTests(
    SelectedSettingsHistoryContract, PostgreSQLRestoreFixture
):
    commits_during_snapshot = True

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def reader_module(self):
        from branespace.data_layer.postgresql.relevance import source_settings

        return source_settings

    def test_unserialized_read_committed_is_not_a_coherent_snapshot(self):
        _, job, _ = self.prepare()
        with self.storage.session() as session:
            session._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            try:
                with self.assertRaisesRegex(ValueError, "coherent snapshot"):
                    self.endpoints(session, job)
            finally:
                session._connection.execute("ROLLBACK")
