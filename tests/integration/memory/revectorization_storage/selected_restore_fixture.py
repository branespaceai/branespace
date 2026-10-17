"""Disposable current-schema recovery profiles; never repin qualified artifacts."""

import importlib
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import storage_payload_digest


def pin_disposable_schema(test, engine):
    package = "branespace.data_layer." + engine + ".database"
    catalog = importlib.import_module(package + ".catalog")
    connection = importlib.import_module(package + ".connection")
    test.directory = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    profile = test.directory / "profile"
    profile.mkdir()
    with connection.open_connection(test.operator) as database:
        expected = catalog.catalog_profile(catalog.read_catalog(database))
    (profile / "fingerprint_profile.json").write_text(json.dumps(expected))
    if engine == "postgresql":
        from branespace.data_layer.postgresql.database.native_tools import (
            TOOL_VERSION,
            normalized_archive_roster,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        test.tools = DockerPostgreSQLTools(test.operator)
        deadline = time.monotonic() + 30
        test.tools.qualify(deadline=deadline)
        with tempfile.TemporaryFile() as archive:
            test.tools._run(
                "pg_dump",
                [
                    "--format=custom",
                    "--no-owner",
                    "--no-acl",
                    "--schema=" + test.operator.namespace,
                ],
                output=archive,
                deadline=deadline,
            )
            archive.seek(0)
            raw = test.tools._run("pg_restore", ["--list"], source=archive, deadline=deadline)
        roster = normalized_archive_roster(raw, test.operator.namespace)
        (profile / "archive_profile.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tool_version": TOOL_VERSION,
                    "object_count": len(roster),
                    "roster_digest": storage_payload_digest(roster),
                }
            )
        )
    # Capture an exact disposable baseline, then retain every real comparison.
    # Production catalog/roster resources remain unchanged and fail closed.
    real_files = catalog.resources.files
    test.enterContext(
        patch.object(
            catalog.resources,
            "files",
            side_effect=lambda name: profile if name == package else real_files(name),
        )
    )


def native_export(test, snapshot, path):
    if test.engine == "postgresql":
        from branespace.data_layer.postgresql.database.native_tools import export_core

        return export_core(snapshot, test.tools, test.operator, path)
    module = importlib.import_module("branespace.data_layer." + test.engine + ".runtime.archive")
    return module.export_core(snapshot, path)


def native_replacement(test, lease, path, artifact, *, digest=None):
    if test.engine == "postgresql":
        from branespace.data_layer.postgresql.database.native_tools import prepare_replacement

        return prepare_replacement(
            lease,
            test.tools,
            test.operator,
            path,
            digest or artifact.archive_digest,
            artifact.fingerprint,
        )
    module = importlib.import_module("branespace.data_layer." + test.engine + ".runtime.archive")
    return module.prepare_replacement(
        lease,
        archive_path=path,
        expected_archive_digest=digest or artifact.archive_digest,
        expected_fingerprint=artifact.fingerprint,
    )


def native_retention(test, snapshot, artifact):
    module = importlib.import_module("branespace.data_layer." + test.engine + ".runtime.retained")
    fingerprint = artifact.fingerprint
    return module.capture_retained_tail(
        snapshot,
        backup_history_id=fingerprint.history.history_id,
        backup_event_id=fingerprint.event_id,
        backup_event_sequence=fingerprint.event_sequence,
    )
