"""Initial consent may use only the canonical current turn's submitted goal."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
)
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class FunctionToolTurnInputTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.f.set_up_authorized(self)
        self.home = self.f.prepared.profile.home

    def test_self_restoring_foreign_identity_reader_keeps_ordinary_refusal(self):
        before = self.f.owner.harness.events.list_events()
        entered, completed, composed = [], [], []
        original_read = SQLiteLocalIdentityStore.read
        previous_profile = sys.getprofile()
        with TemporaryDirectory() as root:
            provider = sqlite_storage_provider(initialized_home(Path(root)))
            with provider.session(readonly=True) as foreign, foreign.read_snapshot():
                foreign_reader = foreign.local_identity.read
                expected = foreign_reader()

                def lookup(owner, name):
                    if name == "read":
                        frame = sys._getframe(1)
                        while frame is not None:
                            if frame.f_code.co_name == "_turn_for_consent":
                                SQLiteLocalIdentityStore.__getattribute__ = object.__getattribute__
                                entered.append(owner)
                                return foreign_reader
                            frame = frame.f_back
                    return object.__getattribute__(owner, name)

                def observe(frame, event, result):
                    if (
                        event == "return"
                        and frame.f_code is original_read.__code__
                        and frame.f_locals.get("self") is foreign.local_identity
                    ):
                        completed.append(result)
                    if (
                        event == "call"
                        and frame.f_code.co_filename.endswith("/turns/consent_reads.py")
                        and frame.f_code.co_name == "_acquire"
                    ):
                        composed.append(True)

                with patch.object(SQLiteLocalIdentityStore, "__getattribute__", lookup):
                    try:
                        sys.setprofile(observe)
                        with self.assertRaises(FunctionToolInitialConsentUnavailable):
                            capture_function_tool_initial_authority(self.f.prepared)
                    finally:
                        sys.setprofile(previous_profile)
                self.assertEqual(len(entered), 1)
                self.assertIsNot(entered[0], foreign.local_identity)
                self.assertEqual(completed, [expected])
                self.assertEqual(composed, [])
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
