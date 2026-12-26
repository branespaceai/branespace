"""Test-only container process transport; never production executable admission evidence."""

import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.postgresql.database.native_tools import PostgreSQLTools


class DockerPostgreSQLTools(PostgreSQLTools):
    def __init__(self, destination, *, container=None):
        container = container or os.environ.get("BRANESPACE_TEST_POSTGRES_CONTAINER")
        docker = shutil.which("docker")
        if not container or docker is None:
            raise unittest.SkipTest(
                "Native utility rehearsal requires Docker and an explicit "
                "BRANESPACE_TEST_POSTGRES_CONTAINER (or container argument)."
            )
        super().__init__(Path("/usr/local/bin/pg_dump"), Path("/usr/local/bin/pg_restore"))
        object.__setattr__(self, "_destination", destination)
        object.__setattr__(self, "_container", container)
        object.__setattr__(self, "_docker", docker)

    def _command(self, kind, arguments):
        # Synthetic fixture uses its container-local trust socket, never a
        # password argument or a production credential/certificate workaround.
        return [
            self._docker,
            "exec",
            "-i",
            "-e",
            "PGHOST=/var/run/postgresql",
            "-e",
            "PGUSER=" + self._destination.user,
            "-e",
            "PGDATABASE=" + self._destination.database,
            self._container,
            kind,
            *arguments,
        ]

    def _run(self, kind, arguments, *, environment=None, **kwargs):
        # Docker's own local context resolution requires HOME. The underlying
        # PG child gets only the explicit synthetic socket/user/database above.
        return super()._run(
            kind,
            arguments,
            environment={"HOME": os.path.expanduser("~"), "PATH": os.defpath, "LC_ALL": "C"},
            **kwargs,
        )


def capture_archive(case, history, filename):
    """Capture now and let the test choose when to replace the departed history."""
    from branespace.data_layer.postgresql.database.native_tools import (
        export_core,
        prepare_replacement,
    )

    namespace = case.bound_namespace(history)
    departed = namespace.drain()
    path = Path(case.enterContext(tempfile.TemporaryDirectory())) / filename
    tools = DockerPostgreSQLTools(case.operator)
    with (
        namespace.capture(expected_history=history, departed=departed) as lease,
        lease.snapshot() as snapshot,
    ):
        artifact = export_core(snapshot, tools, case.operator, path)
    transition = replace(
        case.transition(history, departed),
        backup_digest=artifact.archive_digest,
        fingerprint_digest=artifact.fingerprint.digest,
    )

    def restore():
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, case.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                case.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        return current

    return restore
