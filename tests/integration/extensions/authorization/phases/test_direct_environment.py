"""Pure direct-command validation over real canonical typed OAuth facts."""

import time
import unittest
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_authorization_from_facts,
)
from branespace.app.services.governance.capabilities.invocations.oauth_environment import (
    prepare_direct_environment,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.permissions import PermissionGrantStatus
from branespace.kernel.services.capabilities.registry import ActivePluginDescriptor
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
    ceremony_operation_seal,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    trace_coordinates,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.effects import (
    RECORDED_PRE_AMENDMENT_CONTRACTS,
)

from . import test_direct_resource
from .closed_resource_reads import request_for


class DirectEnvironmentTests(unittest.TestCase):
    def setUp(self):
        lifetime = ExitStack()
        self.addCleanup(lifetime.close)
        fixture = self.fixture = test_direct_resource.SQLiteDirectResourceTests()
        fixture.resource_risk_class = "medium"
        lifetime.callback(fixture.doCleanups)
        fixture.setUp()
        lifetime.enter_context(fixture.ready_resource())
        runtime, request = fixture.runtime, request_for(fixture)
        borrowed = lifetime.enter_context(
            _borrow_observed_runtime_sources(
                home=fixture.home,
                plugin_source_roots=fixture.roots,
                mounted_runtime=fixture.mounted,
                runtime=runtime,
            )
        )
        owner = lifetime.enter_context(
            runtime._publication_metadata.storage_provider.oauth_resource_session(
                expected_history=borrowed.history,
            )
        )
        self.logical_owner, self.read_request = owner, request
        facts = self.facts = owner.read_current(request)
        authorization = resolve_oauth_typed_authorization_from_facts(
            home=fixture.home,
            plugin_source_roots=fixture.roots,
            mounted_runtime=fixture.mounted,
            provider_id=fixture.source_id,
            facts=facts,
            source_inputs=borrowed.source_inputs,
        )
        current = facts.current
        approval = next(
            item
            for item in current.approvals
            if item.digest == current.binding["ceremony_approval_digest"]
        )
        registry = runtime.active_capabilities
        provider = next(
            item for item in registry.descriptors() if item.provider_id == fixture.source_id
        )
        self.now = time.time_ns() // 1_000_000
        self.factory_owner = SimpleNamespace(
            _pre_handler_check=None,
            runtime=runtime,
            mounted=fixture.mounted,
            history=borrowed.history,
            connection_type_id=facts.connection_type_id,
            authorization=authorization,
            deadline_epoch_ms=self.now + 60000,
            prepared=SimpleNamespace(
                preparation=SimpleNamespace(app_home=fixture.home),
                plugin_source_roots=fixture.roots,
            ),
            envelope=SimpleNamespace(
                invocation_id=request.invocation_id,
                command_origin="local.cli",
                caller_plugin_id=request.caller_plugin_id,
                capability_name=provider.capability_name,
                selected_provider_id=provider.provider_id,
                selected_provider_plugin_id=provider.provider_plugin_id,
                selected_capability_name=provider.capability_name,
                selected_risk_class=provider.risk_class.value,
                payload={"path": "fixture.document"},
            ),
        )
        self.source_inputs = borrowed.source_inputs
        selected_provider_type = type(runtime._publication_metadata.storage_provider)
        with (
            patch.object(
                selected_provider_type,
                "session",
                side_effect=AssertionError("Factory acquired storage"),
            ),
            patch.object(
                selected_provider_type,
                "phase_session",
                side_effect=AssertionError("Factory acquired phase"),
            ),
        ):
            environment = self.environment = prepare_direct_environment(
                owner=self.factory_owner,
                facts=facts,
                source_inputs=self.source_inputs,
            )
        self.current_inputs = dict(
            source=facts.inputs.source,
            connection=facts.inputs.connection,
            connection_revision=facts.inputs.connection_revision,
            registration=facts.inputs.registration,
            selection=facts.inputs.selection,
            activations=facts.activations,
        )
        self.authorization = dict(
            lifecycle=current.lifecycle,
            lease=current.lease,
            binding=current.binding,
            pointer=current.pointer,
            metadata=authorization.metadata,
            approval=approval,
            ceremony_operation=next(
                item
                for item in current.operations
                if item.record.payload["operation_id"] == approval.payload["operation_id"]
            ),
            ceremony_effect=next(
                item
                for item in current.effects
                if item.record.payload["operation_id"] == approval.payload["operation_id"]
                and item.pending is not None
                and item.record.kind == "code_exchange"
            ),
            now_epoch_ms=self.now,
        )
        self.base = capability_invocation_trace_payload(
            invocation_id=request.invocation_id,
            command_name="kernel.capability_invocations.invoke",
            command_origin="local.cli",
            caller_plugin_id=request.caller_plugin_id,
            capability_name=provider.capability_name,
            requested_provider_id=provider.provider_id,
            selected_provider_id=provider.provider_id,
            selected_provider_plugin_id=provider.provider_plugin_id,
            selected_capability_name=provider.capability_name,
            selected_risk_class=provider.risk_class.value,
            invocation_state="unavailable",
            invocation_reason="Protected-resource invocation unavailable.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
        reservation = dict(
            invocation_id=request.invocation_id,
            deadline_epoch_ms=environment.deadline_epoch_ms,
            consumer_binding=environment.consumer_binding,
            authority_scope=environment.expected_authority_scope,
            request_digest=environment.request_digest,
        )
        self.reservation = reservation | {"oauth_fences": facts.prepare_oauth_fences(reservation)}

    def test_fresh_facts_use_ordinary_policy_and_exact_invocation(self):
        self.environment.require_current_inputs(**self.current_inputs)
        self.environment.require_policy(self.facts.permissions)
        self.environment.require_authorization(**self.authorization)
        self.environment.require_invocation(
            base=self.base, reservation=self.reservation, now_epoch_ms=self.now
        )
        with self.assertRaises(ValueError):
            self.environment.require_policy(())
        revoked = replace(
            self.facts.permissions[0],
            status=PermissionGrantStatus.REVOKED,
            revoked_by="local.node.operator",
            revoked_at="2026-10-31T00:00:00Z",
        )
        for grants in ((revoked,), (*self.facts.permissions, *self.facts.permissions)):
            with self.subTest(grants=grants), self.assertRaises(ValueError):
                self.environment.require_policy(grants)
        for base, reservation, now in (
            (self.base | {"caller_plugin_id": "fixture.other"}, self.reservation, self.now),
            (self.base, self.reservation | {"request_digest": "sha256:" + "f" * 64}, self.now),
            (self.base, self.reservation, self.environment.deadline_epoch_ms),
            (self.base, self.reservation, True),
        ):
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.environment.require_invocation(
                    base=base, reservation=reservation, now_epoch_ms=now
                )

    def test_changed_source_credential_or_consumed_parent_rejects(self):
        inputs = self.current_inputs
        activation = next(
            fact
            for fact in inputs["activations"]
            if fact.lifecycle.plugin_id == self.environment.caller.plugin_id
        )
        changed_activation = replace(
            activation,
            lifecycle=replace(
                activation.lifecycle,
                state=PluginLifecycleState.DISABLED,
            ),
        )
        for change in (
            dict(connection_revision=inputs["connection_revision"] + 1),
            dict(
                activations=tuple(
                    changed_activation if fact is activation else fact
                    for fact in inputs["activations"]
                )
            ),
            dict(activations=()),
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                self.environment.require_current_inputs(**(inputs | change))
        arguments = self.authorization
        for change in (
            dict(now_epoch_ms=arguments["metadata"].payload["expires_at_epoch_ms"] - 60000),
            dict(
                pointer=dict(
                    arguments["pointer"],
                    bundle_revision=arguments["pointer"]["bundle_revision"] + 1,
                )
            ),
            dict(lifecycle=replace(arguments["lifecycle"], state="refreshing")),
            dict(
                lease=replace(
                    arguments["lease"],
                    operation_id=arguments["ceremony_operation"].record.payload["operation_id"],
                )
            ),
        ):
            with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                self.environment.require_authorization(**(arguments | change))
        # Canonical replay admits the former package digest; new authority still
        # requires the exact currently activated code-exchange package.
        effect = arguments["ceremony_effect"]
        historical = dict(
            effect.record.payload, contract_digest=RECORDED_PRE_AMENDMENT_CONTRACTS["code_exchange"]
        )
        historical["operation_seal_digest"] = ceremony_operation_seal(historical)
        record = OAuthCeremonyEffect(historical)
        trace = dict(effect.trace, invocation_digest=record.digest) | {
            key: record.payload[key] for key in trace_coordinates(record)
        }
        historical = replace(effect, record=record, trace=trace)
        with self.assertRaises(ValueError):
            self.environment.require_authorization(**(arguments | {"ceremony_effect": historical}))

    def test_environment_rejects_opaque_or_foreign_runtime_inputs(self):
        for change in (
            dict(caller=object()),
            dict(source=object()),
            dict(command_origin="remote.channel"),
            dict(invocation_id="not-an-identity"),
            dict(deadline_epoch_ms=True),
            dict(caller=ActivePluginDescriptor(self.environment.caller.plugin_id, ())),
            dict(resource_compatibility=object()),
        ):
            with self.subTest(change=tuple(change)), self.assertRaises((ValueError, TypeError)):
                replace(self.environment, **change)
        for change in (
            dict(_pre_handler_check=lambda: self.fail("Factory called the custom callback")),
            dict(history=object()),
            dict(authorization=replace(self.factory_owner.authorization, metadata=object())),
        ):
            with self.subTest(owner=tuple(change)), self.assertRaises(ValueError):
                prepare_direct_environment(
                    owner=SimpleNamespace(**(vars(self.factory_owner) | change)),
                    facts=self.facts,
                    source_inputs=self.source_inputs,
                )
