"""Fresh source and storage facts for one initial-authorization phase.

Canonical source, client choice, plugin activation and storage witnesses are
acquired together every time. Only pure input decoding may reuse byte-identical
fresh rows; callers still own policy, runtime, deadlines and the transition.
"""

from dataclasses import dataclass
from weakref import WeakValueDictionary

from branespace.data_layer.authorization_journal.phase import activation, queries
from branespace.data_layer.authorization_journal.phase.acquisition import (
    _cursor_parts,
    _input_frontier,
    _pins,
    _require_cursor,
)
from branespace.data_layer.authorization_journal.phase.components import require_components
from branespace.data_layer.authorization_journal.phase.source_confirmation import issue_confirmation
from branespace.data_layer.authorization_journal.source.input_query import current_input_query_parts
from branespace.data_layer.authorization_journal.source.inputs import (
    CurrentInputEvidenceUnavailable,
    InputRecordDecoder,
    InputRoots,
)
from branespace.data_layer.transactions.phase import require_observation
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_FACTORY = object()
_ISSUED_FACTS = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class SourcePhaseFacts:
    observation: object
    inputs: object
    activations: tuple
    frontier: tuple
    confirmation: object
    _factory: object

    def __post_init__(self):
        if self._factory is not _FACTORY:
            raise AuthorizationCeremonyUnavailable

    def require_issued(self):
        if _ISSUED_FACTS.get(id(self)) is not self:
            raise AuthorizationCeremonyUnavailable

    def same_dependencies(self, other):
        return (
            type(other) is SourcePhaseFacts
            and self.observation.history == other.observation.history
            and self.observation.revision == other.observation.revision
            and self.frontier == other.frontier
        )


class SourcePhaseReader:
    """An adapter-owned, callback-free acquisition with fresh source confirmation."""

    __slots__ = ("_pins", "_components", "_input_decoder")

    def __init__(self, session, components):
        require_components(components)
        self._pins, self._components = _pins(session), components
        self._input_decoder = InputRecordDecoder()

    def acquire(self, storage, *, plugin_ids, runtime_cursor, **selectors):
        roots = self._roots(storage, plugin_ids, runtime_cursor, selectors)
        return self._read(storage._connection, roots, plugin_ids, runtime_cursor)

    def _roots(self, storage, plugin_ids, runtime_cursor, selectors):
        if (
            _pins(storage) != self._pins
            or type(plugin_ids) is not tuple
            or type(runtime_cursor) is not ProfilePreparationChangeCursor
        ):
            raise AuthorizationCeremonyUnavailable
        storage._require_read_participants()
        return InputRoots(**selectors)

    def _read(self, connection, roots, plugin_ids, runtime_cursor, *, cursor=None):
        records = self._records(connection, roots, plugin_ids, runtime_cursor, cursor=cursor)
        return self._decode(records, roots, plugin_ids, runtime_cursor, cursor=cursor)

    def _records(self, connection, roots, plugin_ids, runtime_cursor, *, cursor=None, extra_parts=()):
        require_components(self._components)
        access = self._components.access(connection)
        storage_records = ()
        if self._components.storage_acquire is None:
            storage_parts = (
                self._components.storage_parts(
                    expected_history=self._pins[2], cursor=runtime_cursor
                ),
            )
        else:
            storage_parts = ()
            storage_records = tuple(
                self._components.storage_acquire(
                    read=lambda sql, parameters: access.read(
                        sql, parameters, queries.MAX_PHASE_ROWS
                    ),
                    expected_history=self._pins[2],
                    cursor=runtime_cursor,
                )
            )
        parts = (
            *storage_parts,
            current_input_query_parts(roots, bind=access.bind, dialect=self._components.dialect),
            activation.query_parts(plugin_ids, bind=access.bind, dialect=self._components.dialect),
            *extra_parts,
        )
        if cursor is not None and cursor != runtime_cursor:
            parts += (_cursor_parts(cursor, access),)
        records = storage_records + tuple(
            queries.acquire(parts, read=access.read, dialect=self._components.dialect)
        )
        if len(records) > queries.MAX_PHASE_ROWS:
            raise AuthorizationCeremonyUnavailable
        return records

    def _decode(self, records, roots, plugin_ids, runtime_cursor, *, cursor=None):
        if cursor is not None and cursor != runtime_cursor:
            _require_cursor(records, cursor, runtime_cursor)
        grouped = queries.split_records(
            tuple(row for row in records if row["record_role"] != "phase_cursor")
        )
        if any(grouped[name] for name in ("ceremony", "authority", "seed", "resource")):
            raise AuthorizationCeremonyUnavailable
        observation = self._components.storage_decode(
            grouped["storage"],
            expected_identity=self._pins[0],
            expected_revision=self._pins[1],
            expected_history=self._pins[2],
            cursor=runtime_cursor,
        )
        require_observation(
            observation, identity=self._pins[0], revision=self._pins[1], history=self._pins[2]
        )
        try:
            if type(self._input_decoder) is not InputRecordDecoder:
                raise AuthorizationCeremonyUnavailable
            inputs = InputRecordDecoder.decode(
                self._input_decoder,
                grouped["input"],
                roots=roots,
                event=self._components.event,
                dialect=self._components.dialect,
            )
        except CurrentInputEvidenceUnavailable:
            raise AuthorizationCeremonyUnavailable from None
        activations = activation.decode_records(
            grouped["activation"],
            plugin_ids=plugin_ids,
            dialect=self._components.dialect,
        )
        facts = SourcePhaseFacts(
            observation,
            inputs,
            activations,
            (_input_frontier(grouped["input"]), activations),
            issue_confirmation(self, roots, plugin_ids, runtime_cursor),
            _FACTORY,
        )
        _ISSUED_FACTS[id(facts)] = facts
        return observation, facts


_SOURCE_READER_DISPATCH = (SourcePhaseReader, tuple(vars(SourcePhaseReader).items()))
