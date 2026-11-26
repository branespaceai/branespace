"""Two fixed native fact acquisitions and their selected-session lifetime."""

from contextlib import nullcontext
from dataclasses import dataclass
from functools import lru_cache, partial
from importlib import import_module
from threading import get_ident

from branespace.data_layer.agent_custody.turns.private_owner import (
    read_owned_records as read_owned_records,
)
from branespace.data_layer.transactions import ImplementationBindings
from branespace.data_layer.transactions.admission import (
    closed_fact_session,
    require_physical_schema,
)
from branespace.data_layer.transactions.fact_retention import GRANT_KEYS, FactNamespace
from branespace.data_layer.transactions.query_parts import (
    _authority_rename,
    _authority_settings_decode,
    _authority_settings_parts,
    admitted_records,
    cursor_records,
    statement,
)
from branespace.data_layer.transactions.schema_current import installed_schema
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

MAX_FACT_ROWS = 4096
_DIALECTS = ("sqlite", "postgresql", "mysql", "oracle", "sqlserver")
_ORACLE_LOB_SELECTORS = (
    "usage_requested",
    "operation_source_authority_id",
    "operation_source_corpus_id",
    "operation_source_plugin_id",
    "planning_promoted_source_authority_id",
    "planning_promoted_source_corpus_id",
    "planning_promoted_source_plugin_id",
    "planning_promoted_provider_id",
    "planning_promoted_provider_plugin_id",
    *("operation_grant_" + name for name in GRANT_KEYS),
    *("retention_grant_" + name for name in GRANT_KEYS),
)


class FactRowsExceeded(ValueError):
    """A complete bounded acquisition cannot represent all returned evidence."""


@dataclass(frozen=True, slots=True)
class _FixedReadEntry:
    """One native entry already checked by a private callback-free read owner."""

    transactions: object
    components: object
    witness: object
    initial: object

    def for_phase(self, transactions, components, *, callback):
        if self.transactions is not transactions or self.components is not components:
            raise TransactionScopeError("Fixed read entry belongs to another native owner.")
        # A supplied reuse function remains a callback boundary; only the
        # adjacent fixed miss path may borrow the entry native check.
        return self.witness, self.initial if callback is None else None


class FactComponents:
    def __init__(self, dialect):
        if dialect not in _DIALECTS:
            raise ValueError("Fact acquisition adapter is unavailable.")
        self.dialect = dialect
        # These are fixed bundled adapter components, not runtime plugin imports.
        # Keep imports lazy so selecting SQLite does not import optional drivers.
        if dialect == "sqlite":
            from branespace.data_layer.sqlite.extensions.plugin_settings import store as settings
            from branespace.data_layer.sqlite.extensions.plugins import store as plugins
            from branespace.data_layer.sqlite.governance.permissions import fact_revisions as heads
            from branespace.data_layer.sqlite.governance.permissions import scoped_store as grants
            from branespace.data_layer.sqlite.runtime import history
            from branespace.data_layer.sqlite.substrate.events import (
                profile_preparation_changes as changes,
            )
            from branespace.data_layer.sqlite.substrate.identity import current as identity

            statements = None
        elif dialect == "postgresql":
            from branespace.data_layer.postgresql.extensions import plugins, settings
            from branespace.data_layer.postgresql.extensions import preparation_changes as changes
            from branespace.data_layer.postgresql.governance.identity import current as identity
            from branespace.data_layer.postgresql.governance.permissions import (
                fact_revisions as heads,
            )
            from branespace.data_layer.postgresql.governance.permissions import scoped as grants
            from branespace.data_layer.postgresql.runtime import history

            statements = None
        elif dialect == "mysql":
            from branespace.data_layer.mysql.database import statements
            from branespace.data_layer.mysql.extensions import plugins, settings
            from branespace.data_layer.mysql.extensions import preparation_changes as changes
            from branespace.data_layer.mysql.governance.identity import current as identity
            from branespace.data_layer.mysql.governance.permissions import fact_revisions as heads
            from branespace.data_layer.mysql.governance.permissions import scoped as grants
            from branespace.data_layer.mysql.runtime import history

        elif dialect == "oracle":
            from branespace.data_layer.oracle.database import statements
            from branespace.data_layer.oracle.extensions import plugins, settings
            from branespace.data_layer.oracle.extensions import preparation_changes as changes
            from branespace.data_layer.oracle.governance.identity import current as identity
            from branespace.data_layer.oracle.governance.permissions import fact_revisions as heads
            from branespace.data_layer.oracle.governance.permissions import scoped as grants
            from branespace.data_layer.oracle.runtime import history

        else:
            from branespace.data_layer.sqlserver.database import statements
            from branespace.data_layer.sqlserver.extensions import plugins, settings
            from branespace.data_layer.sqlserver.extensions import preparation_changes as changes
            from branespace.data_layer.sqlserver.governance.identity import current as identity
            from branespace.data_layer.sqlserver.governance.permissions import (
                fact_revisions as heads,
            )
            from branespace.data_layer.sqlserver.governance.permissions import scoped as grants
            from branespace.data_layer.sqlserver.runtime import history

        migrations, self.manifest = installed_schema(dialect)
        options = {"schema_manifest": self.manifest}
        if dialect != "sqlite":
            options["migrations"] = migrations
        self.storage_parts = None if dialect == "oracle" else history.current_admission_query_parts
        self.storage_acquire = (
            history.acquire_current_admission_records if dialect == "oracle" else None
        )
        self.storage_decode = partial(history.decode_current_admission_records, **options)
        self.identity_parts = identity.current_identity_query_parts
        self.identity_decode = identity.decode_current_identity_records
        self.head_parts = heads.fact_revision_query_parts
        # Native grant extraction is resolved only for an ordinary grant read.
        self.grants = grants
        prefix = {
            "sqlite": "SQLite",
            "postgresql": "PostgreSQL",
            "mysql": "MySQL",
            "oracle": "Oracle",
            "sqlserver": "SQLServer",
        }[dialect]
        self.pair_readers = (
            getattr(changes, prefix + "ProfilePreparationSessionReader"),
            getattr(grants, prefix + "ScopedPermissionGrantStore"),
            getattr(settings, prefix + "PluginSettingsStore"),
        )
        self.preparation_read = self.pair_readers[0].read
        self.statements = statements
        self.clock = clock_components(dialect)
        self._clock_program = (
            self.clock,
            self.read.__func__,
            None if statements is None else statements.rows,
            statement,
            cursor_records,
        )
        from branespace.data_layer.authorization_journal.resource import permissions
        from branespace.data_layer.transactions import admission, query_parts
        from branespace.data_layer.transactions.canonical_commands import (
            capture_command_implementations,
        )

        self._reader_bindings = ImplementationBindings(
            binding
            for module in (
                history,
                identity,
                heads,
                grants,
                plugins,
                settings,
                changes,
                query_parts,
                admission,
                permissions,
                *((statements,) if statements else ()),
            )
            for binding in capture_command_implementations(vars(module))
        )
        self._reader_fields = tuple(vars(self).items())

    def read(self, connection, sql, parameters):
        if self.statements is not None:
            options = {}
            if self.dialect == "oracle":
                options["clob_parameters"] = tuple(
                    name
                    for name in parameters
                    if (
                        name in _ORACLE_LOB_SELECTORS
                        or name.startswith("authority_grant_")
                        and any(name.endswith("_grant_" + key) for key in GRANT_KEYS)
                    )
                    if isinstance(parameters.get(name), str)
                    and len(parameters[name].encode("utf-8")) > 4000
                )
            result = self.statements.rows(connection, sql, parameters, **options)
        else:
            cursor = connection.execute(sql, parameters)
            try:
                result = cursor_records(cursor, MAX_FACT_ROWS + 1)
            finally:
                cursor.close()
        if len(result) > MAX_FACT_ROWS:
            raise FactRowsExceeded("Fact acquisition exceeds its bound.")
        return result


