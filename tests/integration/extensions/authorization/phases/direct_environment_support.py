"""Pure direct-command validation over real canonical typed OAuth facts."""

import time
import unittest
from contextlib import ExitStack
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
