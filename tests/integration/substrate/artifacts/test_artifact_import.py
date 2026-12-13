from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.artifacts import (
    ArtifactImportError,
    ArtifactImportOutcomeUnknown,
    import_artifact,
    import_artifact_from_local_http,
    read_local_artifact_file,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.support.plugins.lifecycle import initialized_home

PLUGIN_SOURCE_ROOT = Path(__file__).parents[4] / "plugins"


class ArtifactImportTests(unittest.TestCase):
    def test_http_receipt_survives_owner_close_failure_without_reimport(self):
        from dataclasses import replace

        from branespace.app.runtime.storage import selection
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with tempfile.TemporaryDirectory() as directory:
            home = initialized_home(Path(directory))
            selected = selection.select_core_storage(home)

            def close():
                selected.close()
                raise CoreStorageUnavailable("private native close detail")

            owned = replace(selected, _services=replace(selected._services, close=close))
            arguments = dict(
                home=home,
                authority_scope="app_home:test",
                idempotency_key="owner-close",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                content=b"retained content",
                display_name="proof.txt",
                media_type="text/plain",
            )
            with (
                patch.object(selection, "select_core_storage", return_value=owned) as choose,
                self.assertLogs(selection.__name__, level="WARNING") as logs,
            ):
                completed = import_artifact_from_local_http(**arguments)
            self.assertEqual(completed.result_state, "completed")
            choose.assert_called_once_with(home)
            self.assertNotIn("private native", " ".join(logs.output))
            duplicate = import_artifact_from_local_http(**arguments)
            self.assertEqual(duplicate.result_state, "duplicate_completed")
            self.assertEqual(duplicate.artifact_id, completed.artifact_id)

    def test_lost_graph_commit_acknowledgement_keeps_import_unknown_and_fenced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            arguments = dict(
                home=app_home,
                authority_scope="test:artifact-unknown",
                idempotency_key="lost-graph-ack",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                content=b"committed artifact",
                display_name="example.txt",
                media_type="text/plain",
            )

            original_transaction = SQLiteUnitOfWork.transaction

            @contextmanager
            def lost_graph_acknowledgement(unit, *, defer_unstarted: bool = False):
                before = unit._connection.execute(
                    "SELECT count(*) FROM branes WHERE brane_type='core.artifact'"
                ).fetchone()[0]
                with original_transaction(unit, defer_unstarted=defer_unstarted) as scope:
                    yield scope
                after = unit._connection.execute(
                    "SELECT count(*) FROM branes WHERE brane_type='core.artifact'"
                ).fetchone()[0]
                if after > before:
                    raise TransactionCommitOutcomeUnknownError(
                        "injected lost commit acknowledgement"
                    )

            with (
                patch.object(SQLiteUnitOfWork, "transaction", lost_graph_acknowledgement),
                self.assertRaises(ArtifactImportOutcomeUnknown),
            ):
                import_artifact_from_local_http(**arguments)
            duplicate = import_artifact_from_local_http(**arguments)
            self.assertEqual(duplicate.result_state, "duplicate_in_progress")
            self.assertEqual(duplicate.idempotency_record_state, "in_progress")
            self.assertIsNone(duplicate.artifact_id)
            with closing(connect_database(database_path(app_home))) as connection:
                artifacts = connection.execute(
                    "SELECT COUNT(*) FROM branes WHERE brane_type = 'core.artifact'"
                ).fetchone()[0]
            self.assertEqual(artifacts, 1)

    def test_known_graph_failure_still_records_failed_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            arguments = dict(
                home=app_home,
                authority_scope="test:artifact-failed",
                idempotency_key="known-failure",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                content=b"failed artifact",
                display_name="example.txt",
                media_type="text/plain",
            )
            with (
                patch(
                    "branespace.app.services.artifacts.commands.record_artifact_graph_in_current_transaction",
                    side_effect=ArtifactImportError("known rejection"),
                ),
                self.assertRaises(ArtifactImportError),
            ):
                import_artifact_from_local_http(**arguments)
            duplicate = import_artifact_from_local_http(**arguments)
            self.assertEqual(duplicate.result_state, "duplicate_failed")

    def test_ownership_projection_failure_rolls_back_all_artifact_facts(self):
        from branespace.kernel.domain.governance.identity import ResourceAuthorityError

        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            with closing(connect_database(database_path(app_home))) as connection:
                before = SQLiteEventStore(connection).list_events()
            with (
                patch(
                    "branespace.app.services.artifacts.commands.record_resource_ownership",
                    side_effect=ResourceAuthorityError("injected ownership failure"),
                ),
                self.assertRaises(ArtifactImportError),
            ):
                import_artifact(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    content=b"unpublished artifact",
                    display_name="file.txt",
                    media_type="text/plain",
                    command_origin="local.cli",
                )
            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), before)
                self.assertEqual(
                    connection.execute(
                        "SELECT count(*) FROM branes WHERE brane_type IN ('core.artifact','core.artifact.version')"
                    ).fetchone()[0],
                    0,
                )

    def test_import_creates_exact_artifact_version_and_content_graph(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            content = b"local artifact bytes"

            result = import_artifact(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="example.png",
                media_type="image/png",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            )

            self.assertEqual(result.display_name, "example.png")
            self.assertEqual(result.media_type, "image/png")
            self.assertEqual(result.content_size_bytes, len(content))
            self.assertEqual(
                LocalObjectStore(root=app_home / "objects").get(ObjectId(result.content_object_id)),
                content,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                branes = SQLiteBraneStore(connection)
                relations = SQLiteRelationStore(connection)
                artifact = branes.get_brane(result.artifact_id)
                version = branes.get_brane(result.version_id)
                artifact_version = relations.get_relation(result.artifact_version_relation_id)
                version_content = relations.get_relation(result.version_content_relation_id)
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(artifact.brane_type if artifact else None, "core.artifact")
            self.assertEqual(
                version.brane_type if version else None,
                "core.artifact.version",
            )
            self.assertEqual(
                artifact_version.relation_type if artifact_version else None,
                "core.artifact.has_version",
            )
            self.assertEqual(
                version_content.relation_type if version_content else None,
                "core.artifact.has_content_object",
            )
            self.assertEqual(
                sum(
                    event.event_type == "kernel.brane.created"
                    and event.payload.get("brane_type")
                    in {"core.artifact", "core.artifact.version"}
                    for event in events
                ),
                2,
            )
            self.assertNotIn("example.png", repr(events))

    def test_http_import_is_idempotent_and_conflicts_before_another_graph(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))
            arguments = {
                "home": app_home,
                "authority_scope": "app_home:test",
                "idempotency_key": "artifact-import-1",
                "plugin_source_roots": (PLUGIN_SOURCE_ROOT,),
                "content": b"same bytes",
                "display_name": "example.txt",
                "media_type": "text/plain",
                "actor_id": "local.node.operator",
            }

            created = import_artifact_from_local_http(**arguments)
            duplicate = import_artifact_from_local_http(**arguments)
            conflict = import_artifact_from_local_http(
                **{**arguments, "content": b"different bytes"}
            )

            self.assertEqual(created.result_state, "completed")
            self.assertEqual(duplicate.result_state, "duplicate_completed")
            self.assertEqual(duplicate.artifact_id, created.artifact_id)
            self.assertEqual(conflict.result_state, "idempotency_conflict")
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                sum(
                    event.event_type == "kernel.brane.created"
                    and event.payload.get("brane_type")
                    in {"core.artifact", "core.artifact.version"}
                    for event in events
                ),
                2,
            )

    def test_missing_home_and_explicit_falsey_provider_never_initialize_or_fallback(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        class Unavailable:
            calls = 0

            def __bool__(self):
                return False

            def session(self, *, readonly=False):
                self.calls += 1
                raise ConversationStorageError("PRIVATE_DESTINATION")

        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            arguments = dict(
                home=missing,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                content=b"private",
                display_name="file.txt",
                media_type="text/plain",
                command_origin="local.cli",
            )
            with self.assertRaises(ArtifactImportError):
                import_artifact(**arguments)
            self.assertFalse(missing.exists())
            provider = Unavailable()
            with self.assertRaises(ArtifactImportError) as failed:
                import_artifact(**arguments, storage_provider=provider)
            self.assertEqual(provider.calls, 1)
            self.assertNotIn("PRIVATE", str(failed.exception))
            self.assertFalse(missing.exists())

    def test_replaced_store_after_selection_cannot_receive_artifact(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original, foreign = initialized_home(root / "first"), initialized_home(root / "foreign")
            selected = select_core_storage(original).conversation_storage()
            # Two independently initialized stores; replace only the disposable target file.
            database_path(original).write_bytes(database_path(foreign).read_bytes())
            with self.assertRaises(ArtifactImportError):
                import_artifact(
                    home=original,
                    storage_provider=selected,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    content=b"private",
                    display_name="file.txt",
                    media_type="text/plain",
                    command_origin="local.cli",
                )
            self.assertFalse((original / "objects" / "sha256").exists())

    def test_local_file_reader_rejects_symbolic_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.txt"
            target.write_bytes(b"private")
            link = root / "link.txt"
            link.symlink_to(target)

            with self.assertRaisesRegex(ArtifactImportError, "symbolic links"):
                read_local_artifact_file(link)

    def test_validation_precedes_object_publication(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_home = initialized_home(Path(directory))

            with self.assertRaisesRegex(ArtifactImportError, "display name"):
                import_artifact(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    content=b"content",
                    display_name="../private.txt",
                    media_type="text/plain",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            self.assertFalse((app_home / "objects" / "sha256").exists())


if __name__ == "__main__":
    unittest.main()
