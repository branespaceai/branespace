import unittest
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.extensions.runtime.loading.provider_registration_views import (
    rematerialize_provider_handler_reference,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.app.services.models.context.measurement import (
    ModelFactDiscovery,
    ModelMeasurementSession,
)
from branespace.app.services.models.context.preparation import NativeRequestBudget
from branespace.app.services.models.context.provider import BoundCompactionProvider
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.plugin_api.model_context import (
    ContextBudgetError,
    ModelContextFacts,
    native_request_bytes,
    prepared_native_model_request,
)


def handler(request, context):
    return {}


def prepare(request, context):
    return {}


class ProviderPreparationTests(unittest.TestCase):
    def test_static_discovery_counts_only_the_real_request_and_keeps_disclosure_guard(self):
        facts = ModelContextFacts("capacity-unreported")
        current, calls = Mock(), []

        def measure(request, context):
            calls.append(request.payload)
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts,
                input_tokens=42,
                kind="measured",
                method="fixture",
            )

        session, payload = self.measurement_session(measure, current, static=(facts, "fixture"))
        with self.assertRaisesRegex(ContextBudgetError, "model changed"):
            session.discover_facts({**payload, "model": {"requested_model_id": "other"}})
        self.assertEqual(session.discover_facts(payload), facts)
        current.assert_not_called()
        self.assertEqual(calls, [])
        with self.assertRaises(ContextBudgetError):
            session.require_prepared_identity(None)
        target = session.target
        actual = {**payload, "generation": {"max_output_tokens": 100}}
        plan = session.prepare(actual)
        plan.require_core_request(actual)
        self.assertEqual((plan.measurement.input_tokens, session.target), (42, target))
        current.assert_called_once()
        current.side_effect = ContextBudgetError("revoked")
        with self.assertRaisesRegex(ContextBudgetError, "revoked"):
            session.require_dispatch(plan)
        with self.assertRaisesRegex(ContextBudgetError, "revoked"):
            session.prepare(payload)
        self.assertEqual(calls, [actual])

    def test_static_accounting_mismatch_invalidates_the_build(self):
        declared = ModelContextFacts("capacity-unreported")

        def native(request, context):
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts,
                input_tokens=1,
                kind="measured",
                method=method,
            )

        for facts, method in (
            (ModelContextFacts("changed"), "fixture"),
            (ModelContextFacts("capacity-unreported", 500), "fixture"),
            (declared, "different-counter"),
        ):
            with self.subTest(facts=facts, method=method):
                session, payload = self.measurement_session(native, static=(declared, "fixture"))
                session.discover_facts(payload)
                with self.assertRaises(ContextBudgetError):
                    session.prepare(payload)
                with self.assertRaisesRegex(ContextBudgetError, "invalidated"):
                    session.discover_facts(payload)

    def test_logical_default_cannot_stand_in_for_a_connection_bound_by_the_preparer(self):
        from dataclasses import replace

        from branespace.app.services.governance.connection_context import queries
        from branespace.kernel.domain.substrate.connections import ConnectionRecord

        connection_type = "ai.example.provider.connection.account"
        default = ConnectionRecord(
            "conn_" + "1" * 32,
            "First",
            connection_type,
            "ai.example.provider",
            "sha256:" + "0" * 64,
            "active",
            {},
            {},
            "now",
            "now",
        )
        facts = ModelContextFacts("fixed")
        resolve_in_preparer = False

        def resolve(*, connection_record_validator, **kwargs):
            connection_record_validator(default)
            return default

        def native(request, context):
            if resolve_in_preparer:
                context.require_default_connection(connection_type)
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts,
                input_tokens=5,
                kind="measured",
                method="fixture",
            )

        with patch.object(queries, "_resolve_default_connection", side_effect=resolve):
            session, payload = self.measurement_session(
                native, static=(facts, "fixture"), connection=connection_type
            )
            session.discover_facts(payload)
            self.assertEqual(session.target.connection_id, default.connection_id)
            with self.assertRaisesRegex(ContextBudgetError, "did not bind its connection"):
                session.prepare(payload)
            resolve_in_preparer = True
            session.require_prepared_identity(session.prepare(payload))
            default = replace(default, connection_id="conn_" + "2" * 32)
            with self.assertRaisesRegex(ContextBudgetError, "connection changed"):
                session.prepare(payload)

    def test_static_declaration_rejects_runtime_allocation_and_missing_or_duplicate_preparer(self):
        from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError

        registration = RuntimeRegistrationContext("ai.example.provider")
        provider = "ai.example.provider.infer"
        facts = ModelContextFacts("fixed")
        with self.assertRaises(CapabilityRegistrationError):
            registration.declare_static_model_context(
                provider_id=provider, facts=facts, accounting_method="test"
            )
        registration.provide_capability(
            provider_id=provider,
            capability_name="model.infer",
            risk_class="high",
            handler=handler,
            model_request_preparer=prepare,
        )
        for dynamic in (
            ModelContextFacts("live", runtime_context_tokens=500),
            ModelContextFacts("unloaded", requires_runtime_allocation=True),
        ):
            with self.subTest(dynamic=dynamic), self.assertRaises(ValueError):
                registration.declare_static_model_context(
                    provider_id=provider, facts=dynamic, accounting_method="test"
                )
        registration.declare_static_model_context(
            provider_id=provider, facts=facts, accounting_method="test"
        )
        with self.assertRaises(CapabilityRegistrationError):
            registration.declare_static_model_context(
                provider_id=provider, facts=facts, accounting_method="other"
            )

    def test_fact_discovery_is_reused_but_every_new_payload_is_measured(self):
        from branespace.kernel.domain.model_context.budgets import (
            ContextBudgetPolicy,
            resolve_context_budget,
        )

        calls, current, discovery = [], Mock(), ModelFactDiscovery()
        facts = [ModelContextFacts("revision-one", context_window_tokens=1000)]

        def native(request, context):
            calls.append(request.payload)
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts[0],
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )

        def build():
            session, payload = self.measurement_session(native, current)
            session._discovery = discovery
            budget = NativeRequestBudget(session, payload)
            policy = ContextBudgetPolicy(
                "p", 1000, 100, 20, 70, preparation_source_bytes=1048576, output_reserve_percent=50
            )
            budget.configure(policy, resolve_context_budget(budget.target, budget.facts, policy))
            return session, payload, budget

        first, payload, budget = build()
        budget.prepare(payload)
        self.assertEqual(len(calls), 2)
        second, payload, budget = build()
        self.assertEqual(len(calls), 2, "Discovery must retain no discarded measurement call")
        self.assertEqual(first.target, second.target)
        budget.prepare(payload)
        self.assertEqual(len(calls), 3)
        budget.prepare(payload)
        self.assertEqual(len(calls), 3, "Existing exact-plan reuse remains")
        # The current build fails without retry; the next build can rediscover.
        third, payload, budget = build()
        facts[0] = ModelContextFacts("revision-two", context_window_tokens=900)
        with self.assertRaises(ContextBudgetError):
            budget.prepare(payload)
        self.assertEqual(len(calls), 4)
        _, payload, budget = build()
        self.assertEqual(len(calls), 5)
        budget.prepare(payload)
        self.assertEqual(len(calls), 6)
        self.assertEqual(current.call_count, 6)

    def test_fact_discovery_never_retains_an_allocation_without_provenance(self):
        discovery, calls = ModelFactDiscovery(), []

        def native(request, context):
            calls.append(1)
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=ModelContextFacts(
                    "live", runtime_context_tokens=800, requires_runtime_allocation=True
                ),
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )

        for _ in range(2):
            session, payload = self.measurement_session(native)
            session._discovery = discovery
            session.discover_facts(payload)
        self.assertEqual(len(calls), 2)

    def test_native_measurement_admits_disclosure_and_returns_only_inert_facts(self):
        for denied_initially, revoke_inside in ((True, False), (False, True), (False, False)):
            with self.subTest(denied_initially=denied_initially, revoke_inside=revoke_inside):
                self.assert_measurement_checks(denied_initially, revoke_inside)

    def assert_measurement_checks(self, denied_initially, revoke_inside):
        state = {"allowed": not denied_initially}
        calls = []

        def current():
            calls.append("authority")
            if not state["allowed"]:
                raise ContextBudgetError("authority changed")

        def native(request, context):
            calls.append("native")
            if revoke_inside:
                state["allowed"] = False
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=ModelContextFacts("f1", context_window_tokens=1000),
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )

        session, payload = self.measurement_session(native, current)
        if denied_initially:
            with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
                session.prepare(payload)
            self.assertIsNone(session._plan)
        else:
            prepared = session.prepare(payload)
            session.require_prepared_identity(prepared)
        self.assertEqual(calls, ["authority"] if denied_initially else ["authority", "native"])
        if revoke_inside:
            for action in (
                lambda: session.require_dispatch(prepared),
                lambda: session.prepare(payload),
            ):
                with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
                    action()
            self.assertEqual(calls.count("native"), 1)

    def test_preparation_is_explicitly_bound_to_inference_registration(self):
        registration = RuntimeRegistrationContext("ai.example.provider")
        registration.provide_capability(
            provider_id="ai.example.provider.infer",
            capability_name="model.infer",
            risk_class="high",
            handler=handler,
            model_request_preparer=prepare,
        )
        reference = rematerialize_provider_handler_reference(registration.provider_handlers[0])
        self.assertIs(reference.model_request_preparer, prepare)
        self.assertEqual(reference.provider_plugin_id, "ai.example.provider")
        self.assertIs(reference.handler, handler)

    def test_native_release_rechecks_authority_without_reentering_role_admission(self):
        allowed, calls = [True], []

        def current():
            calls.append("release authority")
            if not allowed[0]:
                raise ContextBudgetError("authority changed")

        def prepare_native(request, context):
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=ModelContextFacts("f1", context_window_tokens=1000),
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )

        session, payload = self.measurement_session(prepare_native, current)
        session._dispatch_current = lambda: calls.append("role admission")
        prepared = session.prepare(payload)
        session.require_dispatch(prepared)
        session.require_release(prepared)
        self.assertEqual(calls, ["release authority", "role admission", "release authority"])
        allowed[0] = False
        with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
            session.require_release(prepared)
        self.assertEqual(calls.count("role admission"), 1)

    def test_other_capabilities_and_async_callbacks_cannot_claim_model_preparation(self):
        async def asynchronous(request, context):
            return {}

        for capability, callback in (("memory.recall", prepare), ("model.infer", asynchronous)):
            with self.subTest(capability=capability), self.assertRaises((TypeError, ValueError)):
                RuntimeRegistrationContext("ai.example.provider").provide_capability(
                    provider_id="ai.example.provider.infer",
                    capability_name=capability,
                    risk_class="high",
                    handler=handler,
                    model_request_preparer=callback,
                )

    def test_native_request_is_frozen_and_committed_to_its_core_input(self):
        payload = {"input": [{"type": "text", "text": "private input"}]}
        native = {
            "model": "model",
            "input": "private input",
            "instructions": "instruction",
            "tools": [{"name": "task"}],
        }
        prepared = prepared_native_model_request(
            core_request=payload,
            native_request=native,
            facts=ModelContextFacts("unknown"),
            input_tokens=42,
            kind="estimated",
            method="fixture",
        )
        prepared.require_core_request(payload)
        original_digest = sha256(native_request_bytes(native)).hexdigest()
        native["tools"][0]["name"] = "changed"
        self.assertEqual(prepared.measurement.request_digest, original_digest)
        self.assertEqual(prepared.native_request["tools"][0]["name"], "task")
        with self.assertRaises(ContextBudgetError):
            prepared.require_core_request({"input": "changed"})
        self.assertNotIn("private input", repr(prepared))

    def test_combined_dispatch_guard_rechecks_parent_once_per_boundary(self):
        parent = Mock(return_value=None)
        unrelated = Mock(return_value=None)

        def combined():
            if parent() is not None:
                raise ContextBudgetError("model authority changed")

        def native(request, context):
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=ModelContextFacts("f1", context_window_tokens=1000),
                input_tokens=10,
                kind="estimated",
                method="fixture",
            )

        session, payload = self.measurement_session(
            native,
            require_dispatch_current=combined,
            dispatch_model_guard=parent,
        )
        prepared = session.prepare(payload)
        session.require_dispatch(prepared, model_guard=parent)
        session.require_dispatch(prepared, model_guard=parent)
        self.assertEqual(parent.call_count, 2)
        session.require_dispatch(prepared, model_guard=unrelated)
        unrelated.assert_called_once_with()
        self.assertEqual(parent.call_count, 3)
        parent.return_value = "revoked"
        with self.assertRaisesRegex(ContextBudgetError, "authority changed"):
            session.require_dispatch(prepared, model_guard=parent)
        self.assertEqual(parent.call_count, 4)

    def measurement_session(
        self, prepare_native, current=None, *, static=None, connection=None, **options
    ):
        registration = RuntimeRegistrationContext("ai.example.provider")
        registration.provide_capability(
            provider_id="ai.example.provider.infer",
            capability_name="model.infer",
            risk_class="high",
            handler=handler,
            model_request_preparer=prepare_native,
        )
        if static is not None:
            registration.declare_static_model_context(
                provider_id="ai.example.provider.infer",
                facts=static[0],
                accounting_method=static[1],
            )
        reference = rematerialize_provider_handler_reference(registration.provider_handlers[0])
        payload = {
            "model": {"requested_model_id": "alias"},
            "input": [{"type": "text", "text": "x"}],
        }
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id="measurement",
            command_name="kernel.capability.invoke",
            command_origin="test",
            caller_plugin_id="ai.example.engine",
            capability_name="model.infer",
            requested_provider_id=reference.provider_id,
            selected_provider_id=reference.provider_id,
            selected_provider_plugin_id=reference.provider_plugin_id,
            selected_capability_name="model.infer",
            selected_risk_class="high",
            payload=payload,
        )
        session = ModelMeasurementSession(
            home=Path("/tmp"),
            roots=(),
            storage_provider=None,
            handler=reference,
            envelope=envelope,
            authority_scope=ModelInferenceAuthorityScope.from_parts(
                provider_id=reference.provider_id,
                provider_plugin_id=reference.provider_plugin_id,
                provider_class="deterministic_test",
                model_id="alias",
                data_egress_class="none",
                connection_type_id=connection,
            ),
            require_current=(lambda: None) if current is None else current,
            release_revision="release-a",
            vault=object(),
            **options,
        )
        return session, payload

    def test_model_revision_change_invalidates_measurement_but_pinned_allocation_does_not(self):
        facts = ModelContextFacts("f1", context_window_tokens=1000, model_revision="weights-a")

        def prepare_native(request, context):
            return prepared_native_model_request(
                core_request=request.payload,
                native_request=request.payload,
                facts=facts,
                input_tokens=10,
                kind="estimated",
                method="fixture.accounting.v1",
            )

        session, payload = self.measurement_session(prepare_native)
        session.prepare(payload)
        target = session.target
        facts = ModelContextFacts(
            "f2", context_window_tokens=1000, runtime_context_tokens=800, model_revision="weights-a"
        )
        current = session.prepare(payload)
        self.assertEqual(session.target, target)
        session.require_dispatch(current)
        facts = ModelContextFacts(
            "f3", context_window_tokens=1000, runtime_context_tokens=800, model_revision="weights-b"
        )
        with self.assertRaisesRegex(ContextBudgetError, "revision changed"):
            session.prepare(payload)
        with self.assertRaises(ContextBudgetError):
            session.require_dispatch(current)


