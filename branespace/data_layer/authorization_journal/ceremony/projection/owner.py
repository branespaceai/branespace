"""Coherent current ceremony reads and atomic event/projection transitions.

An admitted command owns its private reducer. No state survives that command,
its rollback, or a process boundary. Canonical history is used only by the
explicit audit/rebuild and complete disconnect-inventory paths.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass

from branespace.data_layer.authorization_journal.ceremony.acquisition import current as queries
from branespace.data_layer.authorization_journal.ceremony.commands.disconnect import (
    REQUESTED,
)
from branespace.data_layer.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.authorization_journal.ceremony.projection.access import (
    current_records,
    prompt_current,
)
from branespace.data_layer.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCurrentFacts,
)
from branespace.data_layer.authorization_journal.ceremony.projection.custody import (
    CUSTODY_RESERVED,
    AuthorizationCustodySnapshot,
)
from branespace.data_layer.authorization_journal.ceremony.projection.publications import (
    PUBLICATION_EVENTS,
    QUARANTINE_RECORDED,
)
from branespace.data_layer.authorization_journal.ceremony.projection.reducer import CeremonyReducer
from branespace.data_layer.authorization_journal.source.inputs import CurrentSourceInputs
from branespace.kernel.domain.substrate.connections import ConnectionRecord, ConnectionStatus
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
    OAuthRefreshValidation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_EVENT_FIELDS,
    EFFECT_RESERVED_EVENT,
    EFFECT_TRACED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    identity,
)


@dataclass
class _Entry:
    reducer: CeremonyReducer
    rows: dict
    dirty: bool = False
    complete_inventory: bool = False


@dataclass(frozen=True, slots=True)
class _ResultEquality:
    issuer: object
    operation_id: str
    approval_digest: str
    invocation_digest: str
    commitment_digest: str


@dataclass(frozen=True, slots=True)
class _CustodyEquality:
    issuer: object
    operation_id: str
    approval_digest: str
    custody: tuple
    successor: str
    evidence_digest: str


@dataclass(frozen=True, slots=True)
class _CandidateEquality:
    issuer: object
    operation_id: str
    approval_digest: str
    metadata_digest: str
    evidence_digest: str


class _RefreshEvidenceBuilder:
    """Exact comparisons with coordinator-supplied evidence, never new authority.

    Only this observed writer context issues these records. They do not prove
    provider or vault truth independently and contain no executable participant.
    """

    def __init__(self, owner, phase, authorization_id):
        self._owner, self._phase, self._authorization_id = owner, phase, authorization_id
        self._issued = []

    def _current(self, scope):
        owner, phase = self._owner, self._phase
        if (
            owner._observed_evidence is not self
            or owner._observed_phase is not phase
            or scope is None
            or scope is not phase.scope
        ):
            raise AuthorizationCeremonyUnavailable
        owner._require_observed_scope()
        current = owner.current(self._authorization_id)
        if current is None or current.lease.unresolved:
            raise AuthorizationCeremonyUnavailable
        operations = tuple(
            op
            for op in current.operations
            if op.record.payload["operation_id"] == current.lease.operation_id
        )
        if len(operations) != 1 or operations[0].state.kind != "refresh":
            raise AuthorizationCeremonyUnavailable
        operation = operations[0]
        approval = operation_authority(current.approvals, operation, current.binding)
        return current, operation.record.payload["operation_id"], approval.digest

    def _issue(self, cls, operation_id, approval_digest, *values):
        proof = cls(self, operation_id, approval_digest, *values)
        self._issued.append(proof)
        return proof

    def result_evidence(self, invocation, commitment_digest):
        current, operation_id, approval = self._current(self._phase.scope)
        if (
            type(invocation) is not OAuthRefreshEffect
            or not any(
                effect.record is invocation or effect.record == invocation
                for effect in current.effects
            )
            or invocation.payload["operation_id"] != operation_id
        ):
            raise AuthorizationCeremonyUnavailable
        return self._issue(
            _ResultEquality, operation_id, approval, invocation.digest, digest(commitment_digest)
        )

    @staticmethod
    def _custody_key(current, expected):
        # Snapshot.record is intentionally generic: inspect only an owner-owned
        # canonical snapshot, never equality or properties on a caller impostor.
        if type(expected) is not AuthorizationCustodySnapshot or not any(
            expected is item for item in current.custody
        ):
            raise AuthorizationCeremonyUnavailable
        return (expected.record["subject_id"], expected.state.revision, expected.state.status)

    def custody_evidence(self, expected, successor, evidence_digest):
        current, operation_id, approval = self._current(self._phase.scope)
        key = self._custody_key(current, expected)
        if expected.record["operation_id"] != operation_id or type(successor) is not str:
            raise AuthorizationCeremonyUnavailable
        expected.state.observe(expected=expected.state, successor=successor)
        return self._issue(
            _CustodyEquality, operation_id, approval, key, successor, digest(evidence_digest)
        )

    def candidate_evidence(self, metadata, evidence_digest):
        current, operation_id, approval = self._current(self._phase.scope)
        if (
            type(metadata) is not OAuthCredentialBundleMetadata
            or metadata.payload["authorization_id"] != self._authorization_id
            or metadata.payload["operation_id"] != operation_id
            or metadata.payload["generation"] != current.binding["generation"]
            or metadata.payload["bundle_revision"] != current.lease.generation
        ):
            raise AuthorizationCeremonyUnavailable
        return self._issue(
            _CandidateEquality, operation_id, approval, metadata.digest, digest(evidence_digest)
        )

    def _require(self, proof, scope, cls):
        if (
            type(proof) is not cls
            or proof.issuer is not self
            or not any(proof is issued for issued in self._issued)
        ):
            raise AuthorizationCeremonyUnavailable
        current, operation_id, approval = self._current(scope)
        if (proof.operation_id, proof.approval_digest) != (operation_id, approval):
            raise AuthorizationCeremonyUnavailable
        return current

    def require_result(self, proof, scope, invocation, commitment_digest):
        self._require(proof, scope, _ResultEquality)
        if type(invocation) is not OAuthRefreshEffect or (
            invocation.payload["operation_id"],
            invocation.digest,
            digest(commitment_digest),
        ) != (proof.operation_id, proof.invocation_digest, proof.commitment_digest):
            raise AuthorizationCeremonyConflict

    def require_custody(self, proof, scope, expected, successor, evidence_digest):
        current = self._require(proof, scope, _CustodyEquality)
        if type(successor) is not str or (
            self._custody_key(current, expected),
            successor,
            digest(evidence_digest),
        ) != (proof.custody, proof.successor, proof.evidence_digest):
            raise AuthorizationCeremonyConflict

    def require_candidate(self, proof, scope, validation):
        self._require(proof, scope, _CandidateEquality)
        if type(validation) is not OAuthRefreshValidation:
            raise AuthorizationCeremonyConflict
        metadata = OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"])
        if (
            validation.payload["operation_id"] != proof.operation_id
            or metadata.payload["operation_id"] != proof.operation_id
            or metadata.payload["authorization_id"] != self._authorization_id
            or metadata.digest != proof.metadata_digest
        ):
            raise AuthorizationCeremonyConflict


class _Dependencies:
    """Exact preloaded witnesses for one apply; these methods perform no I/O."""

    def __init__(self, state, event, grant):
        self.state, self.event, self.grant = state, event, grant

    def _reservation(self, operation_id):
        if (
            self.event.event_type == OPERATION_RESERVED_EVENT
            and self.event.payload["operation_id"] == operation_id
        ):
            return self.event
        return self.state.reservations.get(operation_id)

    def _require_single_identity(self, operation):
        # The owner checks the exact connection/profile coordinate before append;
        # the new head's unique key and operation PK enforce concurrent writers.
        if operation.payload["authorization_id"] != self.event.payload["authorization_id"]:
            raise AuthorizationCeremonyUnavailable

    def _effect_reservation_ids(self, effect_id):
        if (
            self.event.event_type == EFFECT_RESERVED_EVENT
            and self.event.payload["effect_id"] == effect_id
        ):
            return (self.event.id,)
        event = self.state.effects[1].get(effect_id)
        return () if event is None else (event.id,)

    def _require_refresh_grant(self, *, authority, revision=None, before_sequence=None):
        if self.grant != (authority, revision, before_sequence):
            raise AuthorizationCeremonyUnavailable
        return revision


class CurrentCeremonyProjection:
    def __init__(self, journal, *, read, write, event, bind, dialect):
        self._journal, self._read, self._write = journal, read, write
        self._event, self._bind, self._dialect = event, bind, dialect
        self._scope, self._depth, self._entries = None, 0, {}
        self._observed_phase, self._observed_authority = None, None
        self._source_phase = None
        self._observed_inputs = None
        self._observed_idle = None
        self._observed_used_subjects = set()
        self._observed_evidence = None
        from branespace.data_layer.authorization_journal.ceremony.projection.graph import (
            CurrentCeremonyGraph,
        )

        self._graph = CurrentCeremonyGraph(journal, read=read, bind=bind, dialect=dialect)

    def _reducer(self, authorization_id, state=None):
        return CeremonyReducer(
            authorization_id,
            rules=self._journal,
            dependencies=None,
            graph=None,
            state=state,
        )

    def _entry(self, authorization_id=None, operation_id=None, *, resource_source=False, **selectors):
        self._require_observed_scope()
        for auth, entry in self._entries.items():
            state = entry.reducer.state()
            if authorization_id is not None and authorization_id != auth:
                continue
            if selectors.get("connection_id") is not None:
                initial = state.authorization_event
                if initial is None:
                    continue
                value = initial.payload["operation_record"]
                if (value["connection_id"], value["authorization_profile_id"]) != (
                    selectors["connection_id"],
                    selectors.get("profile_id"),
                ):
                    continue
            if selectors.get("binding_digest") is not None:
                pointer = state.publications[3]
                if pointer is None or pointer["binding_digest"] != selectors["binding_digest"]:
                    continue
            if operation_id is not None and operation_id not in state.operations:
                continue
            if (
                selectors.get("effect_id") is not None
                and selectors["effect_id"] not in state.effects[0]
            ):
                continue
            if (
                selectors.get("custody_id") is not None
                and selectors["custody_id"] not in state.custody[0]
            ):
                continue
            return auth, entry
        if self._observed_phase is not None:
            # A phase has a closed exact closure. A miss is not permission to
            # query another head or silently reconstruct older state.
            raise AuthorizationCeremonyUnavailable
        reusable, closure = prompt_current(
            self, authorization_id, operation_id, resource_source=resource_source, **selectors,
        )
        if reusable:
            if closure is None:
                return authorization_id, None
            auth, state, rows = closure.authorization_id, closure.state, closure.rows
        else:
            rows, events, graph_facts = current_records(self, authorization_id, operation_id, **selectors)
            if not rows[schema.HEAD]:
                return authorization_id, None
            auth = next(iter(rows[schema.HEAD]))
            state = codec.decode_state(rows, events, authorization_id=auth)
            self._graph.validate(state, facts=graph_facts)
        entry = _Entry(self._reducer(auth, state), rows)
        if self._depth or self._source_phase is not None:
            prior = self._entries.get(auth)
            if prior is not None and prior.dirty:
                raise AuthorizationCeremonyUnavailable
            self._entries[auth] = entry
        return auth, entry

    def current(
        self,
        authorization_id=None,
        operation_id=None,
        *,
        connection_id=None,
        profile_id=None,
        effect_id=None,
        custody_id=None,
        binding_digest=None,
        resource_source=False,
    ):
        with (
            nullcontext()
            if self._depth or self._observed_phase is not None or self._source_phase is not None
            else self._journal._snapshot()
        ):
            auth, entry = self._entry(
                authorization_id,
                operation_id,
                connection_id=connection_id,
                profile_id=profile_id,
                effect_id=effect_id,
                custody_id=custody_id,
                resource_source=resource_source,
                **({"binding_digest": binding_digest} if binding_digest is not None else {}),
            )
            if entry is None:
                return None
            # A valid internal prefix may be persisted with complete=0, but it
            # cannot become an externally observed current result before finish.
            entry.reducer.finish()
            return AuthorizationCurrentFacts.from_state(auth, entry.reducer.state())

    def require_identity(self, operation):
        value = operation.payload
        current = self.current(
            connection_id=value["connection_id"],
            profile_id=value["authorization_profile_id"],
        )
        if current is not None and current.authorization_id != value["authorization_id"]:
            raise AuthorizationCeremonyConflict

    def run_callback(self, scope, callback, *args, **kwargs):
        transactions = self._journal._transactions
        from branespace.data_layer.authorization_journal.phase.closed import closed_phase
        from branespace.data_layer.transactions.phase import (
            StorageObservationPhase,
            closed_writer_lifetime_active,
        )

        if closed_phase(transactions._storage_phase):
            return transactions._storage_phase.run_internal(scope, callback, args, kwargs)
        if scope is None:
            phase = transactions._storage_phase
            if type(phase) is not StorageObservationPhase or phase.scope is not None:
                raise AuthorizationCeremonyUnavailable
            checkpoint = phase.checkpoint(None)
            try:
                return callback(*args, **kwargs)
            finally:
                phase.require_unchanged(None, checkpoint)
        owner = (
            transactions._closed_writer_lifetime
            if closed_writer_lifetime_active(transactions, scope) else None
        )
        checkpoint = transactions.phase_checkpoint(scope)
        if owner is not None:
            if owner._command_phase is transactions._storage_phase:
                owner.observe_command(checkpoint)
            owner.suspend()
        try:
            return callback(*args, **kwargs)
        finally:
            transactions.require_phase_unchanged(scope, checkpoint)
            if owner is not None:
                owner.resume()

    def effect_inspection_boundary(self):
        from branespace.data_layer.authorization_journal.phase.closed import closed_phase

        if closed_phase(self._observed_phase):
            self._require_observed_scope()
            return nullcontext()
        return self._journal._snapshot()

    @staticmethod
    def accepts_evidence(value, kind):
        expected = {
            "result": _ResultEquality,
            "custody": _CustodyEquality,
            "candidate": _CandidateEquality,
        }
        return callable(value) or type(value) is expected[kind]

    def run_result_evidence(self, scope, required, invocation, trace):
        if callable(required):
            return self.run_callback(scope, required, invocation, trace, scope)
        if self._observed_evidence is None:
            raise AuthorizationCeremonyUnavailable
        self._observed_evidence.require_result(
            required, scope, invocation, trace["private_result_commitment_digest"]
        )

    def run_custody_evidence(self, scope, required, expected, successor, evidence_digest):
        if callable(required):
            return self.run_callback(scope, required, expected, successor, evidence_digest, scope)
        if self._observed_evidence is None:
            raise AuthorizationCeremonyUnavailable
        self._observed_evidence.require_custody(
            required, scope, expected, successor, evidence_digest
        )

    def run_candidate_evidence(self, scope, required, validation):
        if callable(required):
            return self.run_callback(scope, required, validation, scope)
        if self._observed_evidence is None:
            raise AuthorizationCeremonyUnavailable
        self._observed_evidence.require_candidate(required, scope, validation)

    def _acknowledge(self):
        self._journal._transactions.accept_phase_owned_writes(self._scope)

    def _require_observed_scope(self, phase=None):
        phase = phase or self._observed_phase
        if phase is None:
            return
        if (
            self._journal._transactions._storage_phase is not phase
            or phase.session._connection is not self._journal._db
            or phase.session.transactions is not self._journal._transactions
        ):
            raise AuthorizationCeremonyUnavailable
        # Pure getters do not reacquire native SQL witnesses. Entry, command
        # boundaries, callbacks and exit check mutation; no effect occurs here.
        phase.require_scope(phase.scope)

    @contextmanager
    def observed_facts(self, facts):
        """Use one acquired closure until its owning storage phase ends.

        No network, vault or other external effect may occur inside this
        context. Results become usable only after the outer phase confirms its
        committed frontier. Unexpected local DML aborts before that release.
        """
        from branespace.data_layer.authorization_journal.phase.closed import closed_phase
        from branespace.data_layer.authorization_journal.phase.facts import CeremonyPhaseFacts
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        phase = self._journal._transactions._storage_phase
        if (
            type(facts) is not CeremonyPhaseFacts
            or not (type(phase) is StorageObservationPhase or closed_phase(phase))
            or facts.storage_observation is not phase.observation
            or self._depth
            or self._entries
            or self._observed_phase is not None
            or self._source_phase is not None
            or phase.session._connection is not self._journal._db
            or phase.session.transactions is not self._journal._transactions
        ):
            raise AuthorizationCeremonyUnavailable
        if phase.scope is None:
            phase.finish()
        self._graph.validate(facts.state, facts=facts.graph_facts)
        reducer = self._reducer(facts.authorization_id, facts.state)
        reducer.finish()
        rows = {
            table: {key: dict(row) for key, row in values.items()}
            for table, values in facts.rows.items()
        }
        self._entries = {facts.authorization_id: _Entry(reducer, rows)}
        self._observed_phase, self._observed_authority = phase, facts.authority
        self._observed_inputs = facts.inputs
        self._observed_idle = facts.idle
        self._observed_used_subjects = set()
        self._observed_evidence = (
            _RefreshEvidenceBuilder(self, phase, facts.authorization_id)
            if phase.scope is not None
            else None
        )
        try:
            with self.mutation(phase.scope) if phase.scope is not None else nullcontext():
                yield self._observed_evidence
                # Writer mutation checks entry and exit itself. Only the pure
                # graph/reducer preparation precedes that entry; nothing runs
                # between this yield and its exit check.
                if phase.scope is None:
                    phase.finish()
        finally:
            self._entries = {}
            self._observed_phase, self._observed_authority = None, None
            self._observed_inputs = None
            self._observed_idle = None
            self._observed_used_subjects = set()
            self._observed_evidence = None

    @contextmanager
    def observed_source_facts(self, facts):
        """Share only the source acquired by this exact short storage phase.

        The ceremony remains independently read and reduced. Its mutations and
        participant boundaries still check the phase's native write witness.
        """
        from branespace.data_layer.authorization_journal.phase.source_observation import (
            SourcePhaseFacts,
        )
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        phase = self._journal._transactions._storage_phase
        if (
            type(facts) is not SourcePhaseFacts
            or type(phase) is not StorageObservationPhase
            or facts.observation is not phase.observation
            or self._observed_phase is not None
            or self._source_phase is not None
            or self._depth
            or self._entries
            or phase.session._connection is not self._journal._db
            or phase.session.transactions is not self._journal._transactions
        ):
            raise AuthorizationCeremonyUnavailable
        facts.require_issued()
        phase.require_scope(phase.scope)
        self._source_phase, self._observed_inputs = phase, facts.inputs
        try:
            # Retain decoded state within the already-owned snapshot. Each
            # journal command keeps its own reducer/rollback boundary; this
            # context adds neither a nested mutation nor another native check.
            # The enclosing observation phase checks all application work at
            # exit, including writes after the final journal command.
            yield
        finally:
            self._source_phase, self._observed_inputs = None, None
            self._entries = {}

    def observed_connection(self, connection_id):
        """Use the exact acquired active connection only within its owning phase."""
        if self._observed_phase is None and self._source_phase is None:
            return None
        self._require_observed_scope(self._source_phase)
        inputs = self._observed_inputs
        if (
            type(inputs) is not CurrentSourceInputs
            or type(inputs.connection) is not ConnectionRecord
            or inputs.connection.connection_id != connection_id
            or inputs.connection.status is not ConnectionStatus.ACTIVE
            or type(inputs.connection_revision) is not int
            or not 0 < inputs.connection_revision < 2**63
        ):
            raise AuthorizationCeremonyUnavailable
        return inputs.connection, inputs.connection_revision

    def observed_resources_idle(self, binding_digest, *, replacement=False):
        if self._observed_phase is None:
            return False
        self._require_observed_scope()
        if self._observed_idle is None or self._observed_idle.binding_digest != binding_digest:
            raise AuthorizationCeremonyUnavailable
        self._observed_idle.require_idle(replacement=replacement)
        return True

    def observed_refresh_grant(self, **kwargs):
        if self._observed_phase is None:
            return None
        self._require_observed_scope()
        if self._observed_authority is None:
            raise AuthorizationCeremonyUnavailable
        return self._observed_authority.require_grant(**kwargs)

    def observed_recipient_current(self, binding_digest):
        if self._observed_phase is None:
            return False
        self._require_observed_scope()
        if (
            self._observed_authority is None
            or self._observed_authority.binding_digest != binding_digest
        ):
            raise AuthorizationCeremonyUnavailable
        return True

    def require_audit_boundary(self):
        # Historical replay resolves grants at historical event sequences. A
        # current phase's authority must never stand in for those witnesses.
        if self._observed_phase is not None or self._source_phase is not None:
            raise AuthorizationCeremonyUnavailable

    def source_inputs(self, *, connection_id, registration_id, selection_id, source_id=None,
                      catalog_coordinate=None):
        from branespace.data_layer.authorization_journal.source.inputs import (
            InputRoots,
            catalog_rows_key,
            load_current_inputs,
        )

        # This fresh acquisition is for ordinary callers. Closed phases must
        # consume their supplied facts and may not issue additional queries.
        if self._observed_phase is not None:
            raise AuthorizationCeremonyUnavailable
        roots = InputRoots(connection_id, registration_id, selection_id, source_id)
        with self._journal._snapshot():
            read = self._read
            recipient_rows = None
            if catalog_coordinate is not None:
                from branespace.data_layer.transactions.canonical_commands import (
                    eligible_fixed_observation,
                    read_phase_authority,
                )
                from branespace.data_layer.transactions.observations import (
                    fixed_writer_reads_excluded,
                )
                from branespace.data_layer.transactions.phase import StorageObservationPhase

                from .access import ProjectionAccess, ordinary_projection

                if (getattr(read, "__func__", None) is ProjectionAccess.read
                        and ordinary_projection(self._journal, dialect=self._dialect, event=self._event)):
                    transactions = self._journal._transactions
                    phase = getattr(transactions, "_storage_phase", None)
                    if (phase is not None and (type(phase) is StorageObservationPhase
                            or eligible_fixed_observation(transactions) is phase)
                            and phase.session._connection is self._journal._db
                            and (phase.scope is None or fixed_writer_reads_excluded(phase.session))):
                        cut = phase.read_checkpoint(phase.scope)
                        recipient_rows = []
                    def read(statement, parameters, maximum):
                        key = catalog_rows_key(self._dialect, statement, parameters, maximum)
                        return read_phase_authority(
                            self._journal._transactions, self._journal._db, key,
                            lambda: self._read(statement, parameters, maximum),
                        )
            value = load_current_inputs(
                roots, read=read, event=self._event, bind=self._bind, dialect=self._dialect,
                catalog_coordinate=catalog_coordinate,
                **({} if recipient_rows is None else {"recipient_rows": recipient_rows}),
            )
            if recipient_rows:
                phase.require_read_unchanged(phase.scope, cut)
                binding, row = recipient_rows[0]
                observed = read_phase_authority(transactions, self._journal._db,
                    ("oauth_recipient_rejection", self._dialect, binding), lambda: row)
                if observed != row:
                    raise AuthorizationCeremonyUnavailable
            return value

    @contextmanager
    def mutation(self, scope):
        phase = self._journal._transactions._storage_phase
        if phase is not None:
            # A later journal append must not acknowledge an unrelated write
            # that preceded this command and invalidated its acquired inputs.
            phase.require_scope(scope)
            phase.finish()
        if self._observed_phase is not None:
            self._require_observed_scope()
            self._observed_phase.finish()
        if self._depth and self._scope is not scope:
            raise AuthorizationCeremonyConflict
        saved = {
            key: (
                entry.reducer.state(),
                {table: dict(rows) for table, rows in entry.rows.items()},
                entry.dirty,
                entry.complete_inventory,
            )
            for key, entry in self._entries.items()
        }
        saved_subjects = set(self._observed_used_subjects)
        self._scope, self._depth = scope, self._depth + 1
        try:
            yield
            if self._observed_phase is not None:
                self._observed_phase.finish()
            if self._depth == 1:
                for entry in self._entries.values():
                    if entry.dirty:
                        entry.reducer.finish()
                        after = codec.encode_state(entry.reducer.state(), complete=True)
                        self._persist(entry.rows, after)
                        entry.rows = after
                self._acknowledge()
        except BaseException:
            from branespace.data_layer.authorization_journal.phase.closed import closed_phase

            if closed_phase(phase) and phase._whole_command:
                phase._command_failed = True
            self._observed_used_subjects = saved_subjects
            self._entries = {
                key: _Entry(self._reducer(key, state), rows, dirty, complete_inventory)
                for key, (state, rows, dirty, complete_inventory) in saved.items()
            }
            raise
        finally:
            self._depth -= 1
            if not self._depth:
                self._scope = None
                if self._source_phase is None:
                    self._entries = {}

    def append(self, kind, payload):
        from branespace.data_layer.authorization_journal.phase.closed import closed_phase

        if not self._depth:
            raise AuthorizationCeremonyUnavailable
        auth = identity(payload["authorization_id"])
        _, entry = self._entry(auth)
        if entry is None:
            if kind != OPERATION_RESERVED_EVENT:
                raise AuthorizationCeremonyUnavailable
            entry = _Entry(self._reducer(auth), {table: {} for table in schema.COLUMNS})
            self._entries[auth] = entry
        before = entry.reducer.state()
        if kind == OPERATION_RESERVED_EVENT:
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
                replay_operation_event,
            )

            operation = replay_operation_event(None, kind, payload).record
            self.require_identity(operation)
            operation_kind = operation.payload["operation_kind"]
        elif kind == REQUESTED:
            operation_kind = "disconnect"
        else:
            operation_kind = before.operations[payload["operation_id"]].state.kind
        if operation_kind == "disconnect" and kind != REQUESTED and not entry.complete_inventory:
            # Disconnect proves deletion of every generation, including old
            # proven-deleted custody. This explicit inventory operation must
            # never pretend a bounded refresh closure is the complete inventory.
            if entry.dirty:
                raise AuthorizationCeremonyUnavailable
            full_state = self._audit_state(auth)
            if full_state is None:
                raise AuthorizationCeremonyUnavailable
            entry.reducer = self._reducer(auth, full_state)
            entry.rows = codec.encode_state(full_state)
            entry.complete_inventory = True
            before = full_state
        self._require_unused_identity(kind, payload)
        event = self._journal._events.append(
            event_type=kind,
            source=OPERATION_EVENT_SOURCE,
            actor_id="ai.branespace.core.connections"
            if operation_kind == "refresh"
            else "local.node.operator",
            payload=payload,
        )
        grant = self._grant(before, event, operation_kind)
        entry.reducer.use_dependencies(_Dependencies(before, event, grant))
        entry.reducer.apply(event)
        after_state = entry.reducer.state()
        self._graph.introduce(before, after_state)
        # The closed executor exposes only its private reducer until the outer
        # command finishes. Persist that command's final projection once, using
        # the original rows as the exact CAS predecessor. Generic callbacks keep
        # their existing visible-prefix/savepoint behavior.
        if not closed_phase(self._observed_phase):
            after = codec.encode_state(after_state, complete=False)
            self._persist(entry.rows, after)
            entry.rows = after
        entry.dirty = True
        self._acknowledge()
        return event

    def _require_unused_identity(self, kind, payload):
        creating = kind in (
            OPERATION_RESERVED_EVENT,
            EFFECT_RESERVED_EVENT,
            CUSTODY_RESERVED,
            REQUESTED,
        ) or (kind == APPROVAL_TRANSITIONED_EVENT and payload["expected_revision"] == 0)
        if not creating:
            return
        subject = identity(payload["subject_id"])
        if self._observed_phase is not None:
            self._require_observed_scope()
            if (
                self._observed_authority is None
                or subject not in self._observed_authority.absent_subjects
                or subject in self._observed_used_subjects
            ):
                raise AuthorizationCeremonyConflict
            self._observed_used_subjects.add(subject)
            return
        sql = queries._bound(
            "SELECT id FROM events WHERE oauth_ceremony_subject_id="
            + self._bind("subject")
            + " ORDER BY sequence",
            1,
            self._dialect,
        )
        if self._read(sql, {"subject": subject}, 1):
            raise AuthorizationCeremonyConflict

    def _grant(self, state, event, operation_kind):
        if operation_kind != "refresh":
            return None
        kind, value = event.event_type, event.payload
        needed = (
            kind in EFFECT_EVENT_FIELDS
            and (
                kind != EFFECT_TRACED_EVENT
                or value["trace_record"]["terminal_state"] == "succeeded"
            )
        ) or (
            kind in PUBLICATION_EVENTS
            and (kind != QUARANTINE_RECORDED or value["outcome"] != "outcome_unknown")
        )
        if not needed:
            return None
        effect = (
            value["invocation_record"]
            if kind == EFFECT_RESERVED_EVENT
            else next(
                item.record.payload
                for item in state.effects[0].values()
                if item.record.payload["operation_id"] == value["operation_id"]
            )
        )
        grant = effect["authority_scope"], effect["grant_event_revision"], event.sequence
        observed = self._journal._require_refresh_grant(
            authority=grant[0],
            revision=grant[1],
            before_sequence=grant[2],
        )
        if observed != grant[1]:
            raise AuthorizationCeremonyUnavailable
        return grant

    def _persist(self, before, after):
        from branespace.data_layer.authorization_journal.phase.closed import closed_phase

        # Entity writes precede the head CAS. Any conflict rolls back the whole
        # canonical append, graph introduction and projection in its owning
        # savepoint, or the whole transaction of a fixed callback-free command.
        for table in (*tuple(t for t in schema.COLUMNS if t != schema.HEAD), schema.HEAD):
            if set(before[table]) - set(after[table]):
                raise AuthorizationCeremonyUnavailable
            if table == schema.CUSTODY and closed_phase(self._observed_phase):
                changes = tuple(
                    (before[table].get(key), row) for key, row in after[table].items()
                    if before[table].get(key) != row
                )
                if len(changes) == 2:
                    from branespace.data_layer.authorization_journal.ceremony.commands.completion_write import (
                        update_publication_custody,
                    )

                    update_publication_custody(self, changes)
                    continue
            for key, row in after[table].items():
                old = before[table].get(key)
                if old == row:
                    continue
                columns = schema.COLUMNS[table]
                parameters = {"new_" + name: row[name] for name in columns}
                if old is None:
                    sql = (
                        "INSERT INTO "
                        + table
                        + " ("
                        + ",".join(columns)
                        + ") VALUES ("
                        + ",".join(self._bind("new_" + name) for name in columns)
                        + ")"
                    )
                else:
                    predicates = []
                    for name in columns:
                        if old[name] is None:
                            predicates.append(name + " IS NULL")
                        else:
                            parameters["old_" + name] = old[name]
                            predicates.append(name + "=" + self._bind("old_" + name))
                    sql = (
                        "UPDATE "
                        + table
                        + " SET "
                        + ",".join(name + "=" + self._bind("new_" + name) for name in columns)
                        + " WHERE "
                        + " AND ".join(predicates)
                    )
                if self._write(sql, parameters) != 1:
                    raise AuthorizationCeremonyConflict

    def _audit_state(self, authorization_id, *, repair=False):
        self.require_audit_boundary()
        return self._journal._audit_state(authorization_id, repair=repair)

    def _disconnect_inventory(self, authorization_id):
        """Own a full pre-callback reducer, without retaining callback authority."""
        from branespace.data_layer.transactions.observations import detached

        self.require_audit_boundary()
        if self._depth != 1 or self._scope is None:
            raise AuthorizationCeremonyUnavailable
        transactions = self._journal._transactions
        if self._journal._read_scope is not None:
            transactions.require_active_for_connection(
                self._journal._read_scope, connection=self._journal._db
            )
        checkpoint = transactions.phase_checkpoint(self._scope)
        _, entry = self._entry(authorization_id)
        if entry is None or entry.dirty or entry.complete_inventory:
            raise AuthorizationCeremonyUnavailable
        state = self._audit_state(authorization_id)
        if state is None:
            raise AuthorizationCeremonyUnavailable
        transactions.require_phase_unchanged(self._scope, checkpoint)
        entry.reducer = self._reducer(authorization_id, state)
        entry.rows = codec.encode_state(state)
        entry.complete_inventory = True
        return detached(entry.reducer.finish())

    def _confirm_disconnect_inventory(self, authorization_id):
        """Reacquire complete proof after owned DML in the original snapshot.

        A pre-callback writer witness covers only this native connection. Raw
        writes on another connection may have committed before our first Event.
        Keep this independent full replay and compare it with the private reducer.
        Visibility follows native isolation, including MySQL REPEATABLE READ.
        The fixed projector owns each new graph record; this proof never repairs.
        """
        if self._depth != 1 or self._scope is None:
            raise AuthorizationCeremonyUnavailable
        _, entry = self._entry(authorization_id)
        if entry is None or not entry.complete_inventory or not entry.dirty:
            raise AuthorizationCeremonyUnavailable
        expected = entry.reducer.finish()
        current = self._journal._read(authorization_id)[0]
        if current != expected:
            raise AuthorizationCeremonyUnavailable
        return current

    def rebuild(self, authorization_id):
        if not self._depth:
            raise AuthorizationCeremonyUnavailable
        identity(authorization_id)
        state = self._audit_state(authorization_id, repair=True)
        if state is None:
            raise AuthorizationCeremonyUnavailable
        for table in reversed(tuple(schema.COLUMNS)):
            count = self._write(
                "DELETE FROM " + table + " WHERE authorization_id=" + self._bind("auth"),
                {"auth": authorization_id},
            )
            if type(count) is not int or count < 0:
                raise AuthorizationCeremonyUnavailable
        rows = codec.encode_state(state)
        self._persist({table: {} for table in schema.COLUMNS}, rows)
        self._entries[authorization_id] = _Entry(self._reducer(authorization_id, state), rows)
        self._acknowledge()
