"""Exact canonical model authority reads on the retained selected Core store."""

from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.governance.permissions.storage import (
    effective_runtime_grants,
    permission_read_session,
    read_published_scoped_admission,
    runtime_authority_snapshot,
)
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantReadError,
    ScopedPermissionGrantReadError,
)
from branespace.kernel.services.permissions.scoped_grants import effective_scoped_grant

SCOPED_MODEL_AUTHORITY_REQUIRED_REASON = "scoped model authority grant required"
MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON = "model authority scope unavailable"
SELECTED_MODEL_ID_REQUIRED_REASON = "selected model id is required"


class ModelAdmissionRead:
    """One lazy read owner, shared by generic and exact model permission checks.

    Generic syntax and runtime loading finish before read_grants is called.
    This host dependency cannot escape preparation or open a second session.
    """

    def __init__(self, *, storage_session=None, transaction_scope=None, provider_id=None):
        self._borrowed = storage_session
        self.scope = transaction_scope
        self._lifetime = ExitStack()
        self._active = False
        self.session = None
        self._requested_provider = provider_id
        self._child = None
        self._child_session = None
        self._selected = None
        self._scoped_unavailable = False

    def __enter__(self):
        self._active = True
        return self

    def __exit__(self, *error):
        try:
            return self._lifetime.__exit__(*error)
        finally:
            self.session = None
            self._child = self._child_session = None
            self._selected = None
            self._scoped_unavailable = False
            self._active = False

    def read_grants(
        self,
        home,
        *,
        storage_provider,
        runtime_loading_result,
        caller_plugin_id,
        capability_name,
        status,
        request_payload,
    ):
        if not self._active or self.session is not None or self._selected is not None:
            raise PermissionGrantReadError("Model admission read is unavailable.")
        if self._child is not None:
            (child_home, provider, runtime, publication, caller), facts = self._child
            self._child = None
            if (
                child_home != home
                or provider is not storage_provider
                or runtime is not runtime_loading_result
                or publication is not runtime._publication_metadata
                or caller != caller_plugin_id
                or capability_name != MODEL_INFER_CAPABILITY_NAME
                or status is not PermissionGrantStatus.ACTIVE
            ):
                raise PermissionGrantReadError(
                    "Child model preparation changed its grant selectors."
                )
            return self._generic_records(
                home,
                storage_provider,
                runtime_loading_result,
                caller_plugin_id,
                facts,
                facts.scoped_grants[-1],
            )
        borrowed = self._child_session if self._child_session is not None else self._borrowed
        if (
            borrowed is None
            and self.scope is None
            and status is PermissionGrantStatus.ACTIVE
            and capability_name == MODEL_INFER_CAPABILITY_NAME
        ):
            values = self._read_model_grants(
                home,
                storage_provider,
                runtime_loading_result,
                caller_plugin_id,
                selected_model_id(request_payload),
            )
            if values is not NotImplemented:
                return values
        boundary = (
            permission_read_session(
                home, storage_provider, runtime_loading_result=runtime_loading_result
            )
            if borrowed is None
            else runtime_authority_snapshot(
                home=home,
                storage_provider=storage_provider,
                runtime_loading_result=runtime_loading_result,
                storage_session=borrowed,
                transaction_scope=self.scope,
            )
        )
        try:
            self.session = self._lifetime.enter_context(boundary)
            return self.session.permissions.list_filtered_grants(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                status=status,
                limit=100,
            )
        except Exception:
            raise PermissionGrantReadError("Model admission read is unavailable.") from None

    def child_grants(self, home, provider, runtime, caller, selectors):
        """Lend one original acquisition to the consecutive Run and model preflights."""
        if (
            not self._active
            or self._child is not None
            or self._child_session is not None
            or self._borrowed is not None
            or self.scope is not None
            or not selectors
            or selectors[-1].caller_plugin_id != caller
            or selectors[-1].capability_name != MODEL_INFER_CAPABILITY_NAME
        ):
            raise PermissionGrantReadError("Child model preparation is unavailable.")
        publication = runtime._publication_metadata
        facts = read_published_scoped_admission(
            home,
            storage_provider=provider,
            runtime_loading_result=runtime,
            selectors=selectors,
            permission_request=PermissionRequest(caller, MODEL_INFER_CAPABILITY_NAME),
        )
        if facts is NotImplemented:
            self._child_session = self._lifetime.enter_context(
                permission_read_session(home, provider, runtime_loading_result=runtime)
            )
            return NotImplemented
        self._child = ((home, provider, runtime, publication, caller), facts)
        return effective_runtime_grants(facts)

    @property
    def child_session(self):
        return self._child_session

    def _generic_records(self, home, provider, runtime, caller, facts, selected):
        from branespace.app.services.governance.capabilities.admissions.observations import (
            PermissionAdmissionObservation,
        )

        generic = replace(facts, request=replace(facts.request, scoped_grants=()), scoped_grants=())
        binding = dict(
            home=home,
            provider=provider,
            runtime=runtime,
            caller_plugin_id=caller,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        )
        with PermissionAdmissionObservation.for_runtime_authority(
            facts=generic, **binding
        ) as observation:
            records = observation.require_grants(**binding)
        self._selected = (home, provider, runtime, runtime._publication_metadata, selected)
        return records

    def _read_model_grants(self, home, provider, runtime, caller, model_id):
        """Acquire both selectors at the ordinary preflight's existing read boundary."""
        if (
            not model_id
            or type(runtime) is not PluginRuntimeLoadingResult
            or provider is None
            or not runtime.active_capabilities.sealed
        ):
            return NotImplemented
        descriptors = tuple(
            item
            for item in runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
            if self._requested_provider is None or item.provider_id == self._requested_provider
        )
        if len(descriptors) != 1:
            return NotImplemented
        (descriptor,) = descriptors
        authorities = tuple(
            item
            for item in runtime.model_inference_authorities
            if (item.provider_id, item.provider_plugin_id)
            == (descriptor.provider_id, descriptor.provider_plugin_id)
        )
        if len(authorities) != 1:
            return NotImplemented
        try:
            scope = _model_scope(
                descriptor.provider_id, descriptor.provider_plugin_id, authorities[0], model_id
            )
        except ModelInferenceAuthorityValidationError:
            return NotImplemented
        selector = ScopedPermissionGrant(
            caller,
            MODEL_INFER_CAPABILITY_NAME,
            descriptor.risk_class,
            scope.schema_id,
            scope.digest,
        )
        request = PermissionRequest(caller, MODEL_INFER_CAPABILITY_NAME)
        try:
            facts = read_published_scoped_admission(
                home,
                storage_provider=provider,
                runtime_loading_result=runtime,
                selectors=(selector,),
                permission_request=request,
            )
            if facts is NotImplemented:
                return NotImplemented
            return self._generic_records(
                home, provider, runtime, caller, facts, facts.scoped_grants[0]
            )
        except ScopedPermissionGrantReadError:
            # The generic preflight still owns its own denial and public reason.
            # An unavailable combined acquisition can never authorize the later scoped check.
            self._scoped_unavailable = True
            return NotImplemented
        except PermissionGrantReadError as exc:
            raise PermissionGrantReadError("Model admission read is unavailable.") from exc

    def take_selected_record(self, home, provider, runtime, selector):
        """Only the immediately following matching decision can consume this acquisition."""
        saved, self._selected = self._selected, None
        if self._active and self._scoped_unavailable:
            raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
        if saved is not None and self._active:
            old_home, old_provider, old_runtime, publication, fact = saved
            if (
                home == old_home
                and provider is old_provider
                and runtime is old_runtime
                and runtime._publication_metadata is publication
                and selector == fact.selector
            ):
                return effective_scoped_grant(publication.history, fact.record, fact.event_revision)
        return NotImplemented


