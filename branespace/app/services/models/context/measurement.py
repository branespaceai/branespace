"""Authorize native preparation with the same exact model scope as generation."""

from collections import OrderedDict
from dataclasses import asdict, replace
from hashlib import sha256
from threading import Lock

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.app.services.governance.connection_context.queries import (
    _ConnectionValidationAuthority,
    _same_authority_guard,
)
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


class ModelFactDiscovery:
    """Bounded publication-owned metadata; no request, count or permission."""

    def __init__(self):
        self._lock, self._values = Lock(), OrderedDict()

    def get(self, key):
        with self._lock:
            value = self._values.get(key)
            if value is not None:
                self._values.move_to_end(key)
            return value

    def remember(self, key, prepared):
        facts = prepared.facts
        # The contract conflates configured allocation with live observation.
        # Neither may be retained while its provenance is ambiguous.
        if facts.runtime_context_tokens is not None:
            return
        with self._lock:
            self._values[key] = (facts, prepared.measurement.method)
            self._values.move_to_end(key)
            while len(self._values) > 64:
                self._values.popitem(last=False)

    def evict(self, key):
        with self._lock:
            self._values.pop(key, None)


def _model_identity(facts, method):
    return {
        "constraints": {
            key: value
            for key, value in asdict(facts).items()
            if key not in {"revision", "runtime_context_tokens"}
        },
        "accounting_method": method,
    }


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
        dispatch_model_guard=None,
        streaming=False,
        reasoning_effort=None,
        vault=None,
        discovery=None,
        connection_record_validator=None,
    ):
        if (
            type(handler) is not ProviderHandlerReference
            or type(authority_scope) not in (ModelInferenceAuthorityScope, ModelToolsAuthorityScope)
            or not callable(require_current)
            or (require_dispatch_current is not None and not callable(require_dispatch_current))
            or (
                dispatch_model_guard is not None
                and (not callable(dispatch_model_guard) or require_dispatch_current is None)
            )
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
        self._dispatch_current = (
            require_current if require_dispatch_current is None else require_dispatch_current
        )
        self._dispatch_model_guard = dispatch_model_guard
        self._connection_validator = connection_record_validator
        self._connection = None
        self._connection_id = None
        self._plan = None
        self._model_identity = None
        self._invalidated = False
        if type(streaming) is not bool:
            raise ContextBudgetError("invalid model streaming selection")
        self._streaming = streaming
        self.reasoning_effort = reasoning_effort
        if discovery is not None and type(discovery) is not ModelFactDiscovery:
            raise ContextBudgetError("invalid model fact discovery owner")
        self._discovery = discovery
        self._discovery_key = self._discovered_facts = None

    def discover_facts(self, payload):
        self._require_live()
        known = self.handler.static_model_context
        if known is not None or self._discovery is not None:
            if selected_model_id(payload) != selected_model_id(self.envelope.payload):
                raise ContextBudgetError("model changed during context discovery")
            # Resolve the current logical binding without releasing credentials
            # or calling the provider. The measuring call admits itself later.
            connection_type = self.scope.payload["connection"]["connection_type_id"]
            if connection_type is not None:
                # Only inspect the logical binding for the discovery key. This
                # Core-owned context is never handed to provider code, and no
                # credential is requested. Preparation still admits its own
                # disclosure through _guard and re-proves every discovered fact.
                context = self._context(
                    None, validate_record=self._connection_record, binding_discovery=True
                )
                try:
                    context.require_default_connection(connection_type)
                finally:
                    context._invalidate_operation_scope()
            if known is None:
                key = self._fact_key()
                known = self._discovery.get(key)
                if known is not None:
                    self._discovery_key = key
            if known is not None:
                self._discovered_facts = known[0]
                self._model_identity = _model_identity(*known)
                return known[0]
        prepared = self.prepare(payload)
        if self._discovery is not None:
            self._discovery_key = self._fact_key()
            self._discovery.remember(self._discovery_key, prepared)
        return prepared.facts

    def _fact_key(self):
        return (
            self.handler.provider_plugin_id,
            self.handler.provider_id,
            self._release_revision,
            self._connection,
            selected_model_id(self.envelope.payload),
            self.scope.digest,
            self.reasoning_effort,
        )

    def invalidate_discovery(self):
        if self._discovery is not None and self._discovery_key is not None:
            self._discovery.evict(self._discovery_key)

    def _guard(self):
        self._require_live()
        self._current()
        return True

    def _require_live(self):
        if self._invalidated:
            raise ContextBudgetError("model preparation invalidated")

    def _connection_record(self, record):
        if self._connection_validator is not None:
            self._connection_validator(record)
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
        connection_bound = False

        def bind_connection(record):
            nonlocal connection_bound
            self._connection_record(record)
            connection_bound = True

        context = self._context(requested_context_tokens, validate_record=bind_connection)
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
                and not connection_bound
            ):
                raise ContextBudgetError("native model preparation did not bind its connection")
            identity = _model_identity(result.facts, result.measurement.method)
            if self._model_identity is not None and identity != self._model_identity:
                self._invalidated = True
                raise ContextBudgetError("model or accounting revision changed during preparation")
            if (
                self._discovered_facts is not None
                and not result.facts.requires_runtime_allocation
                and result.facts != self._discovered_facts
            ):
                self._invalidated = True
                raise ContextBudgetError("model discovery changed during preparation")
            self._model_identity = identity
            self._plan = result
            return result
        except BaseException:
            self.invalidate_discovery()
            raise
        finally:
            context._invalidate_operation_scope()

    def _context(self, requested_context_tokens, *, validate_record, binding_discovery=False):
        def require_discovery_live():
            self._require_live()
            return True

        return ProviderInvocationContext(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.storage_provider,
            selected_provider_plugin_id=self.handler.provider_plugin_id,
            vault=self._vault if self._vault is not None else default_secret_vault_registry(),
            enforce_bound_connection_type=True,
            bound_connection_type_id=self.scope.payload["connection"]["connection_type_id"],
            operation_authority_guard=require_discovery_live if binding_discovery else self._guard,
            connection_record_validator=(
                validate_record
                if binding_discovery
                else _ConnectionValidationAuthority(self._guard, validate_record)
            ),
            requested_model_context_tokens=requested_context_tokens,
            model_response_streaming=self._streaming,
            model_reasoning_effort=self.reasoning_effort,
        )

    def require_dispatch(self, prepared, *, model_guard=None):
        self._require_live()
        # The Core composition may own this exact parent guard together with
        # Context facts in one fresh read. A different parent keeps its check.
        # This transfers responsibility, never an earlier authorization answer.
        if (
            model_guard is not None
            and not _same_authority_guard(
                model_guard,
                self._dispatch_model_guard,
            )
            and model_guard() is not None
        ):
            raise ContextBudgetError("model authority changed")
        self._dispatch_current()
        self.require_prepared_identity(prepared)

    def require_release(self, prepared):
        """Reauthorize this disclosure without repeating provider-entry callbacks."""
        self._guard()
        self.require_prepared_identity(prepared)

    def require_prepared_identity(self, prepared):
        """Pure ownership of an existing plan; never permission to disclose it."""
        if self._invalidated or prepared is None or self._plan is not prepared:
            raise ContextBudgetError("native request was not prepared by this operation")

    def validate_connection(self, record):
        self._guard()
        self._connection_record(record)
