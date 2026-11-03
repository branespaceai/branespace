"""Closed ordinary OAuth facts from one selected, coherent storage boundary.

Only bounded detached records and selectors survive acquisitions. Fresh raw
rows or an audited complete native clock must prove their currency. These facts
are not an approval; the host reruns policy, runtime, deadline and custody checks.
"""

from contextlib import suppress
from dataclasses import dataclass
from threading import get_ident
from weakref import WeakValueDictionary, ref

from branespace.data_layer.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCurrentFacts,
)
from branespace.data_layer.authorization_journal.phase import activation
from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader, _pins
from branespace.data_layer.authorization_journal.phase.components import require_components
from branespace.data_layer.authorization_journal.source.input_query import (
    binding_input_query_parts,
    current_input_query_parts,
)
from branespace.data_layer.authorization_journal.source.inputs import (
    InputRoots,
    decode_current_input_records,
)
from branespace.data_layer.transactions.observations import UnretainedObservation, retained_size
from branespace.data_layer.transactions.phase import DeferredStorageSession, fixed_read_boundary
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantRecord,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)

from .decoding import CeremonyDecodeMemo
from .initial_query import require_roots, roots_parts
from .observation_queries import (
    binding_resource_parts,
    decode_default,
    decode_resource,
    default_parts,
    resource_parts,
)
from .permissions import decode_records as decode_permissions
from .permissions import query_parts as permission_parts
from .projection_query import before_append_parts, decode_before_append
from .resource_custody import OAuthResourceUseUnavailable, require_resource_state
from .retention import MAX_RETAINED_BYTES, admission, copy_facts

_FACTORY = object()
_ISSUED_FACTS = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class ResourcePhaseFacts:
    storage_observation: object
    runtime_cursor: ProfilePreparationChangeCursor
    permissions: tuple[PermissionGrantRecord, ...]
    ceremony: object
    current: AuthorizationCurrentFacts
    inputs: object
    activations: tuple
    invocation: object
    connection_type_id: str
    invocation_id: str
    caller_plugin_id: str
    capability_name: str
    frontier: tuple
    _factory: object
    _writer_origin: object = None
    _projection: object = None

    def __post_init__(self):
        if self._factory is not _FACTORY:
            raise AuthorizationCeremonyUnavailable

    def require_issued(self):
        if _ISSUED_FACTS.get(id(self)) is not self:
            raise AuthorizationCeremonyUnavailable

    @property
    def history(self):
        self.require_issued()
        return self.storage_observation.history

    @property
    def revision(self):
        self.require_issued()
        return self.storage_observation.revision

    def require_runtime_cursor(self, expected):
        self.require_issued()
        if type(expected) is not ProfilePreparationChangeCursor or expected != self.runtime_cursor:
            raise AuthorizationCeremonyUnavailable

    def read_permissions(self, phase):
        from .permission_custody import read_permissions

        self.require_issued()
        return read_permissions(self, phase)

    def bind_writer_permissions(self, *, session, scope, checkpoint):
        from .permission_custody import writer_permissions

        self.require_issued()
        return writer_permissions(self, session=session, scope=scope, checkpoint=checkpoint)

    def require_permissions_selector(self, caller_plugin_id, capability_name):
        self.require_issued()
        if (caller_plugin_id, capability_name) != (self.caller_plugin_id, self.capability_name):
            raise AuthorizationCeremonyUnavailable

    def require_oauth_fence(self, reservation):
        """Validate the ordinary fence from this phase's raw current facts.

        Disconnect completion keeps its existing exact dispatch/intention proof
        reader until that additional canonical witness joins this acquisition.
        """
        value = reservation.payload
        expected = self.prepare_oauth_fences(
            {name: item for name, item in value.items() if name != "oauth_fences"},
            allow_dispatched=True,
        )
        if value["oauth_fences"] != expected:
            raise OAuthResourceUseUnavailable

    def prepare_oauth_fences(self, value, *, allow_dispatched=False):
        """Derive the existing fence from the same validated raw resource facts."""
        self.require_issued()
        if self.current.disconnect_requested:
            raise OAuthResourceUseUnavailable

        def selection(identity):
            selected = self.inputs.selection
            if selected.payload["selection_id"] != identity:
                raise OAuthResourceUseUnavailable
            return selected

        def recipient(binding):
            if binding != self.current.pointer["binding_digest"]:
                raise OAuthResourceUseUnavailable

        def unavailable(*args):
            raise OAuthResourceUseUnavailable

        expected, _, _ = require_resource_state(
            snapshot=self.current,
            value=value,
            kind="capability",
            allow_dispatched=allow_dispatched,
            read_selection=selection,
            require_dispatch=unavailable,
            require_recipient=recipient,
        )
        return expected


