"""Detached provider inputs at the sealed invocation's own readback boundary."""

import time

from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    OAuthResourceAuthorization,
    resolve_oauth_typed_binding_authorization,
)
from branespace.kernel.ports.substrate.transactions import CoreWriterReadObservation
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_environment import (
    require_resource_credential,
)

_PROVIDER_READERS = tuple(
    (name, getattr(FunctionToolInvocationJournal, name))
    for name in (
        "revalidate",
        "_revalidate",
        "_with_presenter",
        "inspect",
        "_read_record",
        "_uses_selected_revalidation",
    )
)


class _ProviderBindingRead:
    def __init__(self, tool, admission):
        self.tool, self.admission = tool, admission
        self.observation = self.checkpoint = self.proof = None

    def capture(self, value, transfer):
        transfer.require_native()
        self.observation, self.checkpoint = value, transfer.checkpoint
        self.proof = transfer.before if not transfer.retired else None

    def finish(self, phase):
        session, scope = phase.session, phase.scope
        if self.checkpoint is not None:
            session.transactions.require_phase_unchanged(scope, self.checkpoint)
        if (
            self.observation is None
            or self.proof is None
            or session.observe_core_writer_reads(scope=scope) != self.proof
        ):
            return self.tool._binding_observation(
                admitted_run=True,
                _storage_session=session,
                _transaction_scope=scope,
                _prompt_observations=self.admission._prompt_observations,
            )
        if self.tool.binding.payload["authentication_class"] == "oauth_bearer":
            window = self.observation.credential_window
            if window is None or not window[0] <= time.time_ns() // 1_000_000 < window[1]:
                raise ValueError("oauth_resource_authorization_expired")
        self.tool._require_binding_observation_current(self.observation, admitted_run=True)
        self.tool._require_route_current()
        return self.observation


class _ReservationCredentialRead(_ProviderBindingRead):
    """Test the current credential's lifetime before the reservation writer mutates."""

    deadline = None
    readiness_error = None

    def ready(self, phase, deadline):
        from branespace.app.services.governance.authorizations.lifecycle.refresh import (
            OAuthRefreshUnavailable,
        )

        self.deadline = deadline
        if self.checkpoint is not None:
            phase.session.transactions.require_phase_unchanged(phase.scope, self.checkpoint)
        try:
            expiry = self._expires_at(phase)
        except (OAuthRefreshUnavailable, ValueError) as error:
            # Leave this unmodified writer normally. Its cleanup must be
            # confirmed before reporting the original pre-dispatch refusal.
            self.readiness_error = error
            return False
        return expiry is not None and expiry > deadline + 60_000

    def _expires_at(self, phase):
        from branespace.app.services.governance.connections.catalog.saved_observations import (
            _SavedBindingObservation,
        )

        observed = self.observation
        if (
            type(observed) is _SavedBindingObservation
            and self.proof is not None
            and phase.session.observe_core_writer_reads(scope=phase.scope) == self.proof
            and observed.credential_window is not None
        ):
            self.tool._require_binding_observation_current(observed, admitted_run=True)
            return observed.credential_window[1]
        observed = self.tool._binding_observation(
            maintenance=True,
            admitted_run=True,
            _storage_session=phase.session,
            _transaction_scope=phase.scope,
            _prompt_observations=self.admission._prompt_observations,
        )
        return (
            observed.ready_credential_expires_at_ms
            if type(observed) is _SavedBindingObservation
            else None
        )


_RESERVATION_READERS = tuple(
    (name, getattr(FunctionToolInvocationJournal, name))
    for name in (
        "preparation_deadline",
        "_retain_preparation_deadline",
        "reserve",
        "_reserve",
        "_reserve_record",
        "_transaction",
        "_now",
        "_monotonic_time",
    )
)


