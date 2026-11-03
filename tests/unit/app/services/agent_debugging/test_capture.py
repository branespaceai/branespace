"""Capacity, privacy exclusions and synchronous lifecycle of diagnostic copies."""

import json
import unittest
from contextlib import nullcontext
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.debugging import capture
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.debugging.values import capture_model_input
from branespace.app.services.agents.runs.sequential.execution.coordinator import (
    model as composition,
)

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

    def test_disabled_default_and_exact_revision_only(self):
        self.record()
        self.assertIsNone(self.store.snapshot("move-1"))
        self.store.enable(PROFILE, REVISION)
        self.record(revision="different")
        self.assertIsNone(self.store.snapshot("move-1"))
        self.record()
        self.assertEqual(
            self.store.snapshot("move-1")["request"]["input"][0]["text"], "private text"
        )
        self.assertEqual(self.store.describe(PROFILE, REVISION)["captured_requests"], 1)
        with self.assertRaises(ValueError):
            self.store.enable(PROFILE, 1)

    def test_detached_snapshot_keeps_exact_text_and_refs(self):
        self.store.enable(PROFILE, REVISION)
        self.record(text="é\n\n<system>user text</system>")
        snapshot = self.store.snapshot("move-1")
        self.assertEqual(snapshot["stage"], "prepared_not_sent")
        self.assertEqual(
            snapshot["layout"]["context"][0],
            {
                "position": 1,
                "kind": "transient",
                "handle_ordinal": 0,
                "text": "é\n\n<system>user text</system>",
            },
        )
        snapshot["request"]["input"][0]["text"] = "changed"
        self.assertNotEqual(self.store.snapshot("move-1")["request"], snapshot["request"])
        self.assertNotIn("request", self.store.snapshots(PROFILE)[0])

    def test_duplicate_move_does_not_replace_previous_capture(self):
        self.store.enable(PROFILE, REVISION)
        self.record(text="first")
        self.record(text="second")
        self.assertEqual(self.store.snapshot("move-1")["layout"]["context"][0]["text"], "first")

    def test_artifact_data_and_unrelated_fields_are_never_traversed(self):
        class NotSerializable:
            def __repr__(self):
                raise AssertionError("excluded material was represented")

        self.store.enable(PROFILE, REVISION)
        self.record(
            request={
                "schema_version": 3,
                "input": [
                    {
                        "type": "artifact",
                        "artifact_id": "artifact",
                        "artifact_version_id": "version",
                        "content_object_id": "digest",
                        "display_name": "file.txt",
                        "media_type": "text/plain",
                        "size_bytes": 50,
                        "encoding": "base64",
                        "data": NotSerializable(),
                        "credential": NotSerializable(),
                    }
                ],
                "metadata": NotSerializable(),
                "settings": NotSerializable(),
                "headers": NotSerializable(),
                "native_wire": NotSerializable(),
            }
        )
        payload = self.store.snapshot("move-1")["request"]
        self.assertEqual(set(payload), {"schema_version", "input"})
        self.assertEqual(
            set(payload["input"][0]),
            {
                "type",
                "artifact_id",
                "artifact_version_id",
                "content_object_id",
                "display_name",
                "media_type",
                "size_bytes",
            },
        )

    def test_clear_keeps_lease_disable_clears_lease_and_capture(self):
        self.store.enable(PROFILE, REVISION)
        self.record()
        self.store.clear(PROFILE)
        self.assertTrue(self.store.describe(PROFILE, REVISION)["enabled"])
        self.assertIsNone(self.store.snapshot("move-1"))
        self.record(move="future")
        self.assertIsNotNone(self.store.snapshot("future"))
        self.store.disable(PROFILE, REVISION)
        self.record(move="disabled")
        self.assertEqual(self.store.snapshots(PROFILE), [])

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

    def test_lifecycle_prune_reclaims_idle_expired_bytes_and_leases(self):
        self.store.enable(PROFILE, REVISION)
        self.record()
        self.assertGreater(self.store._total_bytes, 0)
        self.now = 900
        self.store.prune()
        self.assertEqual(self.store._entries, {})
        self.assertEqual(self.store._enabled, {})
        self.assertEqual(self.store._total_bytes, 0)

    def test_count_capacity_evicts_oldest(self):
        self.store.enable(PROFILE, REVISION)
        for i in range(70):
            self.record(move=f"move-{i}")
        self.assertEqual(len(self.store.snapshots(PROFILE)), 64)
        self.assertIsNone(self.store.snapshot("move-0"))
        self.assertIsNotNone(self.store.snapshot("move-69"))

    def test_aggregate_capacity_evicts_without_exceeding_byte_limit(self):
        self.store.enable(PROFILE, REVISION)
        for i in range(30):
            self.record(move=f"move-{i}", text="x" * 350_000)
        self.assertLess(self.store.describe(PROFILE, REVISION)["captured_requests"], 30)
        self.assertLessEqual(self.store._total_bytes, capture.MAX_TOTAL_BYTES)
        self.assertTrue(all(type(entry[2]) is bytes for entry in self.store._entries.values()))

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

    def test_close_discards_everything_and_prevents_reenable(self):
        self.store.enable(PROFILE, REVISION)
        self.record()
        self.store.close()
        self.record(move="closed")
        self.assertEqual(self.store.snapshots(PROFILE), [])
        self.assertFalse(self.store.describe(PROFILE, REVISION)["enabled"])
        with self.assertRaises(RuntimeError):
            self.store.enable(PROFILE, REVISION)

    def test_optional_attribution_failure_cannot_break_callback_composition(self):
        for candidate in (None, "malformed", {}):
            with self.subTest(candidate=candidate):
                prepared = SimpleNamespace(
                    semantic_input=SimpleNamespace(
                        request={
                            "metadata": {
                                "branespace.conversation_turn.v1": candidate,
                            }
                        }
                    ),
                    session=SimpleNamespace(
                        job=None,
                        run=SimpleNamespace(id="run"),
                        authority_scope=None,
                        delegation=SimpleNamespace(
                            scope=SimpleNamespace(payload={"authority_scope": {}})
                        ),
                        _storage_provider=object(),
                        binding=SimpleNamespace(payload={}),
                    ),
                    model=None,
                    currentness=None,
                )
                with (
                    patch.object(
                        composition, "capture_profile_coordinates", side_effect=RuntimeError
                    ),
                    patch.object(composition, "_model_identity"),
                    patch.object(composition, "replace", return_value=None),
                    patch(
                        "branespace.app.services.models.context.sources.source_from_turn_metadata",
                        return_value=None,
                    ),
                    patch.object(composition, "SequentialAgentModelCallback") as callback,
                ):
                    composition._compose_sequential_model_callback(
                        prepared=prepared,
                        metadata={},
                        lifecycle=None,
                        model_input_capture=self.store,
                        storage=SimpleNamespace(
                            history=object(),
                            read=lambda operation: nullcontext(SimpleNamespace(session=object())),
                        ),
                    )
                self.assertIsNone(callback.call_args.kwargs["capture_profile"])
