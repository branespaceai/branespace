"""Issued source selectors confirmed on the exact selected storage owner."""

from _thread import RLock
from dataclasses import InitVar, dataclass, field
from functools import partial
from inspect import getattr_static
from types import MemberDescriptorType
from weakref import WeakValueDictionary

from branespace.data_layer.common.authorization_journal.phase.components import require_components
from branespace.data_layer.common.authorization_journal.source.inputs import (
    InputRecordDecoder,
    InputRoots,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_ISSUED = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class SourcePhaseConfirmation:
    """Capture exact coordinates and pure decoding, never a transport or authority.

    Confirmation always reacquires current rows. The shared decoder
    only avoids parsing identical full records again; it cannot release a prior
    observation, permission decision or query result in place of that read.
    """

    reader: InitVar[object]
    roots: InputRoots
    plugin_ids: tuple
    runtime_cursor: ProfilePreparationChangeCursor
    _pins: tuple = field(init=False, repr=False)
    _components: object = field(init=False, repr=False)
    _input_decoder: object = field(init=False, repr=False, compare=False)

    def __post_init__(self, reader):
        from .source_observation import SourcePhaseReader

        if (
            type(reader) is not SourcePhaseReader
            or type(self.roots) is not InputRoots
            or type(self.plugin_ids) is not tuple
            or any(type(value) is not str for value in self.plugin_ids)
            or type(self.runtime_cursor) is not ProfilePreparationChangeCursor
            or type(reader._input_decoder) is not InputRecordDecoder
        ):
            raise AuthorizationCeremonyUnavailable
        require_components(reader._components)
        object.__setattr__(self, "_pins", reader._pins)
        object.__setattr__(self, "_components", reader._components)
        object.__setattr__(self, "_input_decoder", reader._input_decoder)

    @property
    def namespace_pin(self):
        return self._components.namespace_pin

    @property
    def dialect(self):
        return self._components.dialect

    def require_issued(self):
        if _ISSUED.get(id(self)) is not self:
            raise AuthorizationCeremonyUnavailable
        require_components(self._components)

    def __call__(
        self, connection, *, dialect, expected_identity, expected_revision, expected_history, cursor
    ):
        from .source_observation import SourcePhaseReader

        self.require_issued()
        if (
            dialect != self.dialect
            or (expected_identity, expected_revision, expected_history) != self._pins
        ):
            raise AuthorizationCeremonyUnavailable
        reader = object.__new__(SourcePhaseReader)
        reader._pins, reader._components = self._pins, self._components
        reader._input_decoder = self._input_decoder
        return SourcePhaseReader._read(
            reader, connection, self.roots, self.plugin_ids, self.runtime_cursor, cursor=cursor
        )


def issue_confirmation(reader, roots, plugin_ids, runtime_cursor):
    request = SourcePhaseConfirmation(reader, roots, plugin_ids, runtime_cursor)
    _ISSUED[id(request)] = request
    return request


def confirmation_type(request):
    """Only these two fixed acquisitions can borrow the private native reader."""
    from .acquisition import RefreshPhaseConfirmation

    kind = type(request)
    if kind not in (RefreshPhaseConfirmation, SourcePhaseConfirmation):
        raise AuthorizationCeremonyUnavailable
    kind.require_issued(request)
    return kind


class ClosedSourceConfirmationReader:
    __slots__ = ("_reader",)

    def __init__(self, reader):
        self._reader = reader

    def observe_phase(self, request, *, cursor=None):
        if type(request) is not SourcePhaseConfirmation or request.namespace_pin is not None:
            raise AuthorizationCeremonyUnavailable
        request.require_issued()
        if request.dialect in ("oracle", "mysql", "sqlserver"):
            return self._reader.observe_oauth_confirmation(request, cursor=cursor)
        return self._reader.observe_phase(request, cursor=cursor)

    def close(self):
        self._reader.close()

    def writer_confirmation(self, source_reader, provider):
        """Offer the default adapter's fresh confirmation to its existing writer."""
        binding = _source_writer_confirmation(self, source_reader, provider)
        return (
            NotImplemented
            if binding is None
            else partial(
                _observe_source_writer_confirmation,
                binding,
            )
        )


def source_confirmation_reader(provider):
    reader = provider.preparation_reader()
    restrict = getattr(reader, "restrict_to_oauth_confirmation", None)
    if restrict is not None:
        restrict()
    return ClosedSourceConfirmationReader(reader)


_CONFIRMATION_DISPATCH = (
    ClosedSourceConfirmationReader,
    tuple(vars(ClosedSourceConfirmationReader).items()),
)
_REQUEST_DISPATCH = (SourcePhaseConfirmation, tuple(vars(SourcePhaseConfirmation).items()))


def _original_dispatch(value, captured):
    kind, members = captured
    return (
        type(value) is kind
        and getattr_static(kind, "__getattribute__") is object.__getattribute__
        and getattr_static(kind, "__getattr__", None) is None
        and all(
            getattr_static(value, name, None) is original
            for name, original in members
            if name not in ("__module__", "__doc__")
        )
    )


def _native_dispatch(dialect):
    # Each module captures its class before a caller can replace its dispatch.
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
            _OAUTH_SOURCE_CONFIRMATION_DISPATCH as captured,
        )
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.extensions.preparation_changes import (
            _OAUTH_SOURCE_CONFIRMATION_DISPATCH as captured,
        )
    elif dialect == "mysql":
        from branespace.data_layer.mysql.extensions.preparation_changes import (
            _OAUTH_SOURCE_CONFIRMATION_DISPATCH as captured,
        )
    elif dialect == "oracle":
        from branespace.data_layer.oracle.extensions.preparation_changes import (
            _OAUTH_SOURCE_CONFIRMATION_DISPATCH as captured,
        )
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.extensions.preparation_changes import (
            _OAUTH_SOURCE_CONFIRMATION_DISPATCH as captured,
        )
    else:
        return None
    return captured


