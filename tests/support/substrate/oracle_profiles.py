"""Partial native profile composition for tests, not an admitted Core provider."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.support.substrate.oracle import OracleFixture


class OracleProfileFixtureProvider:
    def __init__(self, fixture):
        self.fixture = fixture

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.oracle.agents.profiles.model_only import (
            OracleAgentRunCompositionPresetStore,
        )
        from branespace.data_layer.oracle.models.embedding_presets import (
            OracleModelEmbeddingTargetPresetStore,
        )

        with self.fixture.session() as session:
            connection, transactions = session.connection, session.transactions
            session.presets = OracleAgentRunCompositionPresetStore(connection, transactions)
            session.embedding_presets = OracleModelEmbeddingTargetPresetStore(
                connection, transactions
            )

            def require_participants(scope=None):
                for name in ("events", "presets", "embedding_presets"):
                    participant = getattr(session, name)
                    if (
                        participant._connection is not connection
                        or participant._transactions is not transactions
                    ):
                        raise TransactionScopeError("A profile test participant is foreign.")
                if scope is not None:
                    transactions.require_active(scope)

            @contextmanager
            def transaction():
                if readonly:
                    raise TransactionScopeError("The profile test session is read-only.")
                require_participants()
                with transactions.transaction() as scope:
                    yield scope

            @contextmanager
            def read_snapshot():
                require_participants()
                with transactions.read_snapshot():
                    yield

            session.require_participants = require_participants
            session.transaction = transaction
            session.read_snapshot = read_snapshot
            yield session


def prepare_profiles(test):
    import tempfile
    from pathlib import Path

    class Fixture(OracleFixture):
        @classmethod
        def addClassCleanup(cls, cleanup):
            test.addCleanup(cleanup)

    Fixture.setUpClass()
    test.native = Fixture()
    test.provider = test.storage = OracleProfileFixtureProvider(test.native)
    test.home = Path(test.enterContext(tempfile.TemporaryDirectory())) / "absent"


class OracleSequentialFixtureProvider:
    """Compose native profile and direct-turn ports without worker authorization."""

    def __init__(self, fixture):
        self.fixture = fixture

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.oracle.agents.profiles.revisions import (
            OracleSequentialPresetRevisionUse,
        )
        from branespace.data_layer.oracle.agents.profiles.sequential import (
            OracleSequentialAgentRunCompositionPresetStore,
        )
        from tests.support.substrate.oracle_turns import OracleTurnFixtureProvider

        with OracleTurnFixtureProvider(self.fixture).session(readonly=readonly) as session:
            connection, transactions = session.connection, session.transactions
            session.sequential_presets = OracleSequentialAgentRunCompositionPresetStore(
                connection, transactions, legacy_only=True
            )
            session.agent_profile_presets = OracleSequentialAgentRunCompositionPresetStore(
                connection, transactions
            )
            session.sequential_revision_use = OracleSequentialPresetRevisionUse(
                connection, transactions, turns=session.turns, history=session.history
            )
            original_require, original_snapshot, original_transaction = (
                session.require_participants,
                session.read_snapshot,
                session.transaction,
            )

            def require_participants(scope=None):
                original_require(scope)
                for participant in (
                    session.sequential_presets,
                    session.agent_profile_presets,
                    session.sequential_revision_use,
                ):
                    if (
                        participant._connection is not connection
                        or participant._transactions is not transactions
                    ):
                        raise TransactionScopeError(
                            "A sequential profile test participant is foreign."
                        )

            @contextmanager
            def transaction():
                require_participants()
                with original_transaction() as scope:
                    yield scope

            @contextmanager
            def read_snapshot():
                require_participants()
                with original_snapshot():
                    yield

            session.require_participants = require_participants
            session.transaction = transaction
            session.read_snapshot = read_snapshot
            yield session


def prepare_sequential(test):
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )
    from tests.support.substrate.oracle_turns import prepare_turns

    prepare_turns(test)
    test.provider = test.storage = OracleSequentialFixtureProvider(test.native)
    with test.storage.session() as session, session.transaction() as scope:
        initialize_local_identity_in_session(session, scope=scope)


def queue_profile_turn(test, saved):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from uuid import uuid4

    from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
    from branespace.app.services.agents.sessions.personal.acceptance import record_queued_turn
    from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
        FUNCTION_TOOLS_PROFILE,
    )
    from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnSelection
    from branespace.kernel.domain.substrate.objects import ObjectId

    conversation = create_session(
        app_home=test.home,
        storage_provider=test.storage,
        clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
        authority_scope="oracle-profile-proof",
        idempotency_key=str(uuid4()),
        actor_id="local.node.operator",
        origin="local.http",
    ).session.session_id
    selection = AgentSessionTurnSelection(
        saved.preset_id,
        saved.revision,
        saved.document.display_name,
        saved.document.agent_provider_id,
        saved.document.agent_provider_plugin_id,
        saved.document.model_provider_id,
        saved.document.model_provider_plugin_id,
        saved.document.model_id,
    )
    with test.storage.session() as session, session.transaction() as scope:
        return record_queued_turn(
            registry=session.service,
            transaction_scope=scope,
            events=session.events,
            turns=session.turns,
            session_id=conversation,
            selection=selection,
            conversation_authority_selection=selection,
            stored_input=SimpleNamespace(object_id=ObjectId("a" * 64), size_bytes=12),
            execution_profile=FUNCTION_TOOLS_PROFILE,
            origin="local.http",
            actor_id="local.node.operator",
            timestamp="2026-10-06T12:00:00.000Z",
        )


def cancel_profile_turn(session, turn, *, fault=None):
    from branespace.kernel.domain.agents.sessions.session_turns import (
        AGENT_SESSION_TURN_EVENT_SOURCE,
        turn_event_payload,
    )

    payload = dict(
        turn_id=turn.turn_id,
        conversation_id=turn.conversation_id,
        previous_revision=turn.revision,
        reason_code="operator_cancelled",
        dispatched=False,
    )
    source, actor, kind = AGENT_SESSION_TURN_EVENT_SOURCE, "local.node.operator", "cancelled"
    if fault == "wrong_source":
        source = "invalid.fixture.source"
    elif fault == "wrong_actor":
        actor = "invalid.fixture.actor"
    elif fault == "wrong_revision":
        payload["previous_revision"] += 1
    elif fault == "incomplete":
        del payload["conversation_id"]
    elif fault == "no_dispatch":
        kind = "failed"
    elif fault is not None:
        raise ValueError(fault)
    event = session.events.append(
        event_type="kernel.conversation.turn." + kind,
        source=source,
        actor_id=actor,
        payload=turn_event_payload(payload),
    )
    if fault is not None:
        return
    return session.turns.mark_cancelled(
        turn_id=turn.turn_id,
        expected_revision=turn.revision,
        expected_state=turn.state,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp="2026-10-06T12:01:00.000Z",
    )
