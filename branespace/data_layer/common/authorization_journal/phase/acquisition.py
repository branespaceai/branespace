"""Closed, bounded OAuth refresh acquisitions and independent exit observations.

Only immutable selector coordinates survive a phase. Every invocation reads and
validates current canonical witnesses again, on the caller's exact transport.
No vault access, network effect, policy decision or automatic retry occurs here.
"""

from dataclasses import InitVar, dataclass, field
from types import MappingProxyType
from weakref import WeakValueDictionary

from branespace.data_layer.common.authorization_journal.ceremony.acquisition import (
    current as ceremony,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    custody_id,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.common.authorization_journal.phase import (
    activation,
    queries,
    receipts,
    seed,
)
from branespace.data_layer.common.authorization_journal.phase.authority import (
    current_authority_query_parts,
    decode_current_authority_records,
)
from branespace.data_layer.common.authorization_journal.phase.components import require_components
from branespace.data_layer.common.authorization_journal.phase.facts import CeremonyPhaseFacts
from branespace.data_layer.common.authorization_journal.resource.current_query import (
    current_idle_query_parts,
    decode_current_idle_records,
)
from branespace.data_layer.common.authorization_journal.source.input_query import (
    INPUT_COLUMNS,
    ROLE_ALIASES,
    current_input_query_parts,
)
from branespace.data_layer.common.authorization_journal.source.inputs import (
    InputRoots,
    decode_current_input_records,
)
from branespace.data_layer.common.transactions.admission import require_physical_schema
from branespace.data_layer.common.transactions.phase import require_observation
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.connections.oauth._authorization.refresh import (
    maintenance_scope,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    identity,
)


@dataclass(frozen=True, slots=True)
class RefreshPhaseFrontier:
    storage_observation: object
    dependency_state: tuple

    def same_dependencies(self, other):
        return (
            type(other) is RefreshPhaseFrontier
            and self.storage_observation.history == other.storage_observation.history
            and self.storage_observation.revision == other.storage_observation.revision
            and self.dependency_state == other.dependency_state
        )


@dataclass(frozen=True, slots=True)
class RefreshPhaseFacts:
    ceremony: CeremonyPhaseFacts
    inputs: object
    activations: tuple
    source_reference: object
    scope: object
    idle: object
    frontier: RefreshPhaseFrontier
    confirmation: object
    receipt: Event | None = None


@dataclass(frozen=True, slots=True)
class _Roots:
    inputs: InputRoots
    source_reference: object
    scope: object
    binding_digest: str


def _pins(session):
    revision, history = session._expected_revision, session._expected_history
    expected = getattr(session, "_expected_identity", None)
    if expected is None:
        expected = (
            revision.identity
            if revision is not None
            else (history.identity if history is not None else None)
        )
    if type(expected) is not CoreStoreIdentity:
        raise AuthorizationCeremonyUnavailable
    return expected, revision, history


def _binding_approval(state):
    binding = state.publications[2]
    if binding is None:
        raise AuthorizationCeremonyUnavailable
    approvals = tuple(
        item
        for item in state.approvals.values()
        if item.digest == binding["ceremony_approval_digest"]
    )
    if len(approvals) != 1:
        raise AuthorizationCeremonyUnavailable
    return binding, approvals[0]


def _root_coordinates(state, selections):
    binding, approval = _binding_approval(state)
    parents = approval.payload["parents"]
    selection = selections.get(parents["registration_selection_id"])
    if selection is None or selection.digest != parents["registration_selection_digest"]:
        raise AuthorizationCeremonyUnavailable
    value = selection.payload
    if value["consumer_class"] == "typed_capability":
        source = {
            "consumer_class": "typed_capability",
            "source_id": value["consumer_binding"]["provider_id"],
            "source_revision": None,
        }
    else:
        source = dict(value["consumer_binding"]["remote_source_binding"])
        if source["origin_class"] not in ("custom_brane", "plugin_facet"):
            raise AuthorizationCeremonyUnavailable
        source["consumer_class"] = "remote_mcp"
    return _Roots(
        InputRoots(
            parents["connection_id"],
            value["registration_id"],
            value["selection_id"],
            source["source_id"] if source.get("origin_class") == "custom_brane" else None,
        ),
        MappingProxyType(source),
        maintenance_scope(binding=binding, approval=approval),
        state.publications[3]["binding_digest"],
    )


def _input_frontier(records):
    """Canonical coordinates of all selected input heads, including ABA changes."""
    heads = []
    for row in records:
        role = row["record_role"]
        if "sequence" in INPUT_COLUMNS[role] and "id" in INPUT_COLUMNS[role]:
            prefix = ROLE_ALIASES[role]
            heads.append((role, row[prefix + "_id"], row[prefix + "_sequence"]))
    return tuple(sorted(heads))


def _cursor_parts(cursor, access):
    return (
        (),
        (
            "SELECT 'phase_cursor',id,0 FROM events WHERE sequence="
            + access.bind("phase_cursor_sequence"),
        ),
        tuple(
            "pc." + key + " AS phase_cursor_" + key
            for key in ("id", "sequence", "event_type", "source")
        ),
        ("LEFT JOIN events pc ON k.record_role='phase_cursor' AND pc.id=k.record_key",),
        {"phase_cursor_sequence": cursor.sequence},
    )


def _require_cursor(records, cursor, runtime_cursor):
    rows = tuple(row for row in records if row["record_role"] == "phase_cursor")
    if (
        (cursor.store_id, cursor.history_id) != (runtime_cursor.store_id, runtime_cursor.history_id)
        or cursor.sequence < runtime_cursor.sequence
        or len(rows) != 1
        or tuple(
            rows[0]["phase_cursor_" + name] for name in ("sequence", "id", "event_type", "source")
        )
        != (cursor.sequence, cursor.event_id, cursor.event_type, cursor.event_source)
    ):
        raise AuthorizationCeremonyUnavailable


def _frontier(observation, facts, input_records, activations, authority, idle):
    state = facts.state
    head = (
        facts.authorization_id,
        state.previous_event.id,
        state.previous_event.sequence,
        state.lease,
        state.lifecycle,
        state.publications[2],
        state.publications[3],
        state.publications[5],
        state.publications[6],
    )
    granted = (
        None
        if authority is None
        else (
            authority.grant_event.id,
            authority.grant_event.sequence,
            authority.binding_digest,
            authority.absent_subjects,
        )
    )
    return RefreshPhaseFrontier(
        observation,
        (
            head,
            _input_frontier(input_records),
            activations,
            granted,
            None if idle is None else idle.frontier,
        ),
    )


_ISSUED_CONFIRMATIONS = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class RefreshPhaseConfirmation:
    """Exact adapter confirmation coordinates; no observed permission result."""

    reader: InitVar[object]
    options: object
    new_subjects: object
    _pins: tuple = field(init=False, repr=False)
    _components: object = field(init=False, repr=False)
    _roots: object = field(init=False, repr=False)

    def __post_init__(self, reader):
        if type(reader) is not RefreshPhaseReader or type(self.options) is not dict:
            raise AuthorizationCeremonyUnavailable
        require_components(reader._components)
        # Capture coordinates, never the live reader or its executable instance
        # state. Later selector changes cannot alter an issued confirmation.
        object.__setattr__(self, "_pins", reader._pins)
        object.__setattr__(self, "_components", reader._components)
        object.__setattr__(self, "_roots", reader._roots if self.options.get("live") else None)
        object.__setattr__(self, "options", MappingProxyType(dict(self.options)))

    @property
    def namespace_pin(self):
        return self._components.namespace_pin

    @property
    def dialect(self):
        return self._components.dialect

    def __call__(
        self, connection, *, dialect, expected_identity, expected_revision, expected_history, cursor
    ):
        self.require_issued()
        if (
            dialect != self.dialect
            or (expected_identity, expected_revision, expected_history) != self._pins
        ):
            raise AuthorizationCeremonyUnavailable
        reader = object.__new__(RefreshPhaseReader)
        reader._pins, reader._components, reader._roots = self._pins, self._components, self._roots
        reader._coordinate, reader._planned = None, self.new_subjects
        observed, result = RefreshPhaseReader._full(
            reader, connection, self.options, cursor=cursor, new_subjects=self.new_subjects
        )
        return observed, result.frontier

    def require_issued(self):
        if _ISSUED_CONFIRMATIONS.get(id(self)) is not self:
            raise AuthorizationCeremonyUnavailable
        require_components(self._components)


class ClosedRefreshConfirmationReader:
    """Expose only the fixed confirmation request and transport disposal."""

    __slots__ = ("_reader", "_namespace_pin")

    def __init__(self, reader, *, namespace_pin=None):
        self._reader, self._namespace_pin = reader, namespace_pin

    def observe_phase(self, request, *, cursor=None):
        if (
            type(request) is not RefreshPhaseConfirmation
            or request.namespace_pin != self._namespace_pin
        ):
            raise AuthorizationCeremonyUnavailable
        request.require_issued()
        if request.dialect in ("oracle", "mysql", "sqlserver"):
            return self._reader.observe_oauth_confirmation(request, cursor=cursor)
        return self._reader.observe_phase(request, cursor=cursor)

    def close(self):
        self._reader.close()


class RefreshPhaseReader:
    """A reader retains only captured storage pins and immutable query roots."""

    __slots__ = ("_pins", "_components", "_coordinate", "_roots", "_planned")

    def __init__(self, session, components):
        require_components(components)
        self._pins, self._components = _pins(session), components
        self._coordinate = self._roots = self._planned = None

    def acquire(
        self,
        storage,
        *,
        connection_id,
        profile_id,
        operation_id=None,
        plugin_ids=(),
        live=True,
        planned_operation_id=None,
        planned_effect_id=None,
        fresh_after_epoch_ms=None,
        runtime_cursor=None,
        _receipt=None,
    ):
        if (
            _pins(storage) != self._pins
            or type(live) is not bool
            or type(plugin_ids) is not tuple
            or _receipt is not None
            and type(_receipt) is not Event
        ):
            raise AuthorizationCeremonyUnavailable
        storage._require_read_participants()
        coordinate = (connection_id, profile_id)
        if self._coordinate is not None and self._coordinate != coordinate:
            raise AuthorizationCeremonyUnavailable
        self._coordinate = coordinate
        if operation_id is not None:
            identity(operation_id)
        if (planned_operation_id is None) != (planned_effect_id is None):
            raise AuthorizationCeremonyUnavailable
        if planned_operation_id is not None:
            identity(planned_operation_id)
            identity(planned_effect_id)
        if fresh_after_epoch_ms is not None and (
            type(fresh_after_epoch_ms) is not int or fresh_after_epoch_ms < 0
        ):
            raise AuthorizationCeremonyUnavailable
        if (
            runtime_cursor is not None
            and type(runtime_cursor) is not ProfilePreparationChangeCursor
        ):
            raise AuthorizationCeremonyUnavailable
        options = dict(
            connection_id=connection_id,
            profile_id=profile_id,
            operation_id=operation_id,
            plugin_ids=plugin_ids,
            live=live,
            planned_operation_id=planned_operation_id,
            planned_effect_id=planned_effect_id,
            runtime_cursor=runtime_cursor,
            receipt=_receipt,
        )
        if live and self._roots is None:
            observed, initial, records = self._seed(storage._connection, options)
            if fresh_after_epoch_ms is not None and self._is_fresh(
                initial.state, fresh_after_epoch_ms
            ):
                return observed, self._facts(
                    observed, initial, (), None, (), None, dict(options, live=False)
                )
            self._roots = _root_coordinates(
                initial.state, seed.decode_records(records, event=self._components.event)
            )
            if planned_operation_id is not None:
                self._planned = (
                    planned_operation_id,
                    planned_effect_id,
                    custody_id(
                        initial.authorization_id,
                        initial.state.publications[2]["generation"],
                        "credential",
                        initial.state.lease.generation + 1,
                    ),
                )
        return self._full(storage._connection, options)

    @staticmethod
    def _is_fresh(state, after):
        pointer = state.publications[3]
        if pointer is None:
            return False
        selected = tuple(
            value
            for value in state.publications[0].values()
            if value.digest == pointer["validation_fact_digest"]
        )
        if len(selected) != 1:
            raise AuthorizationCeremonyUnavailable
        validation = selected[0]
        return validation.payload["candidate_metadata"]["expires_at_epoch_ms"] > after

    def _ceremony_parts(self, access, options):
        if "connection_type_id" in options:
            from branespace.data_layer.common.authorization_journal.resource.observation_queries import (
                ceremony_parts,
            )

            return ceremony_parts(
                options["connection_type_id"],
                profile_id=options["profile_id"],
                bind=access.bind,
                dialect=self._components.dialect,
            )
        return ceremony.current_query_parts(
            operation_id=options["operation_id"],
            connection_id=options["connection_id"],
            profile_id=options["profile_id"],
            bind=access.bind,
            dialect=self._components.dialect,
        )

    def _read(
        self, connection, options, extra_parts, *, cursor=None, clob_parameters=(), closure=None
    ):
        access = self._components.access(connection)
        part = self._ceremony_parts(access, options) if closure is None else closure.guard.part
        # Keep the original published runtime generation fence at every gate.
        # The independent exit also checks its newer entry coordinate exactly.
        runtime_cursor = options["runtime_cursor"] or cursor
        checkpoint = ()
        if cursor is not None and cursor != runtime_cursor:
            checkpoint = (_cursor_parts(cursor, access),)
        first_part = part
        ceremony_records = None
        if closure is None and self._components.dialect in ("mysql", "oracle", "sqlserver"):
            from branespace.data_layer.common.authorization_journal.ceremony.acquisition.actor_witnesses import (
                acquire_actor_witnesses,
            )
            from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
                acquire_current,
                phase_roots_part,
                resource_roots_part,
            )

            # Bind finite locators once. Expanding the ceremony dependency DAG
            # beneath every other owner overwhelms these native query planners.
            ceremony_records = (
                acquire_actor_witnesses(
                    part,
                    read=access.read,
                    event=self._components.event,
                    bind=access.bind,
                    dialect="oracle",
                )
                if self._components.dialect == "oracle"
                else acquire_current(
                    part, read=access.read, bind=access.bind, dialect=self._components.dialect
                )
            )
            roots = resource_roots_part if "connection_type_id" in options else phase_roots_part
            first_part = roots(ceremony_records, access.bind, dialect=self._components.dialect)
        # Staged roots supply locators for other owners, never evidence of their own.
        # With no consumer, read storage admission alone and keep the staged rows below.
        parts = (*extra_parts, *checkpoint)
        if ceremony_records is None or parts:
            parts = (first_part, *parts)
        records = queries.acquire_admitted(
            self._components,
            history=self._pins[2],
            cursor=runtime_cursor,
            parts=parts,
            read=lambda sql, parameters, maximum: access.read(
                sql, parameters, maximum, clob_parameters=clob_parameters
            ),
        )
        if len(records) > queries.MAX_PHASE_ROWS:
            raise AuthorizationCeremonyUnavailable
        if checkpoint:
            _require_cursor(records, cursor, runtime_cursor)
        grouped = queries.split_records(
            tuple(row for row in records if row["record_role"] != "phase_cursor")
        )
        if ceremony_records is not None:
            if grouped["ceremony"]:
                raise AuthorizationCeremonyUnavailable
            grouped["ceremony"] = ceremony_records
            records = tuple(row for name, values in grouped.items() for row in values) + tuple(
                row for row in records if row["record_role"] == "phase_cursor"
            )
            if len(records) > queries.MAX_PHASE_ROWS:
                raise AuthorizationCeremonyUnavailable
        observation = self._components.storage_decode(
            grouped["storage"],
            expected_identity=self._pins[0],
            expected_revision=self._pins[1],
            expected_history=self._pins[2],
            cursor=runtime_cursor,
        )
        require_physical_schema(connection, observation)
        require_observation(
            observation, identity=self._pins[0], revision=self._pins[1], history=self._pins[2]
        )
        if closure is not None:
            from branespace.data_layer.common.authorization_journal.ceremony.acquisition.reuse import (
                guard_records,
            )

            if grouped["ceremony"] or not guard_records(
                closure.guard, grouped["guard"], prefix="guard_"
            ):
                raise _ClosureChanged
            grouped["guard"] = ()
            return observation, closure.rows, closure.events, closure.graph, grouped, records
        if grouped["guard"]:
            raise AuthorizationCeremonyUnavailable
        parameters = part[4]
        if "connection_type_id" in options:
            from branespace.data_layer.common.authorization_journal.resource.observation_queries import (
                decode_default,
            )

            selected = decode_default(grouped["resource"], options["connection_type_id"])
            parameters = parameters | {"connection_id": selected.connection_id}
        rows, events, graph = ceremony.decode_current_records(
            grouped["ceremony"],
            event=self._components.event,
            parameters=parameters,
        )
        return observation, rows, events, graph, grouped, records

    def _ceremony(self, observation, rows, events, graph, authority=None, inputs=None, idle=None):
        facts = CeremonyPhaseFacts.from_records(
            storage_observation=observation,
            rows=rows,
            events=events,
            graph_facts=graph,
            authority=authority,
            inputs=inputs,
            idle=idle,
        )

        # Validate with supplied facts only. The journal will bind this state to
        # the actual phase before serving it; this call cannot perform I/O.
        def denied(*args, **kwargs):
            raise AuthorizationCeremonyUnavailable

        CurrentCeremonyGraph(
            None, read=denied, bind=denied, dialect=self._components.dialect
        ).validate(facts.state, facts=graph)
        return facts

    def _seed(self, connection, options):
        observed, rows, events, graph, _, records = self._read(
            connection,
            options,
            (seed.query_parts(dialect=self._components.dialect),),
        )
        return observed, self._ceremony(observed, rows, events, graph), records

    def _full(self, connection, options, *, cursor=None, new_subjects=None):
        access = self._components.access(connection)
        roots, extra = self._roots, []
        if options["live"]:
            if roots is None:
                raise AuthorizationCeremonyUnavailable
            if new_subjects is None:
                new_subjects = self._planned_subjects(options)
            extra = [
                current_input_query_parts(
                    roots.inputs, bind=access.bind, dialect=self._components.dialect
                ),
                activation.query_parts(
                    options["plugin_ids"], bind=access.bind, dialect=self._components.dialect
                ),
                current_authority_query_parts(
                    authority=roots.scope,
                    binding_digest=roots.binding_digest,
                    new_subjects=new_subjects,
                    bind=access.bind,
                    dialect=self._components.dialect,
                ),
                *current_idle_query_parts(
                    roots.binding_digest, bind=access.bind, dialect=self._components.dialect
                ),
            ]
        receipt = options.get("receipt")
        if receipt is not None:
            extra.append(receipts.query_parts(receipt, bind=access.bind, dialect=access.dialect))
        observed, rows, events, graph, grouped, _ = self._read(
            connection, options, extra, cursor=cursor
        )
        inputs = authority = idle = None
        activations = ()
        acknowledged = (
            None
            if receipt is None
            else receipts.decode(
                grouped["receipt"],
                receipt,
                event=self._components.event,
            )
        )
        if receipt is None and grouped["receipt"]:
            raise AuthorizationCeremonyUnavailable
        if options["live"]:
            authority = decode_current_authority_records(
                grouped["authority"],
                authority=roots.scope,
                binding_digest=roots.binding_digest,
                new_subjects=new_subjects,
                event=self._components.event,
                dialect=self._components.dialect,
            )
            inputs = decode_current_input_records(
                grouped["input"],
                roots=roots.inputs,
                event=self._components.event,
                dialect=self._components.dialect,
            )
            activations = activation.decode_records(
                grouped["activation"],
                plugin_ids=options["plugin_ids"],
                dialect=self._components.dialect,
            )
            idle = decode_current_idle_records(
                grouped["resource"],
                binding_digest=roots.binding_digest,
                event=self._components.event,
                dialect=self._components.dialect,
            )
        facts = self._ceremony(observed, rows, events, graph, authority, inputs, idle)
        if options["live"]:
            # A cold seed discovers selectors only. Reconstruct every retained
            # coordinate from this complete query's canonical state and selected
            # publication, so a changed seed cannot contribute a fact from an
            # earlier visibility cut. The same guard covers warm acquisitions.
            current_roots = _root_coordinates(
                facts.state, {inputs.selection.payload["selection_id"]: inputs.selection}
            )
            if current_roots != roots:
                raise AuthorizationCeremonyUnavailable
            # Prospective custody also depended on the seed's lease generation.
            # A concurrent refresh may preserve binding/source but advance that
            # generation; an absence proof for the older identity is insufficient.
            if new_subjects and new_subjects != (
                options["planned_operation_id"],
                options["planned_effect_id"],
                custody_id(
                    facts.authorization_id,
                    facts.state.publications[2]["generation"],
                    "credential",
                    facts.state.lease.generation + 1,
                ),
            ):
                raise AuthorizationCeremonyUnavailable
        return observed, self._facts(
            observed,
            facts,
            grouped["input"],
            inputs,
            activations,
            authority,
            options,
            new_subjects=new_subjects,
            idle=idle,
            receipt=acknowledged,
        )

    def _planned_subjects(self, options):
        if options["planned_operation_id"] is None:
            return ()
        # Lease generation must come from this phase's seed, never a replay or
        # guessed counter. The first reservation freezes only this coordinate.
        if self._planned is None or self._planned[:2] != (
            options["planned_operation_id"],
            options["planned_effect_id"],
        ):
            raise AuthorizationCeremonyUnavailable
        return self._planned

    def _facts(
        self,
        observation,
        ceremony_facts,
        input_records,
        inputs,
        activations,
        authority,
        options,
        *,
        new_subjects=None,
        idle=None,
        receipt=None,
    ):
        frontier = _frontier(
            observation, ceremony_facts, input_records, activations, authority, idle
        )
        roots = self._roots if options["live"] else None
        confirmation = RefreshPhaseConfirmation(self, dict(options), new_subjects)
        _ISSUED_CONFIRMATIONS[id(confirmation)] = confirmation

        return RefreshPhaseFacts(
            ceremony_facts,
            inputs,
            activations,
            None if roots is None else roots.source_reference,
            None if roots is None else roots.scope,
            idle,
            frontier,
            confirmation,
            receipt,
        )


class _ClosureChanged(Exception):
    """Internal fresh-row disagreement; reacquire ordinary canonical facts."""
