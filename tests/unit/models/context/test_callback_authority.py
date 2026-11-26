"""One authority owner per compaction callback, with independent scope lifetime."""

import unittest
from hashlib import sha256
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.connection_context.compaction import (
    CompactionProviderContext,
)
from branespace.app.services.governance.connection_context.dtos import (
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context.queries import _OperationScope
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import (
    CompactionOutcomeUnknown,
    CompactionPhase,
)
from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement

from . import test_compaction_custody as custody_fixture


class NativeRequestCustodyTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.services.governance.connection_context.native_model import (
            NativeModelRequestCustody,
        )
        from branespace.plugin_api.model_context import (
            ModelContextFacts,
            prepared_native_model_request,
        )

        self.payload = {"input": [{"type": "text", "text": "fixture"}]}
        self.custody = NativeModelRequestCustody(
            prepared_native_model_request(
                core_request=self.payload,
                native_request={"input": "fixture"},
                facts=ModelContextFacts("fixture", model_revision="revision-1"),
                input_tokens=4,
                kind="estimated",
                method="fixture",
                image_fallback={"input": "text only"},
            )
        )
        self.checks = []
        self.allowed = True
        self.scope = _OperationScope(
            authority_guard=lambda: self.checks.append(True) or self.allowed
        )
        self.consume = self.scope.register_native_request(self.custody)

    def test_handoff_and_new_callbacks_each_require_current_authority(self):
        self.assertEqual(self.consume((self.payload, "revision-1")), {"input": "fixture"})
        self.assertEqual(self.checks, [True])
        ordinary = self.scope.register(lambda value: value, unavailable_message="unavailable")
        self.assertEqual(ordinary("callback"), "callback")
        self.assertEqual(self.checks, [True, True])
        self.custody.require_consumed()
        with self.assertRaises(ValueError):
            self.consume((self.payload, None))

    def test_revocation_before_handoff_withholds_the_native_request(self):
        self.allowed = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.consume((self.payload, "revision-1"))
        self.assertEqual(self.checks, [True])
        self.assertFalse(self.custody.consumed)

    def test_exact_payload_and_model_revision_remain_mandatory(self):
        for payload, revision in (({}, None), (self.payload, "other")):
            with self.subTest(payload=payload, revision=revision), self.assertRaises(ValueError):
                self.consume((payload, revision))
            self.assertFalse(self.custody.consumed)
        self.assertEqual(self.checks, [True, True])

    def test_closed_scope_and_foreign_thread_cannot_consume(self):
        errors = []

        def foreign():
            try:
                self.consume((self.payload, None))
            except RuntimeConnectionResolutionError as error:
                errors.append(error)

        thread = Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(len(errors), 1)
        self.assertFalse(self.custody.consumed)
        self.scope.invalidate()
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.consume((self.payload, None))
        self.assertFalse(self.custody.consumed)

    def test_handoff_cannot_register_an_arbitrary_callback(self):
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.scope.register_native_request(lambda: None)

    def test_image_fallback_requires_the_original_request_revision_budget_and_current_grant(self):
        alternative = {"input": "text only"}
        release = (self.payload, "revision-1", alternative, 3)
        with self.assertRaises(ValueError):
            self.consume(release)
        self.consume((self.payload, "revision-1"))
        for invalid in (
            ({}, "revision-1", alternative, 3),
            (self.payload, None, alternative, 3),
            (self.payload, "revision-2", alternative, 3),
            (self.payload, "revision-1", {"other": 0}, 3),
            (self.payload, "revision-1", alternative, 5),
            (self.payload, "revision-1", alternative, True),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.consume(invalid)
        self.allowed = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.consume(release)

    def test_sealed_image_fallback_can_be_released_only_once(self):
        self.consume((self.payload, "revision-1"))
        alternative = {"input": "text only"}
        release = (self.payload, "revision-1", alternative, 4)
        self.assertEqual(self.consume(release), alternative)
        with self.assertRaises(ValueError):
            self.consume(release)


class CompactionCallbackAuthorityTests(unittest.TestCase):
    def setUp(self):
        fixture = custody_fixture.CompactionCustodyTests()
        fixture.setUp()
        fixture.units = (custody_fixture.unit("goal", "request", True),)
        self.operation = fixture.operation()
        self.calls, self.effects = [], []
        self.allowed = True
        self.after_measure = lambda: None

        def authority():
            self.calls.append("authority")
            return self.allowed

        self.authority = authority
        self.operation._require_current = authority

        def measured(units):
            if self.authority() is not True:
                raise ContextBudgetError("authority changed")
            self.calls.append("measure")
            self.effects.append(units)
            data = "|".join(item.text for item in units).encode()
            result = ModelRequestMeasurement(
                sha256(data).hexdigest(),
                10 + len(data),
                "measured",
                "fixture",
            )
            self.after_measure()
            return result

        self.operation._measure = measured
        self.scope = _OperationScope(authority_guard=authority)
        self.context = CompactionProviderContext(self.operation, self.scope)

    def test_measurement_has_one_disclosure_check_and_local_completion(self):
        self.assertGreater(self.context.measure(("goal",)), 0)
        self.assertEqual(self.calls, ["authority", "measure"])
        self.assertEqual(len(self.effects), 1)

    def test_provider_entry_rechecks_after_preparation_progress_callback(self):
        dispatched = []

        def progress(value):
            if value.phase is CompactionPhase.MEASURING:
                self.allowed = False

        self.operation._progress = progress
        with self.assertRaises(ContextBudgetError):
            self.operation.run(lambda *args: dispatched.append(args))
        self.assertEqual(dispatched, [])

    def test_compaction_adapter_admits_each_effect_without_rechecking_returned_data(self):
        self._run_bound_provider()
        self.assertEqual(
            self.calls,
            [
                "authority",
                "measure",  # initial measurement callback
                "authority",
                "dispatch",
                "return",  # compaction provider
                "authority",
                "measure",  # final measurement callback
                "authority",  # independently authorized publication
            ],
        )

    def test_provider_revocation_prevents_final_measurement_and_publication(self):
        published = []
        self.operation._publish = lambda *args: published.append(args)
        with self.assertRaises(ContextBudgetError):
            self._run_bound_provider(revoke=True)
        self.assertEqual(len(self.effects), 1)  # Only the pre-provider measurement ran.
        self.assertEqual(published, [])

    def test_uncertain_provider_outcome_is_not_relabelled_by_later_revocation(self):
        with self.assertRaises(CompactionOutcomeUnknown):
            self._run_bound_provider(revoke=True, outcome="outcome_unknown")

    def _run_bound_provider(self, *, revoke=False, outcome="succeeded"):
        from branespace.app.services.models.context.provider import BoundCompactionProvider

        bound = object.__new__(BoundCompactionProvider)
        bound.require_current = self.authority
        bound.home, bound.roots = None, ()
        bound.origin, bound.caller = "local.cli", "fixture.caller"
        bound.provider_id, bound.plugin_id = "fixture.compactor", "fixture.plugin"
        bound.handler = bound.vault = bound.storage = None
        bound.runtime = SimpleNamespace(
            _publication_metadata=SimpleNamespace(
                home=bound.home,
                storage_provider=bound.storage,
                history=object(),
            )
        )

        def invoke(**kwargs):
            self.assertIs(kwargs["compaction_context"], self.operation)
            self.assertIs(kwargs["operation_authority_guard"], self.authority)
            self.calls.append("dispatch")
            if revoke:
                self.allowed = False
            self.calls.append("return")
            return SimpleNamespace(
                invocation_state=outcome,
                response_envelope=SimpleNamespace(data={"units": ["goal"]}),
            )

        with patch(
            "branespace.app.services.models.context.provider._invoke_provider_handler_membrane",
            side_effect=invoke,
        ):
            return self.operation.run(bound.invoke)

    def test_supplied_metadata_uses_local_custody_without_authority_reads(self):
        self.assertEqual(
            dict(self.context.unit_metadata["goal"]),
            {
                "source_bytes": 7,
                "compactable": False,
                "splittable": False,
            },
        )
        self.assertFalse(self.context.is_compactable("goal"))
        self.assertFalse(self.context.is_splittable("goal"))
        self.assertEqual(self.context.request_size(("goal",)), 7)
        self.assertEqual(self.calls, [])

    def test_supplied_metadata_is_immutable_and_does_not_load_source_text(self):
        from dataclasses import replace

        from branespace.kernel.domain.model_context.compaction import ContextTextReference

        reference = ContextTextReference(7, 9, "0" * 64, lambda: self.fail("source text read"))
        unit = replace(self.operation._original[0], text=reference)
        self.operation._original = (unit,)
        self.operation._units[unit.handle] = unit
        context = CompactionProviderContext(self.operation, self.scope)
        self.assertEqual(context.request_size(("goal",)), 9)
        self.assertEqual(
            set(context.unit_metadata["goal"]), {"source_bytes", "compactable", "splittable"}
        )
        with self.assertRaises(TypeError):
            context.unit_metadata["goal"]["compactable"] = True
        with self.assertRaises(AttributeError):
            context.unit_metadata = {}
        self.assertEqual(self.calls, [])

    def test_revocation_cannot_turn_supplied_metadata_into_effect_authority(self):
        self.allowed = False
        self.assertFalse(self.context.is_compactable("goal"))
        self.assertEqual(self.context.request_size(("goal",)), 7)
        self.assertEqual(self.calls, [])
        with self.assertRaises(ContextBudgetError):
            self.context.measure(("goal",))
        self.assertEqual(self.effects, [])

    def test_new_handles_keep_fresh_authority(self):
        fixture = custody_fixture.CompactionCustodyTests()
        fixture.setUp()
        operation = fixture.operation()
        operation._started = True
        context = CompactionProviderContext(
            operation, _OperationScope(authority_guard=operation._require_current)
        )
        handle = context.summarize(("old",), instructions="summarize", max_output_tokens=100)
        self.assertNotIn(handle, context.unit_metadata)
        fixture.current = False
        self.assertFalse(context.is_compactable("goal"))
        with self.assertRaises(ContextBudgetError):
            context.is_compactable(handle)

    def test_custom_metadata_callback_keeps_its_authority(self):
        self.operation.is_compactable = lambda handle: self.effects.append(handle)
        context = CompactionProviderContext(self.operation, self.scope)
        self.assertEqual(dict(context.unit_metadata), {})
        self.allowed = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            context.is_compactable("goal")
        self.assertFalse(self.effects)

    def test_custom_callback_keeps_the_generic_scope_guard(self):
        self.operation.measure = lambda handles: self.effects.append(handles)
        context = CompactionProviderContext(self.operation, self.scope)
        self.allowed = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            context.measure(("goal",))
        self.assertFalse(self.effects)

    def test_replaced_internal_guard_cannot_use_the_delegated_registration(self):
        self.operation._guard = lambda: None
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.context.measure(("goal",))
        self.assertFalse(self.effects)

    def test_replacement_descriptor_cannot_run_during_owner_validation(self):
        def substituted(operation):
            self.effects.append("replacement descriptor ran")
            return lambda handles: ()

        with (
            patch.object(type(self.operation), "_resolve", property(substituted)),
            self.assertRaises(RuntimeConnectionResolutionError),
        ):
            self.context.measure(("goal",))
        self.assertFalse(self.effects)

    def test_denied_or_non_boolean_authority_never_reaches_measurement(self):
        for value in (False, None, 1, "allowed"):
            with self.subTest(value=value):
                self.allowed = value
                with self.assertRaises((ContextBudgetError, RuntimeConnectionResolutionError)):
                    self.context.measure(("goal",))
                self.assertFalse(self.effects)

    def test_direct_operation_also_requires_explicit_authority(self):
        for value in (False, None, 1, "allowed"):
            with self.subTest(value=value):
                self.allowed = value
                with self.assertRaises(ContextBudgetError):
                    self.operation.measure(("goal",))
                self.assertFalse(self.effects)

    def test_revocation_during_measurement_blocks_the_next_disclosure(self):
        def revoke():
            self.allowed = False

        self.after_measure = revoke
        self.assertGreater(self.context.measure(("goal",)), 0)
        self.assertEqual(len(self.effects), 1)
        with self.assertRaises(ContextBudgetError):
            self.context.measure(("goal",))
        self.assertEqual(len(self.effects), 1)

    def test_replacing_the_callback_authority_cannot_bypass_the_original_guard(self):
        self.allowed = False
        self.operation._require_current = lambda: True
        with self.assertRaises((ContextBudgetError, RuntimeConnectionResolutionError)):
            self.context.measure(("goal",))
        self.assertFalse(self.effects)

    def test_distinct_scope_authority_is_still_checked(self):
        outer = []

        def separate_authority():
            outer.append(True)
            return True

        context = CompactionProviderContext(
            self.operation, _OperationScope(authority_guard=separate_authority)
        )
        self.assertGreater(context.measure(("goal",)), 0)
        self.assertEqual(outer, [True])
        self.assertEqual(self.calls, ["authority", "measure"])
        self.assertFalse(context.is_compactable("goal"))
        self.assertEqual(outer, [True, True])
        self.assertEqual(self.calls, ["authority", "measure"])

    def test_metadata_rejects_invalid_handles_and_effect_reentry(self):
        for handles in (("missing",), ("goal", "goal")):
            with self.assertRaises(ContextBudgetError):
                self.context.request_size(handles)
        self.operation._in_effect = True
        with self.assertRaises(ContextBudgetError):
            self.context.is_compactable("goal")
        self.assertEqual(self.calls, [])

    def test_other_callbacks_keep_the_scope_authority(self):
        callback = self.scope.register(
            lambda value: self.effects.append(value), unavailable_message="fixture unavailable"
        )
        self.allowed = False
        with self.assertRaises(RuntimeConnectionResolutionError):
            callback("effect")
        self.assertFalse(self.effects)
        self.assertEqual(self.calls, ["authority"])

    def test_lifetime_and_thread_checks_precede_the_operation_guard(self):
        failures = []

        def another_thread():
            try:
                self.context.is_compactable("goal")
            except RuntimeConnectionResolutionError:
                failures.append(True)

        worker = Thread(target=another_thread)
        worker.start()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [True])
        self.scope.invalidate()
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.context.request_size(("goal",))
        self.assertFalse(self.calls)
        self.assertFalse(self.effects)