@lru_cache(maxsize=5)
def installed_fact_components(dialect):
    """Reuse bundled adapter programs; retain no session, fact or permission.

    These private components are configured only at construction. Their code
    and migration coordinates share the loaded process's immutable lifetime.
    """
    return FactComponents(dialect)


def fixed_fact_program(components):
    """Recognize the original compiled read program, never a permission result."""
    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    return (
        type(components) is FactComponents
        and all(vars(FactComponents).get(name) is value for name, value in _FACT_COMPONENT_PROGRAM)
        and getattr(components.read, "__self__", None) is components
        and getattr(components.read, "__func__", None) is components._clock_program[1]
        and all(
            getattr(components, name, None) is value for name, value in components._reader_fields
        )
        and all(globals().get(name) is value for name, value in _FACT_READER_PROGRAM)
        and command_implementations_current(components._reader_bindings)
    )


@dataclass(frozen=True, slots=True)
class ClockComponents:
    """Fixed adapter programs, containing no database observation or native handle."""

    parts: object
    decode: object
    witness: object = None
    require_witness: object = None
    eligible: object = None


def clock_components(dialect):
    if dialect not in _DIALECTS:
        raise ValueError("Committed clock adapter is unavailable.")
    location = "transactions" if dialect in ("sqlite", "postgresql") else "database"
    native = import_module(f"branespace.data_layer.{dialect}.{location}.change_tracking")
    return ClockComponents(
        native.revision_query_parts,
        native.decode_revision,
        getattr(native, "revision_witness", None),
        getattr(native, "require_revision_witness", None),
        getattr(native, "change_tracking_eligible", None),
    )


def closed_read_phase(provider, *, expected_history):
    """Private transport selection shared by fixed host acquisitions only."""
    fixed = getattr(provider, "_resource_read_phase", None)
    if fixed is not None:
        return fixed(expected_history=expected_history)
    return provider.phase_session(readonly=True, expected_history=expected_history)


def closed_read_boundary(session, dialect):
    from branespace.data_layer.transactions.phase import fixed_read_boundary

    if dialect in ("sqlite", "postgresql"):
        native = import_module(f"branespace.data_layer.{dialect}.transactions.fixed_reads")
        if type(session) is native._ResourceSession:
            return native.read_boundary(session)
    return fixed_read_boundary(session, dialect)


def _clock_witness(session, components):
    clock = components.clock
    if clock.witness is not None:
        witness = clock.witness(session._connection, session.transactions)
        return witness is not None, witness
    return True, None


def _require_clock_witness(session, components, witness):
    if witness is not None:
        components.clock.require_witness(session._connection, session.transactions, witness)


