"""Typed caller dispatch performs one fresh outer read, including on later calls."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.mounted.observations import (
    RuntimePublicationObservation,
)
from branespace.app.services.memory.operation_authority import (
    caller_evidence,
    caller_runtime_bridge,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.memory.profile_coordination import (
    test_sequential_seal_validation as sequential_fixture,
)
from tests.support.memory.profiles.profile_scoped_callers import (
    _begin_recall,
    _build_fixture,
    _total_memory_provider_calls,
)


@contextmanager
def _runtime_reads(outer):
    captured = getattr(outer, type(outer).__name__ + "__evidence")
    source = getattr(captured, "source_preparation", None)
    target = (
        discover_source_plugins.__code__
        if source is None
        else source.publication._state.reader.read.__func__.__code__
    )
    previous = sys.getprofile()
    calls = []

    def observe(frame, event, value):
        if event == "call" and frame.f_code is target:
            calls.append(True)
        if previous is not None:
            previous(frame, event, value)

    sys.setprofile(observe)
    try:
        yield calls
    finally:
        sys.setprofile(previous)


class CallerBridgeCurrentnessTests(unittest.TestCase):
    arranged = sequential_fixture.SequentialMemorySealValidationTests.arranged

    def check_bridges(self, evidence, *, stored_reads):
        outer = evidence.outer_prebinding
        captured = getattr(outer, type(outer).__name__ + "__evidence")
        values = dict(
            evidence=evidence,
            mounted_runtime=captured.mounted_runtime,
            app_home=captured.app_home,
            source_roots=captured.source_roots,
        )

        def activation():
            actual = caller_runtime_bridge._caller_activation_for_exact_mounted_runtime(**values)
            self.assertIs(actual, captured.agent.activation)

        bridges = (
            ("host activation", activation, 1),
            (
                "plan activation",
                lambda: caller_evidence._revalidate_plan_caller_activation(
                    evidence=evidence, caller_activation=captured.agent.activation
                ),
                1,
            ),
            (
                "stored caller",
                lambda: caller_evidence._revalidate_caller_evidence(
                    evidence=evidence,
                    outer_prebinding=outer,
                    selections=evidence.selections,
                ),
                stored_reads,
            ),
        )
        for name, read, expected in bridges:
            with self.subTest(bridge=name), _runtime_reads(outer) as calls:
                read()
                self.assertEqual(len(calls), expected)
                read()
                self.assertEqual(len(calls), expected * 2)

        owner_module = sys.modules[type(outer).__module__]
        resolver_name = (
            "_resolve_sequential_outer_evidence"
            if evidence.profile == "sequential"
            else "_resolve_outer_evidence"
        )
        resolver = getattr(owner_module, resolver_name)
        resolver_modules = {owner_module, sys.modules[resolver.__module__]}
        for name, read, _ in bridges:
            mutations = (
                ("profile", "unknown"),
                ("outer_prebinding", object.__new__(type(outer))),
            )
            if name == "stored caller":
                copied_selections = tuple(list(evidence.selections))
                self.assertIsNot(copied_selections, evidence.selections)
                mutations += (("selections", copied_selections),)
            for field, replacement in mutations:
                original = getattr(evidence, field)

                def substitute_after_refresh(_field=field, _replacement=replacement, **arguments):
                    current = resolver(**arguments)
                    setattr(evidence, _field, _replacement)
                    return current

                try:
                    with self.subTest(during_refresh=(name, field)), ExitStack() as stack:
                        for module in resolver_modules:
                            stack.enter_context(
                                patch.object(
                                    module, resolver_name, side_effect=substitute_after_refresh
                                )
                            )
                        with self.assertRaises(RuntimeError):
                            read()
                finally:
                    setattr(evidence, field, original)
                read()

        for field, replacement in (("profile", "unknown"), ("outer_prebinding", object())):
            with (
                self.subTest(field=field),
                patch.object(evidence, field, replacement),
                _runtime_reads(outer) as calls,
            ):
                with self.assertRaises(RuntimeError):
                    activation()
                self.assertEqual(calls, [])
            activation()

        with self.assertRaises(RuntimeError):
            caller_runtime_bridge._caller_activation_for_exact_mounted_runtime(
                **(values | {"app_home": captured.app_home / "wrong-home"})
            )
        if getattr(captured, "source_preparation", None) is not None:
            # Loaded publications are pinned; a normal lifecycle change must
            # invalidate the next observation, without rescanning source files.
            disable_plugin(
                home=captured.app_home,
                plugin_source_roots=captured.source_roots,
                plugin_id=captured.agent.activation.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            for name, read, _ in bridges:
                with self.subTest(changed_runtime=name), self.assertRaises(RuntimeError):
                    read()
        else:
            manifest = next(
                path
                for root in captured.source_roots
                for path in root.glob("*/plugin.json")
                if json.loads(path.read_text())["id"] == captured.agent.activation.plugin_id
            )
            before = manifest.read_bytes()
            try:
                changed = json.loads(before)
                changed["name"] += " changed after inspection"
                manifest.write_text(json.dumps(changed))
                for name, read, _ in bridges:
                    with self.subTest(changed_source=name), self.assertRaises(RuntimeError):
                        read()
            finally:
                manifest.write_bytes(before)
            activation()
        outer._revoke()
        for name, read, _ in bridges:
            with self.subTest(revoked=name), self.assertRaises(RuntimeError):
                read()

    def test_sequential_bridges_preserve_separate_construction_custody(self):
        with self.arranged() as (_, lanes):
            evidence = lanes[0]["seal"]._FinalizedProfileCallerSeal__evidence
            self.check_bridges(evidence, stored_reads=1)

    def test_stored_observation_failure_closes_custody_and_withholds_return(self):
        with self.arranged() as (_, lanes):
            evidence = lanes[0]["seal"]._FinalizedProfileCallerSeal__evidence
            observations = []
            finish = RuntimePublicationObservation.finish

            def unavailable(observed, *, publish=True):
                observations.append(observed)
                finish(observed, publish=publish)
                raise RuntimeError("fixture observation failure")

            with (
                patch.object(RuntimePublicationObservation, "finish", unavailable),
                self.assertRaises(RuntimeError),
            ):
                caller_evidence._revalidate_stored_caller_evidence(evidence)
            self.assertEqual(len(observations), 1)
            with self.assertRaises(ValueError):
                observations[0]._require_open()
            with _runtime_reads(evidence.outer_prebinding) as reads:
                caller_evidence._revalidate_stored_caller_evidence(evidence)
            self.assertEqual(len(reads), 1)

    def test_memory_aware_bridges_keep_fresh_owner_validation(self):
        with tempfile.TemporaryDirectory(prefix="branespace-caller-bridge-") as temporary:
            fixture = _build_fixture(Path(temporary))
            try:
                claim = _begin_recall(fixture)
                evidence = claim._ProfileCallerConstructionClaim__evidence
                self.check_bridges(evidence, stored_reads=1)
                self.assertEqual(_total_memory_provider_calls(fixture), 0)
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


class MemoryProfileCallerClaimAliasingTests(unittest.TestCase):
    def test_claimed_copy_cannot_retarget_the_private_selection_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            try:
                selections = tuple(replace(selection) for selection in fixture.recall_prebinding)
                claim = _begin_recall(fixture, selections=selections)
                lease = claim._begin_plan_admission(selections=selections)
                lease._bind_caller_activation(caller_activation=fixture.agent_activation)

                claimed = lease._claim_selection_once(selection=selections[0])
                retargeted_provider_id = "ai.branespace.fixture.retargeted_memory_recall"
                object.__setattr__(selections[0], "provider_id", retargeted_provider_id)
                object.__setattr__(claimed, "provider_id", retargeted_provider_id)

                with self.assertRaises(caller_evidence._MemoryProfileScopedCallerUnavailable):
                    lease._claim_selection_once(selection=selections[1])
            finally:
                asyncio.run(fixture.mounted_runtime.stop())
