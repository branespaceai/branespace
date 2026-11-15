"""One pending-review fact program inside each existing approval writer.

Publication, refresh and a human decision remain independent observations.
Only original local public-MCP readers can lend raw inputs to the unchanged
validator sequence. No readback, presenter or effect boundary is joined here.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from types import MethodType

from branespace.app.services.agents.tools.authority.binding_observation import (
    _eligible,
    _original_dispatch,
    _plain_fields,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant


def _capture(owner, pending):
    from branespace.app.services.agents.runs.function_tools.execution import currentness
    from branespace.app.services.governance.connections.catalog.bindings import (
        _public_context_original,
    )

    from .admission import (
        _PENDING_FACTS_DISPATCH as admission_dispatch,
    )
    from .admission import FunctionToolRunAdmission
    from .operation_approval import (
        _PENDING_FACTS_DISPATCH as review_dispatch,
    )
    from .operation_approval import FunctionToolOperationApprovals

    if not _original_dispatch(owner, FunctionToolOperationApprovals, review_dispatch):
        return None
    if not _plain_fields(owner, ("_admission", "_journal", "_custody")):
        return None
    admission = owner._admission
    if not _original_dispatch(admission, FunctionToolRunAdmission, admission_dispatch):
        return None
    if not _plain_fields(admission, ("_read_current_boundary", "_storage", "_remote_tools",
                                     "_bindings", "_execution_facts", "_use_scopes", "_leaf_scopes")):
        return None
    boundary = admission._read_current_boundary
    if type(boundary) is not MethodType:
        return None
    live = boundary.__self__
    if not _original_dispatch(live, currentness.FunctionToolRunCurrentness, (
        *currentness._REVALIDATION_IMPLEMENTATIONS, *currentness._INVOCATION_IMPLEMENTATIONS,
    )):
        return None
    value = pending.review.approval.payload
    selected = (value["saved_profile_tool_binding_digest"],)
    if pending.review.approval.remembered or admission._remote_presenter is not None:
        return None
    eligible = _eligible(admission, boundary, selected, False)
    if eligible is None or not _public_context_original(live, live._selected, frozenset(selected)):
        return None
    _, profile, tools = eligible
    if len(tools) != 1:
        return None
    # Copy inert cursor coordinates only. The original lease and runtime
    # validators still check generation/currentness in their original order.
    profile_cursor = profile._configuration.lease._owner._cursor
    publication = profile.agent.generation._publication_metadata
    if type(profile_cursor) is not ProfilePreparationChangeCursor or publication is None:
        return None
    index = next(index for index, binding in enumerate(admission._bindings.bindings)
                 if binding.digest == selected[0])
    facts = admission._execution_facts
    requirements = (
        ("model.infer", RiskClass.HIGH, facts.model_scope),
        ("model.infer", RiskClass.HIGH, facts.context_scope),
        ("agent.run.tool_use", RiskClass.CRITICAL, admission._use_scopes[index]),
        (tools[0].binding.payload["capability_name"],
         RiskClass(tools[0].binding.payload["effective_policy"]["risk_floor"]), admission._leaf_scopes[index]),
    )
    grants = tuple(dict.fromkeys(ScopedPermissionGrant(
        caller_plugin_id=facts.caller_plugin_id, capability_name=capability, risk_class=risk,
        authority_scope_schema_id=scope.schema_id, authority_scope_digest=scope.digest,
    ) for capability, risk, scope in requirements))
    return profile, tools, profile_cursor, publication.cursor, grants


@contextmanager
def pending_review_inputs(owner, pending, phase, scope):
    # The bounded writer program cannot lend facts to an independent read.
    if scope is None:
        yield None
        return
    captured = _capture(owner, pending)
    if captured is None:
        yield None
        return
    acquire = getattr(phase.session, "pending_tool_approval_inputs", None)
    if not callable(acquire):
        yield None
        return
    profile, tools, profile_cursor, runtime_cursor, grants = captured
    context = acquire(scope=scope, job_id=owner._admission._job_id, run_id=owner._journal._run_id,
                      profile_cursor=profile_cursor, runtime_cursor=runtime_cursor, grants=grants)
    if context is NotImplemented:
        yield None
        return
    with context as program:
        if program is None:
            yield None
            return
        sources = _PendingPublicPlan(profile, tools, phase, program)
        yield sources
        # A late descriptor replacement does not retroactively select fallback
        # after raw acquisition; it refuses this still-provisional observation.
        current = _capture(owner, pending)
        if (current is None or current[0] is not profile or len(current[1]) != len(tools)
                or any(a is not b for a, b in zip(current[1], tools, strict=True))):
            raise ValueError("tool_operation_review_readers_changed")
        sources.require()


@dataclass(frozen=True, slots=True)
class _PendingPublicPlan:
    profile: object
    tools: tuple
    phase: object
    program: object

    def require(self):
        self.program.require()
        if self.phase.session is not self.program.session:
            raise ValueError("tool_operation_review_source_owner_changed")

    def wrap(self, catalog, generation, inputs, lifetime):
        self.require()
        if not any(tool._catalog is catalog and tool._route._runtime_snapshot is generation
                   for tool in self.tools):
            raise ValueError("tool_operation_review_source_changed")
        runtime = lifetime.enter_context(_borrow_observed_runtime_sources(
            home=catalog._authority._home, plugin_source_roots=catalog._authority._roots,
            mounted_runtime=catalog._mounted, runtime=generation, include_source_inputs=False,
        ))
        return _PendingPublicSources(self, catalog, generation, inputs, runtime)


@dataclass(frozen=True, slots=True)
class _PendingPublicSources:
    plan: _PendingPublicPlan
    catalog: object
    generation: object
    inputs: tuple
    runtime: object

    @contextmanager
    def observe(self, owner, generation, storage, scope):
        self.plan.require()
        if (owner is not self.catalog or generation is not self.generation
                or storage is not self.plan.phase.session or scope is not self.plan.phase.scope):
            raise ValueError("tool_operation_review_source_owner_changed")
        # The existing frontier reader and namespace validator still run here.
        # Its raw rows may be part of this exact pending writer's finite inputs.
        changes = storage.preparation_changes.read(cursor=self.runtime.cursor, runtime_only=True, scope=scope)
        with self.runtime.namespace_observation(changes) as namespace:
            yield self.inputs, namespace
        self.plan.require()
        self.runtime.require_current()