def closed_payload_rows(
    session, components, history, parts, *, previous_clock, maximum_rows, cursor=None, retain=True
):
    """Observe either the retained clock or its replacement rows in the same native SELECT."""
    from branespace.data_layer.transactions.admission import require_observation
    from branespace.data_layer.transactions.query_parts import conditional_clock_parts

    retaining = retain and getattr(session, "_fact_retention_scope", None) is not None
    eligible, witness = _clock_witness(session, components) if retaining else (False, None)
    if (retaining and not eligible) or (previous_clock is not None and not retaining):
        return NotImplemented
    if retaining:
        parts = conditional_clock_parts(
            components.clock.parts(), parts, previous_clock, dialect=components.dialect
        )
    rows = admitted_records(
        components,
        history=history,
        parts=parts,
        cursor=cursor,
        maximum_rows=maximum_rows,
        independent_owners=True,
        read=lambda sql, values: components.read(session._connection, sql, values),
    )
    _require_clock_witness(session, components, witness)
    storage, committed, payload = [], [], []
    for row in rows:
        role = row["record_role"]
        if role.startswith("storage_"):
            storage.append(row)
        elif role == "committed_change":
            committed.append(row)
        else:
            payload.append(row)
    revision = session._expected_revision
    pins = dict(
        expected_identity=history.identity,
        expected_revision=revision,
        expected_history=history,
        cursor=cursor,
    )
    if components.dialect != "sqlite":
        pins["expected_store_id"] = session._expected_store_id
    observation = components.storage_decode(storage, **pins)
    require_observation(observation, identity=history.identity, revision=revision, history=history)
    require_physical_schema(session._connection, observation)
    clock = components.clock.decode(tuple(committed)) if retaining else None
    if previous_clock is not None and clock == previous_clock and payload:
        raise TransactionScopeError("Unchanged committed clock returned unrequested payload rows.")
    return observation, clock, payload


def _current_clock(session, components, *, eligible):
    """The complete native result is the sole observation point of this probe."""
    from branespace.data_layer.transactions.phase import require_observation

    history, revision = session._expected_history, session._expected_revision
    connection, clock = session._connection, components.clock
    records = admitted_records(
        components,
        read=lambda sql, values: components.read(connection, sql, values),
        history=history,
        parts=(clock.parts(),) if eligible else (),
        maximum_rows=MAX_FACT_ROWS,
    )
    admission, committed = [], []
    for record in records:
        (committed if record["record_role"] == "committed_change" else admission).append(record)
    observation = components.storage_decode(
        tuple(admission),
        expected_identity=history.identity,
        expected_revision=revision,
        expected_history=history,
        cursor=None,
    )
    require_observation(observation, identity=history.identity, revision=revision, history=history)
    verify_structure = getattr(session.transactions, "_require_structure_revision", None)
    if verify_structure is not None and observation.schema_revision is not None:
        verify_structure(observation.schema_revision)
    if committed and not eligible:
        raise TransactionScopeError("Ineligible observation returned a committed clock.")
    return observation, clock.decode(tuple(committed)) if eligible else None


def probe_currentness(provider, request, *, dialect):
    """Fresh admission and complete clock; release only after native cleanup."""
    from branespace.data_layer.transactions.admission import read_history_pin
    from branespace.data_layer.transactions.observations import acquire_currentness_probe
    from branespace.data_layer.transactions.phase import DeferredStorageSession

    history = read_history_pin(provider.expected_history, request.history)
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, attribute)
    components = (
        installed_fact_components(dialect)
        if selected is None
        else selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))
    )
    with closed_read_phase(provider, expected_history=history) as owner:
        if (
            type(owner) is not DeferredStorageSession
            or owner._closed
            or owner._entered
            or owner._used
            or owner._refresh_only
            or owner._source_only
            or owner._resource_only
            or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Current facts require a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None
            or session._expected_history != history
            or session._expected_revision != provider.expected_revision
        ):
            raise TransactionScopeError("Current facts changed their selected native owner.")
        owner._entered = owner._used = True
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            observation, clock = acquire_currentness_probe(session, components)
            session._require_read_participants()
            if owner._closed:
                raise TransactionScopeError("Current facts lost their native owner.")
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
        raise TransactionScopeError("Current facts cleanup is unconfirmed.")
    namespace = FactNamespace(observation.history, observation.revision, components.manifest)
    return observation, namespace, clock


def read_committed_revision(session, *, dialect):
    """One protected counter per unchanged readonly snapshot, not per consumer."""
    from branespace.data_layer.transactions.phase import StorageObservationPhase

    session.require_coherent_read()
    if session.transactions._scope is not None:
        raise TransactionScopeError("Retained facts require a readonly native phase.")
    phase = session.transactions._storage_phase
    if phase is not None and (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not None
    ):
        raise TransactionScopeError("Committed clock belongs to another read phase.")
    components = getattr(session, "_fact_components", None)
    if components is None:
        components = installed_fact_components(dialect)
    if components.dialect != dialect:
        raise TransactionScopeError("Committed clock belongs to another adapter.")
    fixed = (
        phase is not None
        and type(components) is FactComponents
        and getattr(components.read, "__self__", None) is components
        and components.clock == clock_components(dialect)
        and components._clock_program
        == (
            components.clock,
            getattr(components.read, "__func__", None),
            None if components.statements is None else components.statements.rows,
            statement,
            cursor_records,
        )
    )
    lease = getattr(session._connection, "_lease", None)
    changes = (
        getattr(session.transactions, "_local_changes", None)
        if lease is None
        else lease._owner.changes
    )
    structure = None if changes is None else changes.structure_generation
    # An unchanged callback checkpoint does not change this immutable snapshot.
    # Keep its native witness, exact reader program and structure in the key;
    # callback guards still run and reject a changed owner before reuse.
    key = (
        None
        if not fixed
        else (phase.read_checkpoint(None), components, components.clock, components.read, structure)
    )
    retained = None if phase is None else getattr(phase, "_committed_clock", None)
    if fixed and retained is not None and retained[0] == key:
        return retained[1]
    original = (
        (phase.read_checkpoint(None) if fixed else phase.checkpoint(None))
        if phase is not None
        else session.transactions._observation_witness()
    )
    if original is None:
        return None
    if fixed:
        eligible, witness = True, None  # The original phase owns entry, callback and exit checks.
        if components.clock.eligible is not None:
            eligible = components.clock.eligible(session._connection)
    else:
        eligible, witness = _clock_witness(session, components)
    if not eligible and phase is not None and components.clock.eligible is not None:
        # The admitted phase already owns the original native witness. An
        # ordinary phase may have no separate getter token; audit its protected
        # clock profile without creating or adopting a replacement token.
        eligible = components.clock.eligible(session._connection)
    if not eligible:
        return None

    def acquire():
        sql, parameters = statement((components.clock.parts(),), dialect=dialect, maximum_rows=1)
        return components.clock.decode(components.read(session._connection, sql, parameters))

    # Entry acquired this clock in the same immutable snapshot. The native
    # eligibility check and witness below still govern its use and release.
    entry = phase._entry_visit if fixed else None
    supplied = None if entry is None or phase.observation is not entry else entry.visit_clock
    result = supplied[1] if supplied is not None and supplied[0] == components.clock else acquire()
    _require_clock_witness(session, components, witness)
    session.require_coherent_read()
    if phase is not None:
        if fixed:
            phase.require_read_unchanged(None, original)
        else:
            phase.require_unchanged(None, original)
        if fixed and phase.read_checkpoint(None) == key[0]:
            phase._committed_clock = key, result
    elif session.transactions._observation_witness() is not original:
        raise TransactionScopeError("Committed clock lost its original native snapshot.")
    return result


