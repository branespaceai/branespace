"""Authorize native preparation with the same exact model scope as generation."""

from dataclasses import asdict, replace
from hashlib import sha256

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ModelContextTarget
from branespace.kernel.domain.model_context.native_request import (
    PreparedNativeModelRequest,
    native_request_bytes,
)
from branespace.kernel.domain.models.model_inference import selected_model_id
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.tools.agent.authority.scopes import ModelToolsAuthorityScope


class ModelMeasurementSession:
    """One exact leaf and connection, with no model inference or routing callback.

    The invocation owner supplies its live grant/Run/custody revalidator. Native
    preparation may disclose input to that model's counting API; it is therefore
    never invoked as an unauthenticated options or discovery query.
    """

    def __init__(
        self,
        *,
        home,
        roots,
        storage_provider,
        handler,
        envelope,
        authority_scope,
        require_current,
        release_revision,
        require_dispatch_current=None,
        streaming=False,
        vault=None,
    ):
        if (
            type(handler) is not ProviderHandlerReference
            or type(authority_scope) not in (ModelInferenceAuthorityScope, ModelToolsAuthorityScope)
            or not callable(require_current)
            or (require_dispatch_current is not None and not callable(require_dispatch_current))
            or not callable(handler.model_request_preparer)
            or not release_revision
        ):
            raise ContextBudgetError("native model preparation unavailable")
        authority_scope.__post_init__()
        value = authority_scope.payload
        if (
            envelope.capability_name != "model.infer"
            or envelope.selected_capability_name != "model.infer"
            or envelope.selected_risk_class != "high"
            or handler.capability_name != "model.infer"
            or handler.provider_id != envelope.selected_provider_id
            or handler.provider_plugin_id != envelope.selected_provider_plugin_id
            or value["provider"]["provider_id"] != handler.provider_id
            or value["provider"]["provider_plugin_id"] != handler.provider_plugin_id
            or value["model"]["model_id"] != selected_model_id(envelope.payload)
        ):
            raise ContextBudgetError("native model preparation binding mismatch")
        self.home, self.roots, self.storage_provider = home, roots, storage_provider
        self.handler, self.envelope, self.scope = handler, envelope, authority_scope
        self._current, self._release_revision, self._vault = (
            require_current,
            release_revision,
            vault,
        )
        self._dispatch_current = require_current if require_dispatch_current is None else require_dispatch_current
        self._connection = None
        self._connection_id = None
        self._plan = None
        self._model_identity = None
        self._invalidated = False
        if type(streaming) is not bool:
            raise ContextBudgetError("invalid model streaming selection")
        self._streaming = streaming

    def _guard(self):
        self._require_live()
        self._current()
        return True

    def _require_live(self):
        if self._invalidated:
            raise ContextBudgetError("model preparation invalidated")

    def _connection_record(self, record):
        digest = connection_binding_digest(record)
        if self._connection is not None and digest != self._connection:
            raise ContextBudgetError("model connection changed during context preparation")
        self._connection, self._connection_id = digest, record.connection_id

    @property
    def target(self):
        revision = sha256(
            native_request_bytes(
                {
                    "release": self._release_revision,
                    "connection": self._connection,
                    "scope": self.scope.digest,
                    "model_identity": self._model_identity,
                }
            )
        ).hexdigest()
        return ModelContextTarget(
            self.handler.provider_id,
            self._connection_id,
            selected_model_id(self.envelope.payload),
            revision,
        )

    def prepare(self, payload, *, requested_context_tokens=None):
        """Own disclosure admission and local validation of this preparation.

        Compaction callers need no surrounding model-admission wrapper. They
        may reuse an exact returned plan as data; generation still uses dispatch.
        """
        self._guard()
        if selected_model_id(payload) != selected_model_id(self.envelope.payload):
            raise ContextBudgetError("model changed during context preparation")
        self._plan = None
        envelope = replace(self.envelope, payload=payload)
        context = ProviderInvocationContext(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.storage_provider,
            selected_provider_plugin_id=self.handler.provider_plugin_id,
            vault=self._vault if self._vault is not None else default_secret_vault_registry(),
            enforce_bound_connection_type=True,
            bound_connection_type_id=self.scope.payload["connection"]["connection_type_id"],
            operation_authority_guard=self._guard,
            connection_record_validator=self._connection_record,
            requested_model_context_tokens=requested_context_tokens,
            model_response_streaming=self._streaming,
        )
        try:
            result = self.handler.model_request_preparer(envelope, context)
            # These are internal measurement facts, not a new disclosure or
            # permission. The next provider call/publication admits itself.
            self._require_live()
            if type(result) is not PreparedNativeModelRequest:
                raise ContextBudgetError("native model preparation returned invalid evidence")
            result.require_core_request(payload)
            if (
                self.scope.payload["connection"]["connection_type_id"] is not None
                and self._connection is None
            ):
                raise ContextBudgetError("native model preparation did not bind its connection")
            identity = {
                "constraints": {
                    key: value
                    for key, value in asdict(result.facts).items()
                    if key not in {"revision", "runtime_context_tokens"}
                },
                "accounting_method": result.measurement.method,
            }
            if self._model_identity is not None and identity != self._model_identity:
                self._invalidated = True
                raise ContextBudgetError("model or accounting revision changed during preparation")
            self._model_identity = identity
            self._plan = result
            return result
        finally:
            context._invalidate_operation_scope()

    def require_dispatch(self, prepared):
        self._require_live()
        self._dispatch_current()
        self.require_prepared_identity(prepared)

    def require_release(self, prepared):
        """Reauthorize this disclosure without repeating provider-entry callbacks."""
        self._guard()
        self.require_prepared_identity(prepared)

    def require_prepared_identity(self, prepared):
        """Pure ownership of an existing plan; never permission to disclose it."""
        if self._invalidated or self._plan is not prepared:
            raise ContextBudgetError("native request was not prepared by this operation")

    def validate_connection(self, record):
        self._guard()
        self._connection_record(record)