@dataclass(frozen=True)
class _CompactionRequest:
    acquisition_id: str
    authority: object
    fresh_authority: bool = False


class CompactionCurrentnessTests(unittest.TestCase):
    def setUp(self):
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

        self.settings = SimpleNamespace(manifest_digest="manifest", settings={})
        self.state = dict(settings=self.settings, grant=True, profile=True, runtime=True)
        self.acquisitions = 0
        self.after_capture = lambda: None
        self.model = Mock(return_value=None)
        self.bound = object.__new__(BoundCompactionProvider)
        self.bound.home = Path("/tmp")
        self.bound.caller, self.bound.plugin_id = "engine", "compactor"
        self.bound._model_current, self.bound._settings = self.model, self.settings
        self.bound.authority = SimpleNamespace(
            schema_id="scope", digest="sha256:" + "0" * 64, payload={}
        )
        self.bound._selection = SimpleNamespace(authority=self.bound.authority)
        self.bound.profile_record = "profile"
        self.bound.storage = SimpleNamespace(context_currentness_facts=self.acquire)
        self.bound._context_owner = SimpleNamespace(require_closed_facts=self.profile_current)
        cursor = object()
        self.publication = SimpleNamespace(
            home=self.bound.home,
            storage_provider=self.bound.storage,
            cursor=cursor,
            history=object(),
        )
        self.bound.runtime = SimpleNamespace(
            _publication_metadata=self.publication,
            active_capabilities=SimpleNamespace(
                has_plugin=lambda caller: True,
                plugin_requires=lambda caller, capability: True,
            ),
        )
        selector = ScopedPermissionGrant(
            "engine", "context.compact", RiskClass.HIGH, "scope", "sha256:" + "0" * 64
        )
        self.request = _CompactionRequest(
            acquisition_id="request",
            authority=SimpleNamespace(
                runtime_cursors=(cursor,),
                settings_plugin_ids=("compactor",),
                scoped_grants=(selector,),
            ),
        )
        self.bound._context_request = lambda owner, **options: (self.publication, self.request)
        self.enterContext(
            patch(
                "branespace.app.services.models.context.provider.runtime_admission_unavailable_reason",
                return_value=None,
            )
        )
        self.enterContext(
            patch(
                "branespace.app.services.models.context.provider.compaction_selection_from_settings",
                return_value=SimpleNamespace(authority=self.bound.authority),
            )
        )

    def acquire(self, request):
        from dataclasses import asdict

        from branespace.kernel.ports.governance.authority_storage import (
            RuntimeAuthorityFacts,
            RuntimeScopedGrantFacts,
        )
        from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts

        self.acquisitions += 1
        captured = dict(self.state)
        self.after_capture()
        selector = request.authority.scoped_grants[0]
        grant = (
            SimpleNamespace(
                **asdict(selector), status=ScopedPermissionGrantStatus.ACTIVE, authority_scope={}
            )
            if captured["grant"]
            else None
        )
        authority = RuntimeAuthorityFacts(
            request.authority,
            (
                SimpleNamespace(
                    cursor=self.publication.cursor,
                    invalidate_all=not captured["runtime"],
                    changed_keys=(),
                ),
            ),
            (("compactor", captured["settings"]),),
            (RuntimeScopedGrantFacts(selector, grant, 1),),
            None,
            None,
        )
        return ContextCurrentnessFacts(request, authority, None, None, None, captured["profile"])

    def profile_current(self, facts):
        if not facts.owner:
            raise ContextBudgetError("profile changed")
        return "profile"

    def test_settings_profile_and_grant_share_one_fresh_acquisition(self):
        self.assertTrue(self.bound.require_current())
        self.assertEqual(self.acquisitions, 1)
        self.model.assert_called_once_with(self.request)

    def test_joint_model_facts_use_the_same_policy_without_a_second_acquisition(self):
        self.bound._model_current = self.acquire
        self.assertTrue(self.bound.require_current())
        self.assertEqual(self.acquisitions, 1)
        self.state["grant"] = False
        with self.assertRaisesRegex(ContextBudgetError, "compaction authority"):
            self.bound.require_current()
        self.assertEqual(self.acquisitions, 2)

    def test_acquisition_is_coherent_and_later_call_observes_revocation(self):
        self.after_capture = lambda: self.state.update(grant=False)
        self.assertTrue(self.bound.require_current())
        with self.assertRaisesRegex(ContextBudgetError, "compaction authority"):
            self.bound.require_current()
        self.assertEqual(self.acquisitions, 2)
        self.assertEqual(self.model.call_count, 2)

    def test_each_currentness_call_rejects_changed_settings_grant_profile_or_runtime(self):
        for field, value in (
            ("settings", SimpleNamespace(manifest_digest="manifest", settings={"changed": True})),
            ("grant", False),
            ("profile", False),
            ("runtime", False),
        ):
            with self.subTest(field=field):
                self.assertTrue(self.bound.require_current())
                previous = self.state[field]
                self.state[field] = value
                try:
                    with self.assertRaises(ContextBudgetError):
                        self.bound.require_current()
                finally:
                    self.state[field] = previous