def acquire_runtime_authority(session, request, *, dialect, scope=None):
    """Finite authority records joined inside a concrete owner's existing snapshot.

    No policy or caller callback runs here. Each exact original publication
    cursor is checked; current ACTIVE regrants retain the existing grant owner's
    semantics. Concrete owners release custody before exposing these facts.
    """
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    session.require_coherent_read()
    session._require_read_participants()
    session.require_observed_history(request.history)
    result = _runtime_authority_records(session, request, dialect=dialect, scope=scope)
    session.require_coherent_read()
    session._require_read_participants()
    return result


def scoped_grant_components(store, dialect):
    from branespace.data_layer.transactions.canonical_commands import (
        command_implementations_current,
    )

    phase = store._transactions._storage_phase
    grants = phase.session.scoped_permissions
    components = installed_fact_components(dialect)
    if (
        type(grants) is components.pair_readers[1]
        and grants._connection is store._connection
        and grants._transactions is store._transactions
        and fixed_fact_program(components)
        and command_implementations_current((), participants=(grants,))
    ):
        return components
    return None


def scoped_grant_parts(selectors, components):
    """The exact projection and canonical event for each named grant."""
    parts = []
    for index, selector in enumerate(selectors):
        raw = components.grants.current_grant_query_parts(selector)
        # Some original grant owners use positional SELECT aliases. The composed
        # owner plans require these fixed semantic names explicitly.
        raw = (
            raw[0],
            [
                key.replace(
                    "SELECT 'operation_grant','1',NULL",
                    "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
                )
                for key in raw[1]
            ],
            *raw[2:],
        )
        parts.append(_authority_rename(raw, "operation_", f"authority_grant_{index}_"))
    return tuple(parts)


def decode_scoped_grants(selectors, grouped, components):
    from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

    grants = []
    for index, selector in enumerate(selectors):
        prefix = f"authority_grant_{index}_"
        rows = grouped.pop(prefix + "grant", [])
        canonical = [
            {
                key.replace(prefix, "operation_", 1): value
                for key, value in row.items()
                if key.startswith(prefix) or key.startswith("record_")
            }
            for row in rows
        ]
        for row in canonical:
            row["record_role"] = "operation_grant"
        record, revision = components.grants.decode_current_grant_records(
            tuple(canonical), selector
        )
        grants.append(RuntimeScopedGrantFacts(selector, record, revision))
    return tuple(grants)


def runtime_authority_payload_parts(request, *, components):
    """Compile only the existing finite raw authority owners, without native I/O."""
    from branespace.data_layer.authorization_journal.resource import permissions
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request.__post_init__()
    dialect = components.dialect
    parts = []
    if request.include_identity:
        parts.append(components.identity_parts())
    parts.extend(scoped_grant_parts(request.scoped_grants, components))
    for index, plugin_id in enumerate(request.settings_plugin_ids):
        parts.append(_authority_settings_parts(plugin_id, index, dialect=dialect))
    if request.permission_request is not None:
        selected = request.permission_request
        bind = (
            (lambda name: ":" + name)
            if dialect in ("sqlite", "oracle")
            else (lambda name: "%(" + name + ")s")
        )
        parts.append(
            permissions.query_parts(
                selected.caller_plugin_id, selected.capability_name, bind=bind, dialect=dialect
            )
        )
    if dialect == "postgresql":
        # A payload-only chunk can start with several NULL scalar positions
        # before an ordinary-grant ordinal. PostgreSQL otherwise resolves the
        # early UNION to text, then refuses its later bigint participant.
        parts = [
            (
                part[0],
                [
                    key.replace(
                        "NULL AS record_position", "CAST(NULL AS bigint) AS record_position"
                    )
                    for key in part[1]
                ],
                *part[2:],
            )
            for part in parts
        ]
    return tuple(parts)