def _model_scope(provider, plugin, authority, model):
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=provider,
        provider_plugin_id=plugin,
        provider_class=authority.provider_class,
        model_id=model,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )


@dataclass(frozen=True)
class ModelInferenceAuthorityDecision:
    allowed: bool
    reason: str
    scope: ModelInferenceAuthorityScope | None = None


def decide_model_inference_authority(
    *,
    app_home: Path,
    caller_plugin_id: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_risk_class: str,
    request_payload: Any,
    authority: ModelInferenceProviderAuthorityDescriptor | None,
    storage_provider: PluginRuntimeStorageProvider,
    runtime_loading_result: PluginRuntimeLoadingResult,
    storage_session=None,
    transaction_scope=None,
    admission_read=None,
) -> ModelInferenceAuthorityDecision:
    if authority is None:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
        )

    model_id = selected_model_id(request_payload)
    if model_id is None:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=SELECTED_MODEL_ID_REQUIRED_REASON,
        )

    try:
        scope = _model_scope(selected_provider_id, selected_provider_plugin_id, authority, model_id)
        risk_class = RiskClass(selected_risk_class)
    except ModelInferenceAuthorityValidationError, ValueError:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
        )

    try:
        if storage_provider is None or not isinstance(
            runtime_loading_result, PluginRuntimeLoadingResult
        ):
            raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
        selector = ScopedPermissionGrant(
            caller_plugin_id, MODEL_INFER_CAPABILITY_NAME, risk_class, scope.schema_id, scope.digest
        )
        record = NotImplemented
        if type(admission_read) is ModelAdmissionRead and transaction_scope is None:
            record = admission_read.take_selected_record(
                app_home, storage_provider, runtime_loading_result, selector
            )
        if record is NotImplemented:
            with (
                nullcontext(storage_session)
                if storage_session is not None
                else permission_read_session(
                    app_home, storage_provider, runtime_loading_result=runtime_loading_result
                )
            ) as session:
                if transaction_scope is None:
                    session.require_coherent_read()
                else:
                    session.require_participants(transaction_scope)
                history = session.require_observed_history(
                    runtime_loading_result._publication_metadata.history
                )
                state = session.scoped_permissions.get_current_with_event_revision(
                    caller_plugin_id=caller_plugin_id,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    risk_class=risk_class,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                )
                record = effective_scoped_grant(history, *state)
        if record is not None and record.authority_scope != scope.payload:
            raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
    except PermissionGrantReadError, ScopedPermissionGrantReadError:
        return ModelInferenceAuthorityDecision(
            allowed=False,
            reason=MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON,
            scope=scope,
        )

    if record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE:
        return ModelInferenceAuthorityDecision(
            allowed=True,
            reason="scoped model authority grant matched.",
            scope=scope,
        )

    return ModelInferenceAuthorityDecision(
        allowed=False,
        reason=SCOPED_MODEL_AUTHORITY_REQUIRED_REASON,
        scope=scope,
    )


def read_exact_model_inference_grant(
    *,
    app_home: Path,
    expected: ScopedPermissionGrant,
    storage_provider: PluginRuntimeStorageProvider,
    runtime_loading_result: PluginRuntimeLoadingResult,
    storage_session=None,
    transaction_scope=None,
):
    """Read the exact canonical grant in the supplied runtime's coherent history."""
    if not isinstance(runtime_loading_result, PluginRuntimeLoadingResult):
        raise ScopedPermissionGrantReadError(MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON)
    with runtime_authority_snapshot(
        home=app_home,
        storage_provider=storage_provider,
        runtime_loading_result=runtime_loading_result,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    ) as session:
        state = session.scoped_permissions.get_current_with_event_revision(
            caller_plugin_id=expected.caller_plugin_id,
            capability_name=expected.capability_name,
            risk_class=expected.risk_class,
            authority_scope_schema_id=expected.authority_scope_schema_id,
            authority_scope_digest=expected.authority_scope_digest,
        )
    return (effective_scoped_grant(runtime_loading_result._publication_metadata.history, *state),)
