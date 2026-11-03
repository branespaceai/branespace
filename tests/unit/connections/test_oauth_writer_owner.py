"""Host ownership cannot be stolen by elapsed time or a second thread/process."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.oauth.writer_owner import (
    OAuthWriterBusy,
    OAuthWriterOwner,
    OAuthWriterUnavailable,
)


class OAuthWriterOwnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-oauth-owner-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / "home"
        self.identity = str(uuid4())

    def test_second_owner_cannot_steal_a_live_lock_and_close_releases_it(self):
        first = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(first.close)
        with self.assertRaises(OAuthWriterBusy):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity, wait_seconds=0.01)
        first.require_current()
        first.close()
        second = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(second.close)
        second.require_current()
        second.close()
        self.assertEqual(second._path.read_bytes(), b"")
        with self.assertRaises(OAuthWriterUnavailable):
            first.require_current()

    def test_process_exit_releases_ownership_without_changing_any_journal_fact(self):
        parent = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        parent.close()
        code = """
import sys
from pathlib import Path
from branespace.app.runtime.oauth.writer_owner import OAuthWriterOwner
owner = OAuthWriterOwner(home=Path(sys.argv[1]), authorization_id=sys.argv[2])
print('held', flush=True)
sys.stdin.readline()
"""
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(self.home), self.identity],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        self.assertEqual(process.stdout.readline(), "held\n")
        with self.assertRaises(OAuthWriterBusy):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        process.communicate("done\n", timeout=5)
        self.assertEqual(process.returncode, 0)
        recovered = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(recovered.close)
        recovered.require_current()
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())

    @unittest.skipIf(os.name == "nt", "POSIX mode bits; Windows validates native DACLs")
    def test_replaced_or_nonprivate_lock_cannot_claim_current_ownership(self):
        owner = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(owner.close)
        os.chmod(owner._path, 0o644)
        with self.assertRaises(OAuthWriterUnavailable):
            owner.require_current()
        owner.close()
        with self.assertRaises(OAuthWriterUnavailable):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity)

    @unittest.skipUnless(os.name == "nt", "Windows private lock admission")
    def test_nonprivate_windows_lock_is_not_adopted(self):
        from branespace.bootstrap.home.paths import ensure_home

        path = ensure_home(self.home) / "config" / f"oauth-writer.{self.identity}.lock"
        # An ordinary token-default DACL is not the exact private lock profile.
        path.write_bytes(b"")
        with self.assertRaises(OAuthWriterUnavailable):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity)

    @unittest.skipUnless(os.name == "nt", "Windows byte-range lock validation")
    def test_windows_owner_rejects_contents_outside_the_locked_byte(self):
        owner = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(owner.close)
        with owner._path.open("r+b") as file:
            file.seek(1)
            file.write(b"x")
        with self.assertRaises(OAuthWriterUnavailable):
            owner.require_current()
        owner.close()
        with self.assertRaises(OAuthWriterUnavailable):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity)


@unittest.skipUnless(sys.platform == "darwin", "stopped-owner witness is explicitly macOS-only")
class StoppedToolOwnerWitnessTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.oauth import writer_owner as oauth_writer_owner

        self.module = oauth_writer_owner
        self.temporary = tempfile.TemporaryDirectory(prefix="branespace-stopped-tool-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        (self.home / "config").mkdir(mode=0o700)
        self.generation = str(uuid4())
        code = """
import http.server,json,sys,threading
from pathlib import Path
from branespace.bootstrap.storage.runtime import personal_storage_runtime
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  body=json.dumps({'runtime_generation_id':sys.argv[2]}).encode()
  self.send_response(200);self.end_headers();self.wfile.write(body)
 def log_message(self,*args):pass
with personal_storage_runtime(Path(sys.argv[1])):
 server=http.server.HTTPServer(('127.0.0.1',0),Handler)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 print(server.server_port,flush=True)
 sys.stdin.readline()
 server.shutdown();server.server_close()
"""
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(self.home),
                self.generation,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop)
        self.port = int(self.process.stdout.readline())
        from datetime import UTC, datetime
        from time import sleep

        from branespace.bootstrap.storage.runtime import RUNTIME_LOCK_FILENAME

        self.guard = self.home / "config" / RUNTIME_LOCK_FILENAME
        # Whole-second recorded dispatch must follow this real guard's birth.
        guard_birth = int(self.guard.stat().st_birthtime)
        while datetime.now(UTC).timestamp() < guard_birth + 1:
            sleep(0.02)
        self.dispatched_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def stop(self):
        if self.process.poll() is None:
            self.process.communicate("stop\n", timeout=5)

    def witness(self, **overrides):
        return self.module._StoppedToolOwnerWitness(
            **(
                {
                    "home": self.home,
                    "owner_pid": self.process.pid,
                    "core_port": self.port,
                    "runtime_generation": self.generation,
                    "dispatched_at": self.dispatched_at,
                }
                | overrides
            )
        )

    def test_live_owner_and_timeout_withhold_proof_then_real_exit_allows_it(self):
        witness = self.witness()
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            witness.require_stopped()
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            witness.wait_until_stopped(1)
        self.stop()
        witness.wait_until_stopped(1)
        witness.require_stopped()

    def test_runtime_mismatch_and_live_sibling_runtime_withhold_proof(self):
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            self.witness(runtime_generation=str(uuid4()))
        witness = self.witness()
        code = """
import sys
from pathlib import Path
from branespace.bootstrap.storage.runtime import personal_storage_runtime
with personal_storage_runtime(Path(sys.argv[1])):
 print('held',flush=True)
 sys.stdin.readline()
"""
        sibling = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(self.home)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(
            lambda: sibling.communicate("done\n", timeout=5) if sibling.poll() is None else None
        )
        self.assertEqual(sibling.stdout.readline(), "held\n")
        self.stop()
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            witness.require_stopped()
        sibling.communicate("done\n", timeout=5)
        witness.require_stopped()

    def test_guard_created_after_dispatch_cannot_prove_old_custody(self):
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            self.witness(dispatched_at="2000-01-01T00:00:00Z")

    def test_substituted_runtime_guard_cannot_close_the_old_use(self):
        witness = self.witness()
        self.stop()
        self.guard.rename(self.guard.with_suffix(".old"))
        self.guard.touch(mode=0o600)
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            witness.require_stopped()

    def test_tracked_live_descendant_withholds_proof_after_owner_exits(self):
        witness = self.witness()
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", "import sys;sys.stdin.readline()"], stdin=subprocess.PIPE
        )
        self.addCleanup(
            lambda: child.communicate(b"done\n", timeout=5) if child.poll() is None else None
        )
        witness._descendants[child.pid] = self.module._macos_process_birth(child.pid)
        self.stop()
        with self.assertRaises(self.module.StoppedToolOwnerUnavailable):
            witness.require_stopped()
        from concurrent.futures import ThreadPoolExecutor
        from time import sleep

        def finish_child():
            sleep(0.2)
            child.communicate(b"done\n", timeout=5)

        with ThreadPoolExecutor(max_workers=1) as pool:
            closing = pool.submit(finish_child)
            witness.wait_until_stopped(3)
            closing.result(timeout=5)
        witness.require_stopped()