def decode_runtime_authority_records(
    request,
    records,
    observations,
    *,
    components,
    permission_store=None,
):
    """Decode raw rows plus already checked admission evidence; no native calls.

    Concrete acquisitions retain the same original-cursor admission decoder and
    coherent native boundary. This function supplies no admission or verdict.
    """
    from branespace.data_layer.authorization_journal.resource import permissions
    from branespace.data_layer.transactions.admission import CurrentStorageObservation
    from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
    from branespace.kernel.ports.governance.authority_storage import (
        RuntimeAuthorityFacts,
        RuntimeAuthorityRequest,
    )

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request.__post_init__()
    if len(observations) != len(request.runtime_cursors) or any(
        type(value) is not CurrentStorageObservation or value.history != request.history
        for value in observations
    ):
        raise TransactionScopeError("Runtime authority has incomplete admission evidence.")
    dialect = components.dialect
    if any(value != observations[0] for value in observations):
        raise TransactionScopeError("Runtime authority observations describe different heads.")
    grouped = {}
    for row in records:
        grouped.setdefault(row["record_role"], []).append(row)
    grants = decode_scoped_grants(request.scoped_grants, grouped, components)
    settings = tuple(
        (
            plugin_id,
            _authority_settings_decode(
                grouped.pop(f"authority_settings_{index}_row", []),
                plugin_id,
                index,
                dialect=dialect,
            ),
        )
        for index, plugin_id in enumerate(request.settings_plugin_ids)
    )
    identity = None
    if request.include_identity:
        rows = [
            row
            for role in tuple(grouped)
            if role.startswith("identity_")
            for row in grouped.pop(role)
        ]
        identity = components.identity_decode(tuple(rows))
    ordinary = None
    if request.permission_request is not None:
        ordinary = permissions.decode_records(
            grouped.pop("permission_facts", []),
            permission_store,
            request.permission_request.caller_plugin_id,
            request.permission_request.capability_name,
            dialect=dialect,
        )
    if grouped:
        raise ValueError("Runtime authority returned unexpected facts.")
    return RuntimeAuthorityFacts(
        request,
        tuple(
            ProfilePreparationChanges(value.cursor, frozenset(), False, None)
            for value in observations
        ),
        settings,
        tuple(grants),
        ordinary,
        identity,
    )


def require_runtime_frontiers(additional, evidence, observation):
    from branespace.data_layer.transactions.event_commands import read_stored_event
    from branespace.data_layer.transactions.query_parts import unchanged_preparation_frontiers
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if not unchanged_preparation_frontiers(
        additional, evidence, observation, namespace="authority_cursor"
    ):
        raise CoreStorageUnavailable("Current storage admission is unavailable or changed.")
    for row in evidence:
        prefix = row["record_role"].removesuffix("row")
        if row[prefix + "sequence"] is not None:
            read_stored_event(
                {
                    name: row[prefix + name]
                    for name in (
                        "sequence",
                        "id",
                        "event_type",
                        "source",
                        "actor_id",
                        "payload_json",
                        "created_at",
                    )
                }
            )


def runtime_authority_inputs(session, request, components, parts, *, independent_owners=False):
    """One admission and one complete cursor/suffix proof per distinct older pin."""
    from branespace.data_layer.transactions.query_parts import preparation_frontier_part
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    dialect = components.dialect
    cursors = tuple(dict.fromkeys(request.runtime_cursors))
    payloads = list(parts)

    def read(sql, values):
        return components.read(session._connection, sql, values)

    from branespace.data_layer.transactions.phase import (
        StorageObservationPhase,
        observed_preparation_cursor,
    )

    observation = (
        observed_preparation_cursor(session.preparation_changes)
        if type(session.transactions._storage_phase) is StorageObservationPhase
        else None
    )
    if observation is not None and (
        observation.history != request.history or observation.revision != session._expected_revision
    ):
        raise CoreStorageUnavailable("Runtime authority changed its pinned storage history.")
    records = []
    # The publication entry decoded its pinned event and checked the full
    # runtime suffix in this snapshot. Keep the other (possibly older) pins.
    phase = session.transactions._storage_phase
    if (
        observation is not None
        and type(phase) is StorageObservationPhase
        and phase._entry_visit is observation
    ):
        entry = getattr(phase, "_runtime_cursor", None)
        if observation.visit_runtime is not None or observation.visit_profile is not None:
            cursors = tuple(
                cursor
                for cursor in cursors
                if cursor not in (observation.visit_runtime, observation.visit_profile)
            )
        if (
            entry is not None
            and phase.scope is None
            and entry[0] is session.preparation_changes
            and entry[1] is observation
        ):
            cursors = tuple(cursor for cursor in cursors if cursor != entry[2])
    first = 0 if observation is not None else 1
    for offset in range(first, max(first + 1, len(cursors)), 8):
        additional = tuple((cursor, True) for cursor in cursors[offset : offset + 8])
        frontiers = tuple(
            preparation_frontier_part(
                cursor,
                i,
                runtime_only=True,
                dialect=dialect,
                namespace="authority_cursor",
                full_event=True,
            )
            for i, (cursor, _) in enumerate(additional)
        )
        count = min(16 - len(frontiers), len(payloads))
        batch = (*frontiers, *payloads[:count])
        del payloads[:count]
        if not batch and observation is not None:
            continue
        if observation is None:
            rows = admitted_records(
                components,
                read=read,
                history=request.history,
                cursor=cursors[0],
                parts=batch,
                maximum_rows=MAX_FACT_ROWS,
                independent_owners=independent_owners,
            )
            observation = components.storage_decode(
                rows,
                expected_identity=request.history.identity,
                expected_revision=session._expected_revision,
                expected_history=request.history,
                cursor=cursors[0],
            )
            require_physical_schema(session._connection, observation)
        else:
            sql, values = statement(
                batch,
                dialect=dialect,
                maximum_rows=MAX_FACT_ROWS,
                independent_owners=independent_owners,
            )
            rows = read(sql, values)
        evidence = []
        for row in rows:
            role = row["record_role"]
            if role.startswith("authority_cursor_"):
                evidence.append(row)
            elif not role.startswith("storage_"):
                records.append(row)
        if additional:
            require_runtime_frontiers(additional, evidence, observation)
    for offset in range(0, len(payloads), 16):
        sql, values = statement(
            payloads[offset : offset + 16],
            dialect=dialect,
            maximum_rows=MAX_FACT_ROWS,
            independent_owners=independent_owners,
        )
        records.extend(read(sql, values))
    return records, (observation,) * len(request.runtime_cursors)


