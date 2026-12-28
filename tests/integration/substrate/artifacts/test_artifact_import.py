from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.artifacts import (
    ArtifactImportError,
    import_artifact_from_local_http,
    read_local_artifact_file,
)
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

    def test_local_file_reader_rejects_symbolic_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.txt"
            target.write_bytes(b"private")
            link = root / "link.txt"
            link.symlink_to(target)

            with self.assertRaisesRegex(ArtifactImportError, "symbolic links"):
                read_local_artifact_file(link)


if __name__ == "__main__":
    unittest.main()
