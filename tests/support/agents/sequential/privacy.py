"""Inspect durable Agent audit surfaces without excluding the selected Memory corpus."""

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest import TestCase

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.storage_inspection.runs import SQLiteSequentialInspectionSnapshotReader


def assert_private_surfaces_absent(
    test: TestCase,
    app_home: Path,
    *,
    job_id: str,
    expected_classification: str,
    sentinels: tuple[str, ...],
    exact_worker_pid: int,
    required_event_types: tuple[str, ...],
    required_relations: tuple[tuple[str, int], ...],
    retained_memory_text: str | None = None,
) -> None:
    inspection = SequentialAgentRunInspector(
        SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
    ).inspect(job_id=job_id)
    test.assertEqual(inspection.classification, expected_classification)
    inspection_payload = to_json_compatible(inspection.to_payload())
    path = database_path(app_home)
    permitted_values = 0
    all_rows: dict[str, tuple[tuple[Any, ...], ...]] = {}
    audit_rows: dict[str, tuple[tuple[Any, ...], ...]] = {}
    with closing(connect_existing_database(path)) as connection:
        event_types = tuple(
            row[0] for row in connection.execute("SELECT event_type FROM events ORDER BY sequence")
        )
        relation_rows = tuple(
            connection.execute("SELECT id, relation_type FROM relations ORDER BY created_at, id")
        )
        table_names = tuple(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        for name in table_names:
            if type(name) is not str or not name.replace("_", "").isalnum():
                raise AssertionError("Core SQLite table name is unsafe")
            cursor = connection.execute(f'SELECT * FROM "{name}"')
            columns = tuple(column[0] for column in cursor.description)
            rows = tuple(tuple(row) for row in cursor)
            all_rows[name] = rows
            if name == "memory_corpus_revisions" and retained_memory_text is not None:
                proposition_index = columns.index("proposition_text")
                checked_rows = []
                for row in rows:
                    checked = list(row)
                    if checked[proposition_index] == retained_memory_text:
                        permitted_values += 1
                        checked[proposition_index] = "<retained proposition>"
                    checked_rows.append(tuple(checked))
                audit_rows[name] = tuple(checked_rows)
            else:
                audit_rows[name] = rows
        for event_type in required_event_types:
            test.assertIn(event_type, event_types)
        for relation_type, expected_count in required_relations:
            ids = tuple(row[0] for row in relation_rows if row[1] == relation_type)
            test.assertEqual(len(ids), 1)
            count = connection.execute(
                "SELECT COUNT(*) FROM relation_participants WHERE relation_id = ?", (ids[0],)
            ).fetchone()[0]
            test.assertEqual(count, expected_count)

    test.assertEqual(permitted_values, 0 if retained_memory_text is None else 1)
    for sentinel in sentinels:
        test.assertNotIn(sentinel, repr(audit_rows), msg="private text entered audit rows")
        test.assertNotIn(sentinel, repr(inspection_payload), msg="private text entered inspection")
        if sentinel != retained_memory_text:
            for candidate in path.parent.glob(path.name + "*"):
                test.assertNotIn(
                    sentinel.encode(),
                    candidate.read_bytes(),
                    msg=f"private text persisted in {candidate.name}",
                )
    test.assertFalse(_contains_exact_scalar(all_rows, exact_worker_pid))
    test.assertFalse(_contains_exact_scalar(inspection_payload, exact_worker_pid))


def _contains_exact_scalar(value: Any, target: int) -> bool:
    if type(value) is int:
        return value == target
    if isinstance(value, Mapping):
        return any(
            _contains_exact_scalar(key, target) or _contains_exact_scalar(item, target)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_exact_scalar(item, target) for item in value)
    return False