def reserve_with_current_credential(
    journal, prepared, admission, approval, arguments, result_limit_bytes
):
    """A due credential returns its original cutoff after the untouched writer closes."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )
    from branespace.app.services.governance.connections.catalog.bindings import (
        _PUBLIC_CONTEXT_METHODS,
        PreparedRemoteFunctionTool,
    )
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        _original_source_pipeline,
    )

    if (
        not _original_journal(journal)
        or getattr(journal._require_current, "__self__", None) is not admission
        or not _original_dispatch(journal, FunctionToolInvocationJournal, _RESERVATION_READERS)
        or not _original_dispatch(prepared, PreparedRemoteFunctionTool, _PUBLIC_CONTEXT_METHODS)
        or admission._remote_tools.get(approval.payload["saved_profile_tool_binding_digest"])
        is not prepared
        or not _original_source_pipeline(prepared._catalog)
    ):
        return NotImplemented
    reader = _ReservationCredentialRead(prepared, admission)
    seal = journal._with_presenter(
        approval,
        lambda: journal._reserve(
            approval=approval,
            arguments=arguments,
            result_limit_bytes=result_limit_bytes,
            oauth_fences=None,
            _credential_read=reader,
        ),
    )
    return seal, reader.deadline, reader.readiness_error


def _original_journal(journal):
    return (
        type(journal) is FunctionToolInvocationJournal
        and all(
            getattr(getattr(journal, name), "__func__", None) is original
            for name, original in _PROVIDER_READERS
        )
        and journal._uses_selected_revalidation(settlement=False)
    )


def provider_binding_after_revalidation(journal, seal, prepared, admission):
    if (
        _original_journal(journal)
        and getattr(journal._require_current, "__self__", None) is admission
    ):
        approval = journal.inspect(seal).reservation.approval
        selected = approval.payload["saved_profile_tool_binding_digest"]
        from branespace.app.services.agents.tools.authority.binding_observation import _eligible

        if (
            admission._remote_tools.get(selected) is prepared
            and _eligible(admission, admission._read_current_boundary, (selected,), False)
            is not None
        ):
            entry = _ProviderBindingRead(prepared, admission)
            return journal._with_presenter(
                approval, lambda: journal._revalidate(seal, provider_entry=entry)
            )
    journal.revalidate(seal)
    return prepared._binding_observation(
        admitted_run=True, _prompt_observations=admission._prompt_observations
    )


class TypedProviderRead(dict):
    """Bound to one original typed binding and one native readback transaction."""

    def __init__(self, profile, binding, provider):
        super().__init__()
        self.profile, self.binding, self.provider = profile, binding, provider
        self.authorization = self.proof = self.checkpoint = None

    def capture(self, value, session, scope):
        if type(value) is not OAuthResourceAuthorization:
            raise ValueError("oauth_typed_binding_unavailable")
        self.authorization = value
        self.proof = session.observe_core_writer_reads(scope=scope)
        self.checkpoint = session.transactions.phase_checkpoint(scope)

    def finish(self, phase):
        session, scope = phase.session, phase.scope
        if self.authorization is not None and type(self.proof) is CoreWriterReadObservation:
            session.transactions.require_phase_unchanged(scope, self.checkpoint)
            if session.observe_core_writer_reads(scope=scope) == self.proof:
                self.profile._require_configuration_identity()
                self.authorization.require_typed_binding(self.binding)
                require_resource_credential(
                    metadata=self.authorization.metadata,
                    now_epoch_ms=time.time_ns() // 1_000_000,
                    admission=True,
                    maintenance=False,
                )
                return self.authorization
        return self.resolve(storage_session=session, transaction_scope=scope)

    def resolve(self, **options):
        return resolve_oauth_typed_binding_authorization(
            home=self.profile.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            binding=self.binding,
            storage_provider=self.provider,
            **options,
        )


def typed_authorization_after_revalidation(journal, seal, profile, binding, provider):
    from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
        uses_original_invocation_currentness,
    )
    from branespace.app.services.agents.tools.authority.binding_observation import (
        original_profile_configuration,
    )
    from branespace.app.services.agents.tools.preparation.services import original_profile_services

    entry = TypedProviderRead(profile, binding, provider)
    if _original_journal(journal):
        owner = journal._require_current.__self__
        live = owner._read_current_boundary.__self__
        approval = journal.inspect(seal).reservation.approval
        if (
            live._profile is profile
            and owner._storage.provider is provider
            and uses_original_invocation_currentness(live)
            and original_profile_configuration(profile)
            and original_profile_services(profile, provider)
            and binding.digest == approval.payload["saved_profile_tool_binding_digest"]
            and any(
                value is binding
                for value in profile.record.document.function_tool_bindings.bindings
            )
        ):
            return journal._with_presenter(
                approval, lambda: journal._revalidate(seal, provider_entry=entry)
            )
    journal.revalidate(seal)
    return entry.resolve()