def _runtime_authority_records(session, request, *, dialect, scope=None):
    """Fixed SQL and pure decoders; its concrete caller owns visibility and release."""
    from branespace.data_layer.transactions.observations import detached
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request = detached(request)
    request.__post_init__()
    session._require_read_participants()
    if session.transactions._scope is not scope:
        raise TransactionScopeError("Detached runtime authority requires its exact owner.")
    if scope is not None:
        session.require_participants(scope)
    components = getattr(session, "_fact_components", None) or installed_fact_components(dialect)
    if components.dialect != dialect:
        raise TransactionScopeError("Runtime authority belongs to another adapter.")
    from dataclasses import replace

    from branespace.data_layer.transactions.admission_rows import read_observed_set
    from branespace.data_layer.transactions.phase import StorageObservationPhase
    from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

    def acquire(selected):
        parts = runtime_authority_payload_parts(selected, components=components)
        records, observations = runtime_authority_inputs(session, selected, components, parts)
        return decode_runtime_authority_records(
            selected,
            records,
            observations,
            components=components,
            permission_store=session.permissions,
        )

    phase = getattr(session.transactions, "_storage_phase", None)
    if (
        scope is None
        and type(phase) is StorageObservationPhase
        and phase.scope is None
        and phase.session is session
        and request.scoped_grants
        and type(session.scoped_permissions) is components.pair_readers[1]
        and fixed_fact_program(components)
    ):
        # Admission, Context and model owners may ask for overlapping sets on
        # this one snapshot. Each still checks its own policy after acquisition.
        result = None

        def acquire_missing(selectors):
            nonlocal result
            result = acquire(replace(request, scoped_grants=selectors))
            return tuple((fact.record, fact.event_revision) for fact in result.scoped_grants)

        pairs = read_observed_set(
            session.scoped_permissions,
            participant="scoped_permissions",
            keys=request.scoped_grants,
            read=acquire_missing,
        )
        if result is None:
            result = acquire(replace(request, scoped_grants=()))
        result = replace(
            result,
            request=request,
            scoped_grants=tuple(
                RuntimeScopedGrantFacts(selector, record, revision)
                for selector, (record, revision) in zip(request.scoped_grants, pairs, strict=True)
            ),
        )
    else:
        result = acquire(request)
    session._require_read_participants()
    return result


def acquire_permission_admission(provider, request, *, dialect):
    """One exact permission acquisition; no callback, lease, or verdict escapes.

    The single cursor and single ordinary-grant owner produce one statement on
    SQLite/PostgreSQL. Native adapters retain their existing fixed snapshots and
    admission shapes. The broader authority acquisition keeps its original
    snapshot requirement; this statement profile cannot admit its other shapes.
    """
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if (
        type(request) is not RuntimeAuthorityRequest
        or request.permission_request is None
        or request.scoped_grants
    ):
        raise ValueError("Permission admission requires exact bounded selectors.")
    return _closed_grant_admission(provider, request, dialect=dialect)


def acquire_scoped_admission(provider, request, *, dialect):
    """Read one bounded set of canonical grants and its publication on the same snapshot."""
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest or not 1 <= len(request.scoped_grants) <= 4:
        raise ValueError("Scoped admission requires exact bounded selectors.")
    return _closed_grant_admission(provider, request, dialect=dialect)


def closed_components(provider, dialect):
    owner_name = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, owner_name)
    if selected is None:
        return installed_fact_components(dialect)
    return selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))


def host_runtime_changes(provider, history, cursor, *, dialect):
    """Read one runtime suffix and its database clock at the same visibility cut."""
    return host_preparation_frontiers(provider, history, ((cursor, True),), dialect=dialect)


def host_preparation_frontiers(provider, history, frontiers, *, dialect):
    """Read the actual runtime suffix and its database clock together for local preparation."""
    from branespace.data_layer.transactions.admission import read_history_pin
    from branespace.data_layer.transactions.observations import prompt_database_observation
    from branespace.data_layer.transactions.query_parts import (
        preparation_frontier_part,
        unchanged_preparation_frontiers,
    )
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangeCursor,
        ProfilePreparationChanges,
    )

    history = read_history_pin(provider.expected_history, history)
    components = closed_components(provider, dialect)
    if (
        type(frontiers) is not tuple
        or not 1 <= len(frontiers) <= 8
        or any(
            type(item) is not tuple
            or len(item) != 2
            or type(item[0]) is not ProfilePreparationChangeCursor
            or type(item[1]) is not bool
            for item in frontiers
        )
        or not fixed_fact_program(components)
    ):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        reader = session.preparation_changes
        if (
            type(reader) is not components.pair_readers[0]
            or reader._connection is not session._connection
            or reader._transactions is not session.transactions
            or getattr(reader.read, "__func__", None) is not components.preparation_read
        ):
            return NotImplemented
        lease = getattr(session._connection, "_lease", None)
        changes = (
            getattr(session.transactions, "_local_changes", None)
            if lease is None
            else lease._owner.changes
        )
        generation = None if changes is None else changes.prompt_generation
        parts = tuple(
            preparation_frontier_part(
                cursor, index, runtime_only=runtime_only, dialect=dialect, namespace="host_runtime"
            )
            for index, (cursor, runtime_only) in enumerate(frontiers)
        )
        acquired = closed_payload_rows(
            session, components, history, parts, previous_clock=None, maximum_rows=MAX_FACT_ROWS
        )
        if acquired is NotImplemented:
            return NotImplemented
        observation, clock, rows = acquired
        if not unchanged_preparation_frontiers(
            frontiers, tuple(rows), observation, namespace="host_runtime"
        ):
            return NotImplemented
        proof = None
        if clock is not None and generation is not None and changes.prompt_generation == generation:
            proof = prompt_database_observation(
                observation.history, observation.revision, clock, changes, generation
            )
        result = ProfilePreparationChanges(observation.cursor, frozenset(), False, None)
    return result, proof


