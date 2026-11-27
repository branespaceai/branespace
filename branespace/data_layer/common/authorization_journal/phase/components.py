"""Closed native participants for an OAuth refresh reader, without stored facts."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from weakref import WeakValueDictionary

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.transactions.fact_readers import clock_components
from branespace.data_layer.common.transactions.schema_current import installed_schema
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_ISSUED_COMPONENTS = WeakValueDictionary()


@dataclass(frozen=True, slots=True, weakref_slot=True)
class RefreshPhaseComponents:
    """Immutable adapter routines; no connection, snapshot or observed state."""

    dialect: str
    event: Callable
    storage_parts: Callable | None
    storage_decode: Callable
    namespace_pin: object = None
    storage_acquire: Callable | None = None
    mutation_revision: Callable | None = None
    mutation_parts: Callable | None = None
    mutation_decode: Callable | None = None
    mutation_witness: Callable | None = None
    mutation_require_witness: Callable | None = None

    def access(self, connection):
        require_components(self)
        return ProjectionAccess(connection, self.dialect, self.event)


def require_components(value):
    if type(value) is not RefreshPhaseComponents or _ISSUED_COMPONENTS.get(id(value)) is not value:
        raise AuthorizationCeremonyUnavailable


def fixed_resource_components(value):
    """Private fixed-reader composition; generic callback readers stay unchanged."""
    require_components(value)
    native = clock_components(value.dialect)
    result = replace(
        value,
        mutation_revision=None,
        mutation_parts=native.parts,
        mutation_decode=native.decode,
        mutation_witness=native.witness,
        mutation_require_witness=native.require_witness,
    )
    _ISSUED_COMPONENTS[id(result)] = result
    return result


def components(*, dialect, namespace_pin=None):
    """Capture the admitted native decoder and migration definitions once.

    Only this closed adapter factory selects native implementation modules.
    Each phase supplies its own owned connection to access(); none survives in
    these components and no database observation is acquired by this factory.
    """
    revision = change_parts = change_decode = None
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.runtime import history
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
        from branespace.data_layer.sqlite.transactions.change_tracking import (
            decode_revision as change_decode,
        )
        from branespace.data_layer.sqlite.transactions.change_tracking import (
            revision_query_parts as change_parts,
        )
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.runtime import history
        from branespace.data_layer.postgresql.substrate.events import _event as event
        from branespace.data_layer.postgresql.transactions.change_tracking import (
            decode_revision as change_decode,
        )
        from branespace.data_layer.postgresql.transactions.change_tracking import (
            revision_query_parts as change_parts,
        )
    elif dialect == "mysql":
        from branespace.data_layer.mysql.database.change_tracking import (
            readonly_revision as revision,
        )
        from branespace.data_layer.mysql.runtime import history
        from branespace.data_layer.mysql.substrate.events import _event as event
    elif dialect == "oracle":
        from branespace.data_layer.oracle.database.change_tracking import (
            readonly_revision as revision,
        )
        from branespace.data_layer.oracle.runtime import history
        from branespace.data_layer.oracle.substrate.events import _event as event
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.database.change_tracking import (
            readonly_revision as revision,
        )
        from branespace.data_layer.sqlserver.runtime import history
        from branespace.data_layer.sqlserver.substrate.events import _event as event
    else:
        raise AuthorizationCeremonyUnavailable
    parts = None if dialect == "oracle" else history.current_admission_query_parts
    decode = history.decode_current_admission_records
    migrations, manifest = installed_schema(dialect)
    decode = partial(decode, schema_manifest=manifest)
    if dialect != "sqlite":
        decode = partial(decode, migrations=migrations)
    if namespace_pin is not None:
        from branespace.data_layer.postgresql.database.connection import RefreshNamespacePin

        if dialect != "postgresql" or type(namespace_pin) is not RefreshNamespacePin:
            raise AuthorizationCeremonyUnavailable
        parts = partial(parts, namespace_pin=namespace_pin)
        decode = partial(decode, namespace_pin=namespace_pin)
    acquire = history.acquire_current_admission_records if dialect == "oracle" else None
    result = RefreshPhaseComponents(
        dialect, event, parts, decode, namespace_pin, acquire, revision, change_parts, change_decode
    )
    _ISSUED_COMPONENTS[id(result)] = result
    return result
