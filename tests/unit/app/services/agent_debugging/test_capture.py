"""Capacity, privacy exclusions and synchronous lifecycle of diagnostic copies."""

import json
import unittest
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.debugging import capture
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.debugging.values import capture_model_input

PROFILE = "saved-profile"
REVISION = "sha256:" + "a" * 64


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = AgentModelInputCaptureStore(_clock=lambda: self.now, _wall_clock=lambda: 1000)

    def record(self, *, move="move-1", text="private text", revision=REVISION, request=None):
        self.store.record(
            metadata={"preset_id": PROFILE, "preset_revision": revision, "move_id": move},
            request=request
            or {
                "schema_version": 3,
                "instructions": "instruction",
                "input": [{"type": "text", "text": text}],
                "generation": {},
            },
            layout=SimpleNamespace(
                references=(SimpleNamespace(kind="transient", handle_ordinal=0),),
                text_inputs=(text,),
                instruction_references=(),
                instruction_texts=(),
                text_composition="ordered_text.v1",
                memory_recall_move=None,
            ),
        )

    def test_lease_and_copy_have_independent_monotonic_expiry(self):
        initial = self.store.enable(PROFILE, REVISION)
        self.now = 800
        self.record()
        self.assertEqual(
            self.store.describe(PROFILE, REVISION)["enabled_until"], initial["enabled_until"]
        )
        self.now = 900
        self.assertFalse(self.store.describe(PROFILE, REVISION)["enabled"])
        self.assertIsNotNone(self.store.snapshot("move-1"))
        self.record(move="too-late")
        self.assertIsNone(self.store.snapshot("too-late"))
        self.now = 1700
        self.assertEqual(self.store.snapshots(PROFILE), [])

    def test_oversized_request_has_metadata_only_not_truncated_text(self):
        self.store.enable(PROFILE, REVISION)
        self.record(text="x" * capture.MAX_SNAPSHOT_BYTES)
        snapshot = self.store.snapshot("move-1")
        self.assertEqual(snapshot["payload_state"], "omitted")
        self.assertEqual(snapshot["omission_reason"], "snapshot_byte_limit")
        self.assertNotIn("request", snapshot)
        self.assertNotIn("layout", snapshot)
        self.assertLess(len(json.dumps(snapshot)), 1024)

    def test_clear_waits_for_current_copy_and_no_late_repopulation_occurs(self):
        for action in ("clear", "disable"):
            with self.subTest(action=action):
                self.store.enable(PROFILE, REVISION)
                entered, release, cleared = Event(), Event(), Event()
                original = capture.request_and_layout

                def blocked(*args, entered=entered, release=release, original=original):
                    entered.set()
                    self.assertTrue(release.wait(3))
                    return original(*args)

                def clear(action=action, cleared=cleared):
                    getattr(self.store, action)(PROFILE, REVISION)
                    cleared.set()

                with patch.object(capture, "request_and_layout", blocked):
                    recorder = Thread(target=self.record)
                    recorder.start()
                    self.assertTrue(entered.wait(3))
                    clearer = Thread(target=clear)
                    clearer.start()
                    try:
                        self.assertFalse(cleared.wait(0.02))
                    finally:
                        release.set()
                        recorder.join(3)
                        clearer.join(3)
                self.assertTrue(cleared.is_set())
                self.assertEqual(self.store.snapshots(PROFILE), [])

    def test_capture_failure_and_broken_observer_are_non_fatal(self):
        self.store.enable(PROFILE, REVISION)
        with patch.object(
            capture, "request_and_layout", side_effect=RuntimeError("private detail")
        ):
            self.record()
        self.assertIsNone(self.store.snapshot("move-1"))
        capture_model_input(
            object(),
            profile={},
            identity=None,
            move=None,
            request=None,
            layout=None,
            request_schema_id=None,
            model_contract_id=None,
            model_contract_digest=None,
        )
