"""Host ownership cannot be stolen by elapsed time or a second thread/process."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.oauth_writer_owner import (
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
        self.assertEqual(second._path.read_bytes(), b"")
        with self.assertRaises(OAuthWriterUnavailable):
            first.require_current()

    def test_process_exit_releases_ownership_without_changing_any_journal_fact(self):
        parent = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        parent.close()
        code = """
import sys
from pathlib import Path
from branespace.app.runtime.oauth_writer_owner import OAuthWriterOwner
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

    def test_replaced_or_nonprivate_lock_cannot_claim_current_ownership(self):
        owner = OAuthWriterOwner(home=self.home, authorization_id=self.identity)
        self.addCleanup(owner.close)
        os.chmod(owner._path, 0o644)
        with self.assertRaises(OAuthWriterUnavailable):
            owner.require_current()
        owner.close()
        with self.assertRaises(OAuthWriterUnavailable):
            OAuthWriterOwner(home=self.home, authorization_id=self.identity)