def _roots(current):
    binding = current.binding
    if binding is None or current.pointer is None:
        raise AuthorizationCeremonyUnavailable
    approvals = tuple(
        value for value in current.approvals if value.digest == binding["ceremony_approval_digest"]
    )
    if len(approvals) != 1:
        raise AuthorizationCeremonyUnavailable
    parents = approvals[0].payload["parents"]
    return InputRoots(
        parents["connection_id"],
        parents["registration_record"]["registration_id"],
        parents["registration_selection_id"],
    ), current.pointer["binding_digest"]


class ResourcePhaseReader:
    """Acquire one current resource closure with one bounded raw-fact retention slot."""

    __slots__ = ("_reader", "_selectors", "_thread", "_decoder", "_closed", "_retained", "_pending")

    def __init__(self, session, components):
        require_components(components)
        self._reader = RefreshPhaseReader(session, components)
        self._selectors = None
        self._thread = get_ident()
        self._decoder, self._closed = CeremonyDecodeMemo(), False
        self._retained = self._pending = None

    def _require(self, storage):
        if self._closed or self._thread != get_ident() or _pins(storage) != self._reader._pins:
            raise AuthorizationCeremonyUnavailable
        storage._require_read_participants()
        require_components(self._reader._components)

    def acquire(
        self, storage, *, connection_type_id, invocation_id, caller_plugin_id,
        capability_name, plugin_ids, runtime_cursor, cursor=None, _projection=False,
    ):
        self._require(storage)
        components = self._reader._components
        witness = None
        if components.mutation_witness is not None:
            witness = components.mutation_witness(storage._connection, storage.transactions)
        try:
            return self._acquire(storage,
                connection_type_id=connection_type_id, invocation_id=invocation_id,
                caller_plugin_id=caller_plugin_id, capability_name=capability_name,
                plugin_ids=plugin_ids, runtime_cursor=runtime_cursor, cursor=cursor,
                clock_eligible=components.mutation_witness is None or witness is not None,
                projection=_projection,
            )
        finally:
            if witness is not None:
                components.mutation_require_witness(
                    storage._connection, storage.transactions, witness,
                )

    def _acquire(
        self,
        storage,
        *,
        connection_type_id,
        invocation_id,
        caller_plugin_id,
        capability_name,
        plugin_ids,
        runtime_cursor,
        cursor=None,
        clock_eligible=True,
        projection=False,
    ):
        self._require(storage)
        if type(projection) is not bool or projection and storage.transactions._scope is None:
            raise AuthorizationCeremonyUnavailable
        if (
            type(runtime_cursor) is not ProfilePreparationChangeCursor
            or type(plugin_ids) is not tuple
        ):
            raise AuthorizationCeremonyUnavailable
        request = connection_type_id, invocation_id, caller_plugin_id, capability_name
        if any(type(value) is not str for value in (*request, *plugin_ids)):
            raise AuthorizationCeremonyUnavailable
        components = self._reader._components
        self._pending = None
        if not clock_eligible:
            self._retained = None
        checkpoint = (
            (components.mutation_parts(),)
            if clock_eligible and components.mutation_parts is not None
            and storage.transactions._scope is None
            else ()
        )
        revision = (
            None
            if components.mutation_revision is None
            else components.mutation_revision(storage._connection, storage.transactions)
        )
        key = None if revision is None else (request, plugin_ids, runtime_cursor, revision)
        retained = self._retained
        observed = None
        if checkpoint and retained is not None:
            observed, revision = admission(
                self._reader, storage, runtime_cursor, committed_change=True
            )
            key = request, plugin_ids, runtime_cursor, revision
        if key is not None and retained is not None and key == retained[0]:
            if observed is None:
                observed = admission(self._reader, storage, runtime_cursor)
            # Exact head equality also proves the independent exit's supplied
            # entry cursor. A mismatched cursor takes the full existing proof.
            if observed == retained[1].storage_observation and (
                cursor is None or cursor == observed.cursor
            ):
                facts = copy_facts(retained[1], observed)
                self._require(storage)
                _ISSUED_FACTS[id(facts)] = facts
                self._pending = key, ref(facts), retained[1]
                return observed, facts
        self._retained = None
        access = components.access(storage._connection)
        default_part = default_parts(connection_type_id, bind=access.bind, dialect=access.dialect)
        grants_part = permission_parts(
            caller_plugin_id, capability_name, bind=access.bind, dialect=access.dialect
        )
        clob_parameters = (
            ("resource_permission_caller_plugin_id", "resource_permission_capability_name")
            if access.dialect == "oracle" else ()
        )
        if self._selectors is None:
            options = self._options(None, runtime_cursor, plugin_ids)
            options["connection_type_id"] = connection_type_id
            # The ceremony's default locator already binds this parameter. The
            # staged native profiles bind it separately for their final query.
            initial_default = (
                default_part if access.dialect in ("mysql", "sqlserver")
                else (*default_part[:4], {})
            )
            observed, rows, events, graph, grouped, _ = self._reader._read(
                storage._connection, options,
                (
                    initial_default,
                    roots_parts(dialect=access.dialect),
                    binding_input_query_parts(bind=access.bind, dialect=access.dialect),
                    activation.query_parts(plugin_ids, bind=access.bind, dialect=access.dialect),
                    binding_resource_parts(invocation_id, bind=access.bind, dialect=access.dialect),
                    grants_part,
                    *checkpoint,
                    *((before_append_parts(invocation_id, None,
                        bind=access.bind, dialect=access.dialect),) if projection else ()),
                ),
                cursor=cursor, clob_parameters=clob_parameters,
            )
            ceremony = self._ceremony(observed, rows, events, graph, grouped, options, access)
            current = AuthorizationCurrentFacts.from_state(
                ceremony.authorization_id, ceremony.state
            )
            roots, binding = _roots(current)
            default = decode_default(grouped["resource"], connection_type_id)
            require_roots(grouped["resource"], roots, binding)
        else:
            selected_request, roots, binding = self._selectors
            if request != selected_request:
                raise AuthorizationCeremonyUnavailable
            options = self._options(roots.connection_id, runtime_cursor, plugin_ids)
            observed, rows, events, graph, grouped, _ = self._reader._read(
                storage._connection,
                options,
                (
                    current_input_query_parts(roots, bind=access.bind, dialect=access.dialect),
                    activation.query_parts(plugin_ids, bind=access.bind, dialect=access.dialect),
                    default_part,
                    resource_parts(
                        invocation_id, binding, bind=access.bind, dialect=access.dialect
                    ),
                    grants_part,
                    *checkpoint,
                    *((before_append_parts(invocation_id, binding,
                        bind=access.bind, dialect=access.dialect),) if projection else ()),
                ),
                cursor=cursor, clob_parameters=clob_parameters,
            )
            ceremony = self._ceremony(observed, rows, events, graph, grouped, options, access)
            current = AuthorizationCurrentFacts.from_state(
                ceremony.authorization_id, ceremony.state
            )
            default = decode_default(grouped["resource"], connection_type_id)
            if _roots(current) != (roots, binding):
                raise AuthorizationCeremonyUnavailable
        if default.connection_id != roots.connection_id or grouped["authority"] or grouped["seed"]:
            raise AuthorizationCeremonyUnavailable
        if checkpoint:
            revision = components.mutation_decode(grouped["committed"])
            key = request, plugin_ids, runtime_cursor, revision
        elif grouped["committed"]:
            raise AuthorizationCeremonyUnavailable
        inputs = decode_current_input_records(
            grouped["input"],
            roots=roots,
            event=components.event,
            dialect=access.dialect,
        )
        activations = activation.decode_records(
            grouped["activation"], plugin_ids=plugin_ids, dialect=access.dialect
        )
        invocation = decode_resource(
            grouped["resource"], invocation_id=invocation_id, event=components.event
        )
        projected = decode_before_append(
            grouped["projection"], invocation=invocation,
            invocation_id=invocation_id, binding_digest=binding,
        ) if projection else None
        if not projection and grouped["projection"]:
            raise AuthorizationCeremonyUnavailable
        permissions = decode_permissions(
            grouped["permission"], storage.permissions, caller_plugin_id, capability_name,
            dialect=access.dialect,
        )
        self._require(storage)
        from .permission_custody import writer_origin

        facts = ResourcePhaseFacts(
            observed,
            runtime_cursor,
            permissions,
            ceremony,
            current,
            inputs,
            activations,
            invocation,
            *request,
            (current, inputs, activations, default, invocation, permissions),
            _FACTORY,
            writer_origin(storage),
            projected,
        )
        _ISSUED_FACTS[id(facts)] = facts
        if key is not None:
            # Capture the validated backing before exposing it to a consumer.
            # Publication waits for successful exit, but must never copy a DTO
            # that application code could have mutated while the phase ran.
            self._decoder.clear()
            with suppress(UnretainedObservation):
                candidate = copy_facts(facts, observed)
                if retained_size((key, candidate)) <= MAX_RETAINED_BYTES:
                    self._pending = key, ref(facts), candidate
        return observed, facts

    def _ceremony(self, observed, rows, events, graph, grouped, options, access):
        # Derive the complete raw-field inventory from the query owner itself;
        # additions to that owner's decoder cannot silently miss this key.
        fields = self._reader._ceremony_parts(access, options)[2]
        columns = tuple(
            field.rpartition(" AS ")[2] if " AS " in field else field.removeprefix("k.")
            for field in fields
        )
        return self._decoder.decode(
            records=grouped["ceremony"],
            columns=columns,
            observation=observed,
            read=lambda: self._reader._ceremony(observed, rows, events, graph),
        )

    def close(self):
        self._closed = True
        self._decoder.clear()
        self._selectors = None
        self._retained = self._pending = None

    @staticmethod
    def _options(connection_id, runtime_cursor, plugin_ids):
        return dict(
            connection_id=connection_id,
            profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
            operation_id=None,
            runtime_cursor=runtime_cursor,
            plugin_ids=plugin_ids,
        )

    def accept_selectors(self, facts):
        """Publish only selectors after the host's phase completed successfully."""
        facts.require_issued()
        if (
            self._closed
            or self._thread != get_ident()
            or facts.storage_observation.history != self._reader._pins[2]
        ):
            raise AuthorizationCeremonyUnavailable
        request = (
            facts.connection_type_id,
            facts.invocation_id,
            facts.caller_plugin_id,
            facts.capability_name,
        )
        selected = request, *_roots(facts.current)
        if self._selectors is not None and self._selectors != selected:
            raise AuthorizationCeremonyUnavailable
        self._selectors = selected
        pending, self._pending = self._pending, None
        if pending is not None and pending[1]() is facts:
            # Publish only after the host's successful phase exit. The full
            # native entry replaces the raw-byte memo, sharing its 4MiB budget.
            self._decoder.clear()
            self._retained = pending[0], pending[2]

    def confirm(self, provider, facts, *, plugin_ids, cursor):
        """Read independently through the same captured provider, then retire it.

        This fixed adapter routine never yields a native session or invokes an
        application callback. Confirmation does not recursively confirm itself.
        """
        facts.require_issued()
        if self._closed or self._thread != get_ident():
            raise AuthorizationCeremonyUnavailable
        with provider.phase_session(readonly=True, expected_history=self._reader._pins[2]) as owner:
            if type(owner) is not DeferredStorageSession or owner._entered or owner._closed:
                raise AuthorizationCeremonyUnavailable
            session = owner._session
            self._require(session)
            owner._entered = True
            proof = session._idle_proof
            reader = ResourcePhaseReader(session, self._reader._components)
            reader._decoder = self._decoder
            reader._retained = self._retained
            reader.accept_selectors(facts)
            try:
                if proof is not None:
                    proof.begin_snapshot()
                with fixed_read_boundary(session, self._reader._components.dialect):
                    _, current = reader.acquire(
                        session,
                        connection_type_id=facts.connection_type_id,
                        invocation_id=facts.invocation_id,
                        caller_plugin_id=facts.caller_plugin_id,
                        capability_name=facts.capability_name,
                        plugin_ids=plugin_ids,
                        runtime_cursor=facts.runtime_cursor,
                        cursor=cursor,
                    )
                self._require(session)
                if owner._closed:
                    raise AuthorizationCeremonyUnavailable
                if proof is not None:
                    proof.settle_snapshot()
            except BaseException:
                if proof is not None:
                    proof.fail()
                raise
            finally:
                owner._entered = False
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            self.close()
            raise AuthorizationCeremonyUnavailable
        if current.frontier != facts.frontier:
            raise AuthorizationCeremonyUnavailable
        return current.storage_observation
