from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import FrameType
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory_operations import active_generation_pins
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
)
from branespace.app.services.model_embedding.bindings import (
    _revalidate_profile_scoped_model_embedding_operation_binding,
)
from tests import test_memory_active_generation_pin_materialization as pin_fixtures
from tests import test_memory_profile_scoped_plan_admission as plan_fixtures


class MemoryProfileProviderOptionsCallbackCountTests(unittest.TestCase):
    def test_vector_lane_queries_provider_options_once_and_revalidates_without_callbacks(
        self,
    ) -> None:
        lanes = (
            (
                "active_recall",
                "_admit_memory_recall_profile_participant",
                plan_fixtures._admit_pin_recall,
                pin_fixtures.ACTIVE_SCOPE_ID,
                True,
            ),
            (
                "empty_observe",
                "_admit_memory_observe_profile_participant",
                plan_fixtures._admit_pin_observe,
                pin_fixtures.EMPTY_SCOPE_ID,
                False,
            ),
        )
        for label, helper_name, admit, scope_id, needs_active_generation in lanes:
            with self.subTest(lane=label), tempfile.TemporaryDirectory() as tmpdir:
                fixture = plan_fixtures._build_profile_pin_fixture(Path(tmpdir))
                admitted = None
                try:
                    if needs_active_generation:
                        pin_fixtures._insert_active_generation(fixture.pin)
                    resolver_code = _selected_provider_options_resolver_code(fixture)
                    original_helper = getattr(active_generation_pins, helper_name)
                    captured_admissions: list[Any] = []

                    def capture_admission(
                        _original_helper: Callable[..., Any] = original_helper,
                        _captured_admissions: list[Any] = captured_admissions,
                        **kwargs: object,
                    ) -> Any:
                        admission = _original_helper(**kwargs)
                        _captured_admissions.append(admission)
                        return admission

                    with patch.object(
                        active_generation_pins,
                        helper_name,
                        side_effect=capture_admission,
                    ):
                        admitted, admission_calls = _run_counting_calls(
                            resolver_code,
                            lambda _admit=admit, _fixture=fixture, _scope_id=scope_id: _admit(
                                _fixture,
                                _scope_id,
                            ),
                        )
                    self.assertEqual(len(captured_admissions), 1)
                    embedding_seals = captured_admissions[0].embedding_currentness
                    self.assertEqual(len(embedding_seals), 1)

                    _, revalidation_calls = _run_counting_calls(
                        resolver_code,
                        lambda _fixture=fixture, _seal=embedding_seals[0]: (
                            _revalidate_profile_scoped_model_embedding_operation_binding(
                                plugin_source_roots=(_fixture.pin.source_root,),
                                runtime_snapshot=_fixture.runtime,
                                seal=_seal,
                            )
                        ),
                    )
                    self.assertEqual(
                        (admission_calls, revalidation_calls),
                        (1, 0),
                    )
                finally:
                    if admitted is not None:
                        admitted._revoke()
                    asyncio.run(fixture.mounted_runtime.stop())

    def test_query_and_document_children_keep_the_exact_sealed_binding(self) -> None:
        lanes = (
            (
                "active_recall",
                "_admit_memory_recall_profile_participant",
                plan_fixtures._admit_pin_recall,
                pin_fixtures.ACTIVE_SCOPE_ID,
                "query_embedding",
                True,
            ),
            (
                "empty_observe",
                "_admit_memory_observe_profile_participant",
                plan_fixtures._admit_pin_observe,
                pin_fixtures.EMPTY_SCOPE_ID,
                "document_embedding",
                False,
            ),
        )
        for (
            label,
            helper_name,
            admit,
            scope_id,
            child_name,
            needs_active_generation,
        ) in lanes:
            with self.subTest(lane=label), tempfile.TemporaryDirectory() as tmpdir:
                fixture = plan_fixtures._build_profile_pin_fixture(Path(tmpdir))
                admitted = None
                try:
                    if needs_active_generation:
                        pin_fixtures._insert_active_generation(fixture.pin)
                    original_helper = getattr(active_generation_pins, helper_name)
                    captured_admissions: list[Any] = []

                    def capture_admission(
                        _original_helper: Callable[..., Any] = original_helper,
                        _captured_admissions: list[Any] = captured_admissions,
                        **kwargs: object,
                    ) -> Any:
                        admission = _original_helper(**kwargs)
                        _captured_admissions.append(admission)
                        return admission

                    with patch.object(
                        active_generation_pins,
                        helper_name,
                        side_effect=capture_admission,
                    ):
                        admitted = admit(fixture, scope_id)

                    self.assertEqual(len(captured_admissions), 1)
                    admission = captured_admissions[0]
                    self.assertEqual(len(admission.embedding_currentness), 1)
                    child = getattr(admission.lane.participant.selection.dependency, child_name)
                    self.assertIsNotNone(child)
                    self.assertIs(
                        child.binding,
                        admission.embedding_currentness[0].binding,
                    )

                    object.__setattr__(child, "binding", replace(child.binding))
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        admission.__post_init__()
                finally:
                    if admitted is not None:
                        admitted._revoke()
                    asyncio.run(fixture.mounted_runtime.stop())

    def test_final_all_lane_sweep_invokes_no_provider_options_callback(self) -> None:
        lanes = (
            (
                "active_recall",
                plan_fixtures._admit_pin_recall,
                pin_fixtures.ACTIVE_SCOPE_ID,
                True,
            ),
            (
                "empty_observe",
                plan_fixtures._admit_pin_observe,
                pin_fixtures.EMPTY_SCOPE_ID,
                False,
            ),
        )
        for label, admit, scope_id, needs_active_generation in lanes:
            with self.subTest(lane=label), tempfile.TemporaryDirectory() as tmpdir:
                fixture = plan_fixtures._build_profile_pin_fixture(Path(tmpdir))
                admitted = None
                try:
                    if needs_active_generation:
                        pin_fixtures._insert_active_generation(fixture.pin)
                    resolver_code = _selected_provider_options_resolver_code(fixture)
                    original_sweep = (
                        active_generation_pins._seal_memory_profile_admitted_lanes_without_callbacks
                    )
                    sweep_calls: list[int] = []

                    def count_sweep_callbacks(
                        _original_sweep: Callable[..., Any] = original_sweep,
                        _resolver_code: Any = resolver_code,
                        _sweep_calls: list[int] = sweep_calls,
                        **kwargs: object,
                    ) -> Any:
                        result, calls = _run_counting_calls(
                            _resolver_code,
                            lambda: _original_sweep(**kwargs),
                        )
                        _sweep_calls.append(calls)
                        return result

                    with patch.object(
                        active_generation_pins,
                        "_seal_memory_profile_admitted_lanes_without_callbacks",
                        side_effect=count_sweep_callbacks,
                    ):
                        admitted = admit(fixture, scope_id)

                    self.assertEqual(sweep_calls, [0])
                finally:
                    if admitted is not None:
                        admitted._revoke()
                    asyncio.run(fixture.mounted_runtime.stop())


def _selected_provider_options_resolver_code(fixture: Any) -> Any:
    reference = next(
        item
        for item in fixture.runtime.model_provider_option_resolvers
        if item.provider_id == pin_fixtures.EMBEDDING_PROVIDER_ID
    )
    resolver = object.__getattribute__(reference, "resolver")
    while hasattr(resolver, "__wrapped__"):
        resolver = object.__getattribute__(resolver, "__wrapped__")
    return object.__getattribute__(resolver, "__code__")


def _run_counting_calls(code: Any, work: Callable[[], Any]) -> tuple[Any, int]:
    calls = 0

    def profiler(frame: FrameType, event: str, _arg: object) -> None:
        nonlocal calls
        if event == "call" and frame.f_code is code:
            calls += 1

    previous_profiler = sys.getprofile()
    sys.setprofile(profiler)
    try:
        result = work()
    finally:
        sys.setprofile(previous_profiler)
    return result, calls


if __name__ == "__main__":
    unittest.main()
