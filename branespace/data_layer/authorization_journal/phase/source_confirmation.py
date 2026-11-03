"""Issued source selectors on a private, fixed OAuth confirmation transport."""

from dataclasses import InitVar, dataclass, field
from weakref import WeakValueDictionary

from branespace.data_layer.authorization_journal.phase.components import require_components
from branespace.data_layer.authorization_journal.source.inputs import InputRecordDecoder, InputRoots
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_ISSUED = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class SourcePhaseConfirmation:
    """Capture exact coordinates and pure decoding, never a transport or authority.

    Confirmation always acquires current rows independently. The shared decoder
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


def source_confirmation_reader(provider):
    reader = provider.preparation_reader()
    restrict = getattr(reader, "restrict_to_oauth_confirmation", None)
    if restrict is not None:
        restrict()
    return ClosedSourceConfirmationReader(reader)
