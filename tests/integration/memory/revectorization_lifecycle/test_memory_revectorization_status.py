from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.revectorizations.operator.dtos import (
    MemoryRevectorizationStatusResult,
)
from branespace.app.services.memory.revectorizations.operator.queries import (
    get_memory_revectorization_status,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

MISSING_JOB_ID = "123e4567-e89b-42d3-a456-426614174000"


class MemoryRevectorizationStatusTests(unittest.TestCase):
    def test_missing_wrong_type_and_invalid_inputs_are_closed(self) -> None:
        home = self._fresh_home()
        missing = self._status(home, MISSING_JOB_ID)
        malformed = self._status(home, "not-a-job-id")
        noncanonical = self._status(home, MISSING_JOB_ID.upper())
        with select_core_storage(home) as selected:
            invalid_home = get_memory_revectorization_status(
                storage_provider=selected.conversation_storage(),
                app_home="not-a-path",  # type: ignore[arg-type]
                job_id=MISSING_JOB_ID,
            )
        unavailable_home = home / "missing-home"
        unavailable = get_memory_revectorization_status(
            storage_provider=sqlite_storage_provider(unavailable_home),
            app_home=unavailable_home,
            job_id=MISSING_JOB_ID,
        )
        self.assertFalse(database_path(unavailable_home).exists())
        with closing(connect_existing_database(database_path(home))) as connection:
            wrong_type = SQLiteRuntimeStore(connection).create_job(
                job_type="fixture.other.job",
                payload={"private": "must-not-be-read-as-Memory"},
            )
        wrong_type_result = self._status(home, wrong_type.id)

        self.assertEqual(missing.result_state, "not_found")
        self.assertEqual(missing.job_id, MISSING_JOB_ID)
        self.assertEqual(wrong_type_result.result_state, "not_found")
        self.assertEqual(wrong_type_result.job_id, wrong_type.id)
        for result in (malformed, noncanonical, invalid_home):
            self.assertEqual(result.result_state, "input_invalid")
            self.assertIsNone(result.job_id)
        self.assertEqual(unavailable.result_state, "unavailable")
        self.assertEqual(unavailable.job_id, MISSING_JOB_ID)

    def test_status_dto_rejects_partial_or_diagnostic_projection_shapes(self) -> None:
        with self.assertRaisesRegex(ValueError, "complete projection"):
            MemoryRevectorizationStatusResult(
                result_state="found",
                result_reason="Memory revectorization status found.",
                job_id=MISSING_JOB_ID,
            )
        with self.assertRaisesRegex(ValueError, "cannot expose"):
            MemoryRevectorizationStatusResult(
                result_state="unavailable",
                result_reason="Memory revectorization status is unavailable.",
                job_id=MISSING_JOB_ID,
                job_type=MEMORY_REVECTORIZE_JOB_TYPE,
            )
        with self.assertRaisesRegex(ValueError, "does not match"):
            MemoryRevectorizationStatusResult(
                result_state="not_found",
                result_reason="raw sqlite diagnostic",
                job_id=MISSING_JOB_ID,
            )

    def _fresh_home(self) -> Path:
        return initialized_home(Path(self.enterContext(tempfile.TemporaryDirectory())))

    @staticmethod
    def _status(home: Path, job_id: str) -> MemoryRevectorizationStatusResult:
        with select_core_storage(home) as selected:
            return get_memory_revectorization_status(
                storage_provider=selected.conversation_storage(),
                app_home=home,
                job_id=job_id,
            )


if __name__ == "__main__":
    unittest.main()
