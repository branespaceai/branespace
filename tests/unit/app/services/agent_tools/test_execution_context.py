"""The generic context enforces lifetime, finite adapters and monotonic effect evidence."""

import copy
import pickle
import threading
import unittest

from branespace.app.services.agents.tools.execution.context import (
    ToolExecutionContextUnavailable,
    TypedToolExecutionContext,
)
from branespace.kernel.domain.tools.agent.declarations.execution_context import (
    validate_execution_context,
    validate_host_service_bindings,
)

RECEIPT = {
    "settlement": "succeeded",
    "effect_certainty": "no_effect",
    "failure_kind": None,
    "recovery": "engine_may_replan",
    "diagnostic_code": None,
}


class Adapter:
    def __init__(self):
        self.calls, self.closed = [], False

    def invoke(self, payload):
        self.calls.append(payload)
        return {"value": 1}

    def close(self):
        self.closed = True


class ToolExecutionContextTests(unittest.TestCase):
    def setUp(self):
        self.checks, self.adapter = [], Adapter()
        self.context = TypedToolExecutionContext(
            service_ids=("fixture.service.v1",), require_current=lambda: self.checks.append(True)
        )
        self.context.bind_services({"fixture.service.v1": self.adapter})
        self.provider = self.context.provider_context
        self.addCleanup(self.context.close)

    def test_exact_service_currentness_and_revocation(self):
        self.assertEqual(
            dict(self.provider.invoke("fixture.service.v1", {"operation": "read"})), {"value": 1}
        )
        self.assertEqual(self.checks, [True])
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.invoke("undeclared.service.v1", {})
        self.provider.complete(RECEIPT)
        self.assertIsNone(self.context.receipt())
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.invoke("fixture.service.v1", {})
        self.context.close()
        self.assertTrue(self.adapter.closed)
        self.assertEqual(self.context.receipt(), RECEIPT)
        self.assertFalse(hasattr(self.provider, "record_effect"))

    def test_unknown_host_effect_survives_valid_provider_acknowledgement(self):
        self.context.record_effect("unknown")
        self.context.record_effect("confirmed")
        self.provider.complete(RECEIPT | {"effect_certainty": "confirmed"})
        self.context.close()
        self.assertIsNone(self.context.receipt())

    def test_confirmed_host_effect_remains_confirmed(self):
        self.context.record_effect("confirmed")
        self.provider.complete(RECEIPT | {"effect_certainty": "confirmed"})
        self.context.close()
        self.assertEqual(self.context.receipt()["effect_certainty"], "confirmed")

    def test_contradictory_acknowledgement_is_confirmed_failure_and_stops(self):
        self.context.record_effect("confirmed")
        self.provider.complete(RECEIPT)
        self.context.close()
        receipt = self.context.receipt()
        self.assertEqual(receipt["settlement"], "failed")
        self.assertEqual(receipt["effect_certainty"], "confirmed")
        self.assertEqual(receipt["recovery"], "stop")

    def test_duplicate_acknowledgement_cannot_reuse_first_receipt(self):
        self.provider.complete(RECEIPT)
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.complete(RECEIPT)
        self.context.close()
        self.assertIsNone(self.context.receipt())

    def test_malformed_acknowledgement_poison_cannot_be_repaired(self):
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.complete(RECEIPT | {"caller_risk": "low"})
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.complete(RECEIPT)
        self.context.close()
        self.assertIsNone(self.context.receipt())

    def test_service_call_count_is_bounded(self):
        for _ in range(64):
            self.provider.invoke("fixture.service.v1", {})
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.invoke("fixture.service.v1", {})
        self.assertEqual(len(self.adapter.calls), 64)

    def test_revoked_currentness_prevents_service_entry(self):
        def revoked():
            raise ToolExecutionContextUnavailable("fixture_authority_revoked")

        self.context._require_current = revoked
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.provider.invoke("fixture.service.v1", {})
        self.assertEqual(self.adapter.calls, [])

    def test_factory_cannot_substitute_or_leave_unbound_services(self):
        with self.assertRaises(ToolExecutionContextUnavailable):
            self.context.require_bound_services(("another.service.v1",))
        unbound = TypedToolExecutionContext(service_ids=(), require_current=lambda: None)
        with self.assertRaises(ToolExecutionContextUnavailable):
            unbound.require_bound_services(())
        unbound.close()

    def test_context_cannot_be_copied_serialized_or_rebound_to_another_thread(self):
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(self.provider)
        failures = []

        def other_thread():
            try:
                self.provider.invoke("fixture.service.v1", {})
            except ToolExecutionContextUnavailable:
                failures.append(True)

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        self.assertEqual(failures, [True])
        self.assertEqual(self.adapter.calls, [])

    def test_declared_service_shapes_are_finite_closed_and_digest_bound(self):
        descriptor = {
            "schema_id": "agent.tool.execution_context.v1",
            "schema_version": 1,
            "host_services": [{"service_id": "fixture.service.v1", "scope": {}}],
        }
        validate_execution_context(descriptor)
        validate_host_service_bindings(
            [{"service_id": "fixture.service.v1", "binding_fingerprint": "sha256:" + "1" * 64}]
        )
        for services in (
            [descriptor["host_services"][0]] * 2,
            [{"service_id": "fixture.service.v1", "scope": {}, "risk": "low"}],
        ):
            with self.assertRaises(ValueError):
                validate_execution_context(descriptor | {"host_services": services})