def _closed_grant_admission(provider, request, *, dialect, context=None, graph_adapter=None):
    from branespace.data_layer.transactions.admission import read_history_pin
    from branespace.data_layer.transactions.observations import detached

    if len(request.runtime_cursors) != 1 or request.settings_plugin_ids or request.include_identity:
        raise ValueError("Permission admission requires exact bounded selectors.")
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    components = closed_components(provider, dialect)
    if request.scoped_grants and not fixed_fact_program(components):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        if (
            request.scoped_grants
            and type(session.scoped_permissions) is not components.pair_readers[1]
        ):
            return NotImplemented
        if context is None:
            return _runtime_authority_records(session, request, dialect=dialect)
        from branespace.data_layer.agent_custody.context_currentness.disclosure import (
            read_disclosure,
        )

        return read_disclosure(session, request, context, components, graph_adapter)


def decode_heads(records, *, identity=False, grant=None):
    expected = ({"retention_identity"} if identity else set()) | (
        {"retention_grant"} if grant is not None else set()
    )
    groups = {}
    for row in records:
        role = row["record_role"]
        if (
            role not in expected
            or role in groups
            or row["record_key"] != "1"
            or row["record_position"] is not None
        ):
            raise ValueError("Retained fact heads are missing or ambiguous.")
        groups[role] = row
    if set(groups) != expected:
        raise ValueError("Retained fact heads are missing or ambiguous.")

    def revision(value):
        if type(value) is not int or not 0 <= value < 2**63:
            raise ValueError("Retained fact head is unavailable.")
        return value

    identity_head = grant_head = None
    if identity:
        identity_head = (revision(groups["retention_identity"]["retention_identity_revision"]),)
    if grant is not None:
        row = groups["retention_grant"]
        invalid = revision(row["retention_invalid_revision"])
        stored = tuple(row["retention_grant_" + name] for name in GRANT_KEYS)
        if row["retention_grant_revision"] is None:
            if any(value is not None for value in stored):
                raise ValueError("Retained grant head is incomplete.")
        else:
            wanted = tuple(
                grant.risk_class.value if name == "risk_class" else getattr(grant, name)
                for name in GRANT_KEYS
            )
            if stored != wanted:
                raise ValueError("Retained grant head belongs to another exact selector.")
            grant_head = revision(row["retention_grant_revision"]), invalid
    return identity_head, grant_head


def identity_value(scope, head, known, records, decode):
    if known is not None and head == known.head:
        if records:
            raise ValueError("Warm identity acquisition unexpectedly returned a payload.")
        return known.value
    value = decode(records)
    scope.remember("identity", head, value)
    return value


def grant_value(scope, grant, head, known, records, decode):
    if known is not None and head == known.head:
        if records:
            raise ValueError("Warm grant acquisition unexpectedly returned a payload.")
        return known.value
    value = decode(records, grant)
    if head is None:
        if value != (None, None):
            raise ValueError("Canonical scoped permission has no protected revision head.")
    elif value[0] is not None:
        scope.remember(grant, head, value)
    return value


def _bound(store):
    binding = getattr(store, "_retained_fact_binding", None)
    if binding is None:
        return None
    scope, session, components = binding
    if store._connection is not session._connection or not any(
        getattr(session, name, None) is store
        for name in ("local_identity", "scoped_permissions", "settings")
    ):
        raise TransactionScopeError("Retained fact participant belongs to another session.")
    session._require_read_participants()
    return scope, components


def retained_snapshot_active(session):
    """Local markers set only by this session's successful admission boundary."""
    transactions = session.transactions
    phase = getattr(transactions, "_storage_phase", None)
    if phase is not None:
        if phase.session is not session:
            raise TransactionScopeError("Retained fact phase belongs to another session.")
        return True
    if getattr(session, "_preparation_snapshot_active", False):
        return True
    scope = transactions._scope
    checked = getattr(session, "_checked_admission", None)
    return scope is not None and (
        isinstance(checked, tuple)
        and checked
        and checked[0] is scope
        or getattr(session, "_fact_admitted_scope", None) is scope
    )


def _snapshot_bound(store):
    binding = _bound(store)
    if binding is not None and retained_snapshot_active(store._retained_fact_binding[1]):
        return binding
    # An ordinary autocommit getter has no admitted history snapshot. Its
    # original single-statement reader remains valid, but cannot retain facts.
    return None