def _source_writer_confirmation(confirmation, source_reader, provider):
    """Recognize default dispatch without evaluating a supplied descriptor."""
    from .source_observation import _SOURCE_READER_DISPATCH

    if (
        not _original_dispatch(confirmation, _CONFIRMATION_DISPATCH)
        or not _original_dispatch(source_reader, _SOURCE_READER_DISPATCH)
        or getattr_static(type(provider), "__getattribute__") is not object.__getattribute__
        or getattr_static(type(provider), "__getattr__", None) is not None
    ):
        return None
    try:
        require_components(source_reader._components)
    except AuthorizationCeremonyUnavailable:
        return None
    dialect = source_reader._components.dialect
    native = confirmation._reader
    captured = _native_dispatch(dialect)
    if captured is None or not _original_dispatch(native, captured):
        return None
    coordinates = [
        ("_expected_revision", "expected_revision"),
        ("_expected_history", "expected_history"),
    ]
    if dialect == "sqlite":
        coordinates.extend(
            (
                ("_path", "path"),
                ("_expected_identity", "expected_identity"),
                ("_connection_owner", "connection_owner"),
            )
        )
    else:
        coordinates.extend(
            (("_destination", "destination"), ("_expected_store_id", "expected_store_id"))
        )
        resource = (
            "resources"
            if dialect == "mysql"
            else ("connections" if dialect == "sqlserver" else "connection_owner")
        )
        coordinates.append(("_" + resource, resource))
    for native_field, name in coordinates:
        expected = getattr_static(provider, name, None)
        if type(expected) is not MemberDescriptorType or expected.__objclass__ is not type(
            provider
        ):
            return None
        expected = expected.__get__(provider, type(provider))
        if getattr_static(native, native_field, None) is not expected:
            return None
    if (
        type(getattr_static(native, "_lock", None)) is not RLock
        or type(getattr_static(native, "_closed", None)) is not bool
        or getattr_static(native, "_connection", None) is not None
        or dialect in ("mysql", "oracle", "sqlserver")
        and (
            getattr_static(native, "_oauth_confirmation_only", None) is not True
            or getattr_static(native, "_current_admission_only", None) is not False
        )
    ):
        return None
    return confirmation, source_reader, provider, native


def _observe_source_writer_confirmation(binding, storage, scope, request, *, cursor):
    """Fresh complete confirmation inside the already serialized writer.

    Decline substituted dispatch before reading. A failed query or decoder is
    a refusal, never permission to retry through the independent transport.
    The enclosing phase brackets this query with its native mutation witness.
    """
    from branespace.data_layer.common.transactions.phase import (
        StorageObservationPhase,
        require_observation,
    )

    from .acquisition import _pins

    confirmation, source_reader, provider, native = binding
    current = _source_writer_confirmation(confirmation, source_reader, provider)
    if (
        current is None
        or any(a is not b for a, b in zip(current, binding, strict=True))
        or not _original_dispatch(request, _REQUEST_DISPATCH)
    ):
        return NotImplemented
    if (
        request.namespace_pin is not None
        or request._components is not source_reader._components
        or request._input_decoder is not source_reader._input_decoder
    ):
        return NotImplemented
    try:
        with native._lock:
            request.require_issued()
            phase = storage.transactions._storage_phase
            if (
                native._closed
                or type(phase) is not StorageObservationPhase
                or scope is None
                or phase.session is not storage
                or phase.scope is not scope
                or storage.transactions._scope is not scope
                or storage.transactions._connection is not storage._connection
                or request._pins != _pins(storage)
                or request._pins != source_reader._pins
                or cursor != phase.observation.cursor
            ):
                raise AuthorizationCeremonyUnavailable
            phase.require_scope(scope)
            identity, revision, history = request._pins
            require_observation(
                phase.observation, identity=identity, revision=revision, history=history
            )
            file_identity = None
            if request.dialect == "sqlite":
                from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
                    _database_identity,
                    _read_parameters,
                )

                path, file_identity = _read_parameters(native._path, cursor, 512, True)
                if native._identity is not None and native._identity != (path, file_identity):
                    raise AuthorizationCeremonyUnavailable
            elif request.dialect in ("mysql", "oracle", "sqlserver"):
                native._used = True
            observation, facts = SourcePhaseConfirmation.__call__(
                request,
                storage._connection,
                dialect=request.dialect,
                expected_identity=identity,
                expected_revision=revision,
                expected_history=history,
                cursor=cursor,
            )
            require_observation(observation, identity=identity, revision=revision, history=history)
            if observation.cursor.sequence < cursor.sequence or native._closed:
                raise AuthorizationCeremonyUnavailable
            if file_identity is not None:
                if _database_identity(path) != file_identity:
                    raise AuthorizationCeremonyUnavailable
                native._identity = path, file_identity
            return facts
    except Exception:
        raise ProfilePreparationChangesUnavailable(
            "profile_preparation_changes_unavailable"
        ) from None
