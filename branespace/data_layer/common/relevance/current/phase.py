"""Exact projection facts and confirmation under the selected phase owner."""

from contextlib import closing, contextmanager, nullcontext
from threading import get_ident

from branespace.data_layer.common.transactions.admission import require_physical_schema
from branespace.data_layer.common.transactions.fact_readers import decode_heads, identity_value
from branespace.data_layer.common.transactions.fact_retention import GRANT_KEYS
from branespace.data_layer.common.transactions.phase import require_observation
from branespace.data_layer.common.transactions.query_parts import admitted_records
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity
from branespace.kernel.ports.relevance.projection_current import (
    ProjectionOperationCurrentFacts,
    ProjectionOperationCurrentRequest,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from .components import MAX_CURRENT_ROWS, CurrentComponents


class _CurrentFactsReader:
    """Native fact construction shared by the two exact host consumers."""

    def __init__(self, session, request, dialect):
        revision, history = session._expected_revision, session._expected_history
        identity = revision.identity if revision is not None else history.identity
        if type(identity) is not CoreStoreIdentity:
            raise ValueError("Projection current facts require captured storage pins.")
        self.pins = identity, revision, history
        self.request = request
        self.components = CurrentComponents(
            dialect, facts=getattr(session, "_fact_components", None)
        )
        self.retention = getattr(session, "_fact_retention_scope", None)
        self.confirmation_retention = None
        self.material = None
        if request.material is not None:
            from .material import TextMaterialComponents

            if history is None or history.transition_event_id is not None:
                raise ValueError("Projection text material requires its initial-history reader.")
            request.material.__post_init__()
            self.material = TextMaterialComponents(dialect)

    def read(self, connection, *, cursor=None, retention=None):
        components = self.components
        identity, revision, history = self.pins
        retention = self.retention if retention is None else retention
        known_identity = known_grant = None
        parts = []
        if retention is not None:
            known_identity = retention.known("identity")
            known_grant = (
                None if self.request.grant is None else retention.known(self.request.grant)
            )
            parts.extend(
                (
                    components.head_parts(identity=True, grant=self.request.grant),
                    components.identity_parts(
                        known_revision=-1 if known_identity is None else known_identity.head[0]
                    ),
                    components.operation_parts(
                        self.request,
                        known_grant_head=(
                            None
                            if self.request.grant is None
                            else (-1, -1)
                            if known_grant is None
                            else known_grant.head
                        ),
                    ),
                )
            )
        else:
            parts.extend((components.identity_parts(), components.operation_parts(self.request)))
        if self.material is not None:
            parts.extend(self.material.parts(self.request.material))
        records = admitted_records(
            components,
            history=history,
            cursor=cursor,
            parts=parts,
            maximum_rows=MAX_CURRENT_ROWS,
            read=lambda sql, values: components.read(connection, sql, values),
        )
        groups = {
            name: [] for name in ("storage", "identity", "operation", "retention", "material")
        }
        for row in records:
            role = row["record_role"]
            if type(role) is not str or (group := role.partition("_")[0]) not in groups:
                raise ValueError("Projection acquisition returned unexpected evidence.")
            groups[group].append(row)
        observation = components.storage_decode(
            groups["storage"],
            expected_identity=identity,
            expected_revision=revision,
            expected_history=history,
            cursor=cursor,
        )
        require_physical_schema(connection, observation)
        require_observation(observation, identity=identity, revision=revision, history=history)
        if retention is None:
            identity_fact = components.identity_decode(groups["identity"])
            operation = components.operation_decode(groups["operation"], self.request)
        else:
            identity_head, grant_head = decode_heads(
                groups["retention"],
                identity=True,
                grant=self.request.grant,
            )
            identity_fact = identity_value(
                retention,
                identity_head,
                known_identity,
                groups["identity"],
                components.identity_decode,
            )
            retained_grant = (
                known_grant.value
                if known_grant is not None and known_grant.head == grant_head
                else None
            )
            operation = components.operation_decode(
                groups["operation"],
                self.request,
                retained_grant=retained_grant,
            )
            if self.request.grant is not None:
                if grant_head is None and operation["grant"] is not None:
                    raise ValueError("Canonical scoped permission has no protected revision head.")
                if grant_head is not None and operation["grant"] is not None:
                    retention.remember(
                        self.request.grant,
                        grant_head,
                        (operation["grant"], operation["grant_revision"]),
                    )
        material = (
            None
            if self.material is None
            else self.material.decode(
                connection,
                groups["material"],
                self.request.material,
                identity_fact,
                components,
            )
        )
        if self.material is None and groups["material"]:
            raise ValueError("Projection operation received unrequested source evidence.")
        facts = ProjectionOperationCurrentFacts(
            identity=identity_fact, material=material, **operation
        )
        record = self.request.record
        if (
            facts.durable is not None
            and facts.durable.job_id != record.job_id
            or facts.job is not None
            and facts.job.id != record.job_id
            or facts.grant is not None
            and (
                self.request.grant is None
                or any(
                    getattr(facts.grant, key) != getattr(self.request.grant, key)
                    for key in GRANT_KEYS
                )
            )
            or facts.frozen is not None
            and (
                facts.frozen.lifecycle_state.value != "outcome_unknown"
                or any(
                    facts.frozen.authorization.payload[name] != record.authorization.payload[name]
                    for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
                )
            )
        ):
            raise ValueError("Projection current evidence belongs to another exact selector.")
        return observation, facts

    def confirmation(
        self, connection, *, dialect, expected_identity, expected_revision, expected_history, cursor
    ):
        if (
            dialect != self.components.dialect
            or (expected_identity, expected_revision) != self.pins[:2]
            or (expected_history is not None and expected_history != self.pins[2])
        ):
            raise ValueError("Projection confirmation belongs to another selected owner.")
        observation, facts = self.read(
            connection, cursor=cursor, retention=self.confirmation_retention
        )
        return observation, (observation, facts)


class CurrentOperationReader(_CurrentFactsReader):
    def __init__(self, session, request, dialect):
        if type(request) is not ProjectionOperationCurrentRequest:
            raise ValueError("Projection operation selectors are unavailable.")
        request.__post_init__()
        super().__init__(session, request, dialect)


class CurrentOperationObservation:
    """Detached facts with one exact native lifetime; never a grant decision."""

    def __init__(self, session, scope, reader, facts, planning_readers=None):
        self.request = reader.request
        self._session, self._scope, self._reader = session, scope, reader
        self._phase = session.transactions._storage_phase
        self._facts_witness = self._phase._accepted
        self._facts = facts
        self._thread, self._active, self._completed = get_ident(), True, False
        self._planning_readers = planning_readers

    def _require_current(self):
        if (
            not self._active
            or get_ident() != self._thread
            or self._session.transactions._storage_phase is not self._phase
        ):
            raise TransactionScopeError("Projection facts are outside their owned phase.")
        self._session._require_read_participants()
        self._phase.require_scope(self._scope)

    def read(self):
        self._require_current()
        # Fixed repository commands already materialize a fresh native witness
        # when acknowledging owned writes. Comparing that local value cannot
        # turn every pure identity/grant/Job consumer into another DB command.
        if self._scope is not None and self._phase._accepted != self._facts_witness:
            return self.refresh()
        return self._facts

    def refresh(self):
        self._require_current()
        checkpoint = self._phase.checkpoint(self._scope)
        if checkpoint == self._facts_witness:
            return self._facts
        _, facts = self._reader.read(self._session._connection)
        self._phase.require_unchanged(self._scope, checkpoint)
        self._facts = facts
        self._facts_witness = checkpoint
        return facts

    def unchanged(self):
        return self._completed

    def planning_facts(self, request):
        """Compose fixed raw dependencies without changing this phase's lifetime."""
        from branespace.data_layer.common.relevance.planning.owned import original_planning_readers
        from branespace.kernel.ports.relevance.planning_current import (
            ProjectionPlanningCurrentRequest,
        )

        self._require_current()
        if not original_planning_readers(
            self._session,
            self._planning_readers,
        ):
            return NotImplemented
        if (
            type(request) is not ProjectionPlanningCurrentRequest
            or request.operation != self.request
            or request.history != self._reader.pins[2]
            or request.messages is not None
            or request.connection_type_id is not None
        ):
            raise ValueError("Planning facts differ from their projection read owner.")
        request.__post_init__()
        fixed = self._session.projection_planning_fixed_facts(
            request,
            **({} if self._scope is None else {"scope": self._scope}),
        )
        if fixed is NotImplemented:
            return fixed
        self._require_current()
        current = self.read()
        if any(
            getattr(fixed, name) != getattr(current, name)
            for name in ("durable", "frozen", "job", "abandoned")
        ):
            raise CoreStorageUnavailable("Planning facts changed their operation dependencies.")
        return fixed


@contextmanager
def projection_operation_session(
    provider,
    request,
    *,
    dialect,
    confirmation_factory,
    readonly=False,
    expected_history=None,
    planning_readers=None,
):
    """Adapter-selected entry point; no consumer supplies SQL or driver callbacks."""
    if readonly and confirmation_factory is None:
        raise ValueError("Projection read completion requires independent confirmation.")
    observation = None
    acquired_observation = confirmed_observation = None
    with provider.phase_session(readonly=readonly, expected_history=expected_history) as owner:
        reader = CurrentOperationReader(owner._session, request, dialect)
        acquired = None

        def acquire(session, scope):
            nonlocal acquired, acquired_observation
            current, acquired = reader.read(session._connection)
            acquired_observation = current
            return current, acquired

        with (
            nullcontext(None)
            if confirmation_factory is None
            else closing(confirmation_factory(reader.pins[2]))
        ) as confirmation:

            def confirm(cursor):
                nonlocal confirmed_observation
                retained = reader.retention
                pending = (
                    None
                    if confirmation is None or retained is None
                    else retained.owner.scope(retained.namespace, readonly=True)
                )
                reader.confirmation_retention = pending
                try:
                    # Serialized writers already exclude competing Core writes.
                    # Reacquire their complete dependencies inside that writer;
                    # native guards bracket this read and commit/cleanup still
                    # precede release. Reads and explicitly supplied confirmations
                    # retain their separate observation.
                    current, facts = (
                        reader.read(owner._session._connection, cursor=cursor)
                        if confirmation is None
                        else confirmation.observe_phase(reader.confirmation, cursor=cursor)
                    )
                    if facts != acquired:
                        raise CoreStorageUnavailable("Projection operation dependencies changed.")
                    if pending is not None:
                        pending.publish()
                    confirmed_observation = current
                    return current
                finally:
                    if pending is not None:
                        pending.close()
                    reader.confirmation_retention = None

            with owner.observation_phase(acquire, confirm, writer=not readonly) as result:
                session, scope, facts = result
                observation = CurrentOperationObservation(
                    session, scope, reader, facts, planning_readers
                )
                try:
                    yield session, scope, observation
                    if observation.read() != acquired:
                        raise CoreStorageUnavailable("Projection operation dependencies changed.")
                finally:
                    observation._active = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        if readonly:
            raise CoreStorageUnavailable("Projection operation cleanup is unconfirmed.")
        raise TransactionOutcomeUnknownError("Projection operation cleanup is unconfirmed.")
    if readonly:
        observation._completed = acquired_observation == confirmed_observation
