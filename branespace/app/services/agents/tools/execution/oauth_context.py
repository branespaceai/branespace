"""Typed OAuth context owned by an already approved Agent tool invocation."""

import time
from threading import get_ident

from branespace.app.services.governance.authorizations.custody.resource import (
    ProtectedResourceOAuthContext,
)
from branespace.app.services.governance.authorizations.custody.resource import (
    TypedResourceOAuthUnavailable as TypedToolOAuthUnavailable,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    OAuthResourceAuthorization,
)
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    inspect_tool_recipient_rejection,
    invalidate_tool_recipient,
    require_resource_reservation,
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

    def _require_current(self):
        if not self._open or get_ident() != self._thread:
            raise TypedToolOAuthUnavailable
        self._scope._run_while_active(lambda: None)
        if self._provider_open:
            self._journal.revalidate(self._seal)
        else:
            self._journal.revalidate_settlement(self._seal)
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
        require_resource_reservation(
            self._journal._store._connection,
            self._journal._transactions,
            current.reservation,
            kind="tool",
        )

    def _invalidate_recipient(self):
        journal = self._journal
        with journal._transactions.transaction() as scope:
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

            invalidated = invalidate_tool_recipient(
                journal._store._connection,
                journal._transactions,
                scope=scope,
                expected=expected,
                require_evidence=proved,
            )
        if (
            inspect_tool_recipient_rejection(
                journal._store._connection,
                journal._transactions,
                expected.reservation.payload["invocation_id"],
            )
            != invalidated
        ):
            raise TypedToolOAuthUnavailable
