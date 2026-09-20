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

            class LostGraphAcknowledgement(SQLiteUnitOfWork):
                @contextmanager
                def transaction(self):
                    with super().transaction() as scope:
                        yield scope
                    raise TransactionCommitOutcomeUnknownError(
                        "injected lost commit acknowledgement"
                    )

            with (
                patch(
                    "branespace.app.services.artifacts.commands.SQLiteUnitOfWork",
                    LostGraphAcknowledgement,
                ),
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
            self.assertEqual(len(events), 4)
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
            self.assertEqual(len(events), 4)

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
