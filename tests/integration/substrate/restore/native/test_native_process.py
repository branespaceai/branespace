"""Host process custody evidence independent of the Docker PostgreSQL transport."""

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
from branespace.data_layer.postgresql.database.native_tools import (
    PostgreSQLTools,
    _environment,
    _hash,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class NativeProcessCustodyTests(unittest.TestCase):
    def tools(self):
        # Python is a deterministic process fixture, never a qualified pg tool.
        return PostgreSQLTools(Path(sys.executable), Path(sys.executable))

    def test_password_is_private_child_environment_not_argv_and_stderr_is_discarded(self):
        secret = "synthetic-credential-value-only-for-this-test"
        destination = PostgreSQLDestination(
            "127.0.0.1",
            5432,
            "synthetic",
            "synthetic",
            "synthetic",
            lambda: secret,
            local_tcp=True,
        )
        script = (
            "import json,os,sys; "
            'value=os.environ["PGPASSWORD"]; '
            "sys.stderr.write(value); "
            'print(json.dumps({"environment_present":bool(value),'
            '"argument_contains_secret":any(value in a for a in sys.argv),'
            '"ambient_absent":"BRANESPACE_SYNTHETIC_AMBIENT" not in os.environ,'
            '"windows_root_present":os.name!="nt" or bool(os.environ.get("SYSTEMROOT"))}))'
        )

        with (
            patch.dict(os.environ, {"BRANESPACE_SYNTHETIC_AMBIENT": secret}),
            _environment(destination) as environment,
        ):
            result = self.tools()._run(
                "pg_dump", ["-c", script], environment=environment, deadline=time.monotonic() + 5
            )
        self.assertNotIn(secret.encode(), result)
        self.assertEqual(
            json.loads(result),
            {
                "environment_present": True,
                "argument_contains_secret": False,
                "ambient_absent": True,
                "windows_root_present": True,
            },
        )

    def test_real_timed_out_child_is_killed_and_reaped_before_return(self):
        script = "import os,time; print(os.getpid(),flush=True); time.sleep(60)"
        spawn, children = subprocess.Popen, []

        def capture(*args, **kwargs):
            process = spawn(*args, **kwargs)
            children.append(process)
            return process

        with tempfile.TemporaryFile() as evidence, patch.object(subprocess, "Popen", capture):
            with self.assertRaises(CoreStorageUnavailable):
                self.tools()._run(
                    "pg_dump", ["-c", script], output=evidence, deadline=time.monotonic() + 1
                )
            evidence.seek(0)
            pid = int(evidence.read())
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].pid, pid)
            self.assertIsNotNone(children[0].returncode)
            self.assertNotEqual(children[0].wait(timeout=0), 0)
            if os.name == "posix":
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(pid, os.WNOHANG)

    def test_native_version_accepts_only_exact_version_with_one_platform_newline(self):
        from branespace.data_layer.postgresql.database.native_tools import TOOL_VERSION

        for ending in (b"\n", b"\r\n"):
            versions = [
                f"{kind} (PostgreSQL) {TOOL_VERSION}".encode() + ending
                for kind in ("pg_dump", "pg_restore")
            ]
            with patch.object(PostgreSQLTools, "_run", side_effect=versions):
                self.tools().qualify(deadline=time.monotonic() + 5)
        for suffix in (b"", b"\n\n", b"\r\nextra", b" (Homebrew)\n", b" (Debian)\n"):
            with (
                patch.object(
                    PostgreSQLTools,
                    "_run",
                    return_value=f"pg_dump (PostgreSQL) {TOOL_VERSION}".encode() + suffix,
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.tools().qualify(deadline=time.monotonic() + 5)

    def test_absent_or_wrong_version_tools_refuse_before_archive_work(self):
        with self.assertRaises(CoreStorageUnavailable):
            self.tools().qualify(deadline=time.monotonic() + 5)
        missing = PostgreSQLTools(
            Path("/nonexistent/branespace/pg_dump"), Path("/nonexistent/branespace/pg_restore")
        )
        with self.assertRaises(CoreStorageUnavailable):
            missing.qualify(deadline=time.monotonic() + 5)

    def test_hashing_has_finite_per_chunk_deadline_and_resolver_errors_are_content_free(self):
        stream = io.BytesIO(b"PGDMP" + b"x" * 1024)
        with self.assertRaisesRegex(CoreStorageUnavailable, "hashing deadline"):
            _hash(stream, time.monotonic() - 1)

        def failed():
            raise ValueError("synthetic-secret-must-not-leak")

        destination = PostgreSQLDestination(
            "127.0.0.1",
            5432,
            "synthetic",
            "synthetic",
            "synthetic",
            failed,
            local_tcp=True,
        )
        with self.assertRaises(CoreStorageUnavailable) as observed, _environment(destination):
            self.fail("failed resolver admitted")
        self.assertNotIn("synthetic-secret", str(observed.exception))