def read_retained_identity(store, *, read):
    binding = _snapshot_bound(store)
    if binding is None:
        return read()
    from branespace.data_layer.transactions.phase import (
        StorageObservationPhase,
        read_observed_record,
    )

    phase = getattr(store._transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        return read_observed_record(
            store,
            participant="local_identity",
            key=("retained_identity",),
            read=lambda: _acquire_retained_identity(store, binding),
        )
    return _acquire_retained_identity(store, binding)


def _acquire_retained_identity(store, binding):
    from branespace.data_layer.transactions.admission_rows import observed_visit_heads

    scope, components = binding
    known = scope.known("identity")
    if known is not None:
        heads = observed_visit_heads(store, "local_identity")
        if heads is not None and heads[0] is not None and known.head == (heads[0],):
            return known.value
    sql, parameters = statement(
        (
            components.head_parts(identity=True),
            components.identity_parts(known_revision=-1 if known is None else known.head[0]),
        ),
        dialect=components.dialect,
        maximum_rows=MAX_FACT_ROWS,
    )
    rows = components.read(store._connection, sql, parameters)
    heads = [row for row in rows if row["record_role"].startswith("retention_")]
    payload = [row for row in rows if not row["record_role"].startswith("retention_")]
    head, _ = decode_heads(heads, identity=True)
    return identity_value(scope, head, known, payload, components.identity_decode)


def local_identity_proves_private_scope(ownership, principal_scope):
    """Reuse the exact session's validated local graph, never a resource grant."""
    from branespace.kernel.domain.governance.identity import (
        LocalIdentity,
        LocalIdentityUnavailable,
        PrincipalScope,
    )

    identity_store = ownership._local_identity
    if identity_store is None:
        return False
    if (
        identity_store._connection is not ownership._connection
        or identity_store._transactions is not ownership._transactions
        or type(principal_scope) is not PrincipalScope
    ):
        raise TransactionScopeError("Private scope identity belongs to another session.")
    try:
        identity = identity_store.read()
    except LocalIdentityUnavailable:
        # An unrelated broken local binding cannot remove foreign scope access.
        # The original scope reader still proves its complete canonical graph.
        return False
    return type(identity) is LocalIdentity and (
        identity.principal_id == principal_scope.principal_id
        and identity.private_space_id == principal_scope.private_space_id
    )


def read_retained_grant(store, grant, *, read):
    binding = _snapshot_bound(store)
    if binding is None:
        return read()
    session = store._retained_fact_binding[1]
    phase = getattr(session.transactions, "_storage_phase", None)
    from branespace.data_layer.transactions.phase import (
        StorageObservationPhase,
        read_observed_record,
    )

    if phase is not None and (type(phase) is StorageObservationPhase or phase.scope is None):
        if type(phase) is not StorageObservationPhase or phase.session is not session:
            raise TransactionScopeError("Scoped grant observation belongs to another phase.")
        return read_observed_record(
            store,
            participant="scoped_permissions",
            key=grant,
            read=lambda: _acquire_retained_grant(store, grant, binding),
        )
    return _acquire_retained_grant(store, grant, binding)


def _acquire_retained_grant(store, grant, binding):
    scope, components = binding
    from branespace.data_layer.agent_custody.tool_invocations.readback import entry_grants

    admitted = entry_grants(store, (grant,), components, scope)
    if admitted is not NotImplemented:
        return admitted[0]
    from .grant_reads import admitted_grants

    current = admitted_grants(store, (grant,), scope, components)
    if grant in current:
        return current[grant]
    known = scope.known(grant)
    sql, parameters = statement(
        (
            components.head_parts(grant=grant),
            components.grants.current_grant_query_parts(
                grant, known_head=(-1, -1) if known is None else known.head
            ),
        ),
        dialect=components.dialect,
        maximum_rows=MAX_FACT_ROWS,
    )
    rows = components.read(store._connection, sql, parameters)
    heads = [row for row in rows if row["record_role"].startswith("retention_")]
    payload = [row for row in rows if not row["record_role"].startswith("retention_")]
    _, head = decode_heads(heads, grant=grant)
    return grant_value(
        scope, grant, head, known, payload, components.grants.decode_current_grant_records
    )


def read_retained_settings(store, plugin_id, *, read_head, read):
    """Retain a typed projection behind one coherent physical-coordinate proof."""
    from branespace.data_layer.transactions.fact_retention import PluginSettingsFactKey

    binding = _bound(store)
    if binding is None:
        return read()
    scope, _ = binding
    key = PluginSettingsFactKey(plugin_id)

    def acquire():
        revision, present = read_head()
        if type(present) is not bool or (
            revision is not None and (type(revision) is not int or not 0 <= revision < 2**63)
        ):
            raise ValueError("Retained settings head is unavailable.")
        if revision is None:
            if present:
                raise ValueError("Settings projection has no protected revision head.")
            revision = 0
        head = (revision,)
        known = scope.known(key)
        if known is not None and known.head == head:
            if (known.value is not None) != present:
                raise ValueError("Retained settings presence changed without its head.")
            value = known.value
        else:
            value = read() if present else None
            if (value is not None) != present:
                raise ValueError("Settings projection changed inside its coherent observation.")
        return head, value

    session = store._retained_fact_binding[1]
    if session.transactions._scope is not None and not retained_snapshot_active(session):
        # An ordinary writer owns its transaction but has no retained read
        # admission. Read its current value directly; do not nest a snapshot or
        # publish a reusable fact from this unadmitted transaction.
        return read()
    with nullcontext() if retained_snapshot_active(session) else session.read_snapshot():
        _bound(store)
        phase = session.transactions._storage_phase
        if phase is not None:
            from branespace.data_layer.transactions.phase import StorageObservationPhase

            if type(phase) is not StorageObservationPhase or phase.session is not session:
                raise TransactionScopeError("Settings observation belongs to another phase.")
            phase.require_scope(phase.scope)
        from .admission_rows import phase_record_observations

        observations = phase_record_observations(phase) if phase is not None else None
        if observations is None:
            observations = session.transactions.observations
        head, value = observations.read(("plugin_settings", key), acquire)
    # A failed snapshot close must not leave even a private publish candidate.
    scope.remember(key, head, value)
    return value


_FACT_READER_PROGRAM = tuple(
    (name, value) for name, value in tuple(globals().items()) if callable(value)
)
_FACT_COMPONENT_PROGRAM = tuple(
    (name, value) for name, value in vars(FactComponents).items() if callable(value)
)
