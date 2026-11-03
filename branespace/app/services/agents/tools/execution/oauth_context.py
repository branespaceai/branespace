"""Typed OAuth context owned by an already approved Agent tool invocation."""

import time

from branespace.app.services.governance.authorizations.custody.resource import (
    ProtectedResourceOAuthContext,
)
from branespace.app.services.governance.authorizations.custody.resource import (
    TypedResourceOAuthUnavailable as TypedToolOAuthUnavailable,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    OAuthResourceAuthorization,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding

from .operations import FunctionToolInvocationJournal


class TypedToolOAuthContext(ProtectedResourceOAuthContext):
    def __init__(
        self, *, journal, seal, binding, authorization, runtime_scope, resolver, vault=None
    ):
        if (
            type(journal) is not FunctionToolInvocationJournal
            or type(binding) is not SavedToolBinding
            or type(authorization) is not OAuthResourceAuthorization
        ):
            raise TypedToolOAuthUnavailable
        try:
            authorization.require_typed_binding(binding)
        except Exception:
            raise TypedToolOAuthUnavailable from None
        self._journal, self._seal, self._binding = journal, seal, binding
        current = journal.inspect(seal)
        self._initialize(
            authorization=authorization,
            runtime_scope=runtime_scope,
            resolver=resolver,
            vault=vault,
            commitments=binding.payload,
            operation_id=current.reservation.payload["invocation_id"],
            deadline_ns=journal.operation_deadline_ns(seal),
            fences=current.reservation.payload["oauth_fences"],
        )

    def _mark_dispatch(self, record):
        self._journal.mark_dispatch_started(self._seal, protected_resource_dispatch=record)
        return self._journal.inspect(self._seal).dispatch

    def _require_local(self):
        super()._require_local()
        # inspect and operation_deadline_ns inspect only this journal's sealed,
        # acknowledged in-memory record; neither acquires a storage phase.
        current = self._journal.inspect(self._seal)
        if (
            current.settlement is not None
            or current.reservation.approval.payload["saved_profile_tool_binding_digest"]
            != self._binding.digest
            or current.reservation.payload["oauth_fences"]["credential_revision"]
            != self._authorization.snapshot.pointer["bundle_revision"]
            or self._journal.operation_deadline_ns(self._seal) <= time.monotonic_ns()
            or self._acknowledged
            and current.dispatch != self._dispatch
        ):
            raise TypedToolOAuthUnavailable

    def _require_current(self):
        self._require_local()
        if self._provider_open:
            self._journal.revalidate(self._seal)
        else:
            self._journal.revalidate_settlement(self._seal)
        self._require_local()
        current = self._journal.inspect(self._seal)
        journal = self._journal
        storage = journal._storage
        with storage.read("typed_tool_oauth_fence") as phase:
            journal._require_storage(phase)
            phase.session.tool_invocations.require_oauth_fence(current.reservation)

    def _invalidate_recipient(self):
        journal = self._journal
        with journal._transaction("typed_tool_oauth_recipient_rejection") as phase:
            expected = journal.inspect(self._seal)

            def proved(observed):
                if (
                    observed != expected
                    or observed.dispatch != self._dispatch
                    or observed.settlement is not None
                    or self._bearer is None
                    or not self._bearer.reflection_blocked
                ):
                    raise TypedToolOAuthUnavailable

            invalidated = phase.session.tool_invocations.invalidate_oauth_recipient(
                scope=phase.scope,
                expected=expected,
                require_evidence=proved,
            )
        storage = journal._storage
        with storage.read("typed_tool_oauth_rejection_readback") as phase:
            journal._require_storage(phase)
            if (
                phase.session.tool_invocations.inspect_oauth_recipient_rejection(
                    expected.reservation.payload["invocation_id"]
                )
                != invalidated
            ):
                raise TypedToolOAuthUnavailable

    def _require_normalized_current(self):
        # Closing provider use changes this owner's authority callback. Keep
        # that fresh settlement admission once, outside the local byte scan.
        self._require_current()
