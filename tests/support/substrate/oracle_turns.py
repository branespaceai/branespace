"""Native turn projection composition; intake/dispatch authority is not simulated."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.support.substrate.oracle_conversations import OracleConversationFixtureProvider


class OracleTurnFixtureProvider:
    def __init__(self, fixture, *, history=None):
        self.fixture, self.history = fixture, history

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.oracle.agents.conversations.turns import (
            OracleAgentSessionTurnStore,
        )
        from branespace.data_layer.oracle.agents.profiles.model_only import (
            OracleAgentRunCompositionPresetStore,
        )

        with OracleConversationFixtureProvider(self.fixture).session(readonly=readonly) as session:
            session.turns = OracleAgentSessionTurnStore(
                session.connection,
                session.transactions,
                session.conversations,
                history=session.history,
                expected_history=self.history,
            )
            session.presets = OracleAgentRunCompositionPresetStore(
                session.connection, session.transactions
            )
            original_require = session.require_participants
            original_snapshot = session.read_snapshot
            original_transaction = session.transaction

            def require_participants(scope=None):
                original_require(scope)
                for participant in (session.turns, session.presets):
                    if (
                        participant._connection is not session.connection
                        or participant._transactions is not session.transactions
                    ):
                        raise TransactionScopeError("A turn test participant is foreign.")

            @contextmanager
            def read_snapshot():
                require_participants()
                with original_snapshot():
                    yield

            @contextmanager
            def transaction():
                require_participants()
                with original_transaction() as scope:
                    yield scope

            session.require_participants = require_participants
            session.read_snapshot = read_snapshot
            session.transaction = transaction
            yield session


def prepare_turns(test):
    import tempfile
    from pathlib import Path

    from tests.support.substrate.oracle_identity import initialize_fixture

    test.native = initialize_fixture(test)
    test.provider = OracleTurnFixtureProvider(test.native)
    test.home = Path(test.enterContext(tempfile.TemporaryDirectory())) / "absent"


class OraclePersonalTurnFixtureProvider:
    """Native private-turn participants; no complete Core startup is admitted."""

    def __init__(self, fixture, *, history=None):
        from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkProof

        self.fixture, self.history = fixture, history
        self._no_work_proof = NoWorkProof()

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.oracle.agents.conversations.personal import (
            OraclePersonalTurnStore,
        )

        proof = self._no_work_proof.lease(readonly=readonly)
        try:
            with OracleTurnFixtureProvider(self.fixture, history=self.history).session(
                readonly=readonly
            ) as session:
                connection, transactions = session.connection, session.transactions
                session.personal_turns = OraclePersonalTurnStore(
                    connection,
                    transactions,
                    turns=session.turns,
                    identities=session.identities,
                    ownership=session.ownership,
                    history=session.history,
                    expected_history=self.history,
                    no_work_proof=proof,
                )
                original_require, original_snapshot, original_transaction = (
                    session.require_participants,
                    session.read_snapshot,
                    session.transaction,
                )

                def require_participants(scope=None):
                    original_require(scope)
                    if (
                        session.personal_turns._connection is not connection
                        or session.personal_turns._transactions is not transactions
                    ):
                        raise TransactionScopeError("A personal turn test participant is foreign.")

                @contextmanager
                def read_snapshot():
                    proof.begin_snapshot()
                    try:
                        require_participants()
                        with original_snapshot():
                            yield
                            require_participants()
                    except BaseException:
                        proof.fail()
                        raise
                    else:
                        proof.settle_snapshot()

                @contextmanager
                def transaction():
                    require_participants()
                    with original_transaction() as scope:
                        yield scope

                session.require_participants = require_participants
                session.read_snapshot = read_snapshot
                session.transaction = transaction
                yield session
        except BaseException:
            proof.fail()
            raise
        else:
            proof.finish_session(clean=session.cleanup_receipt.confirmed)


def prepare_personal_turns(test):
    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )
    from branespace.app.services.governance.identity.local import (
        initialize_local_identity_in_session,
    )

    prepare_turns(test)
    test.provider = test.storage = OraclePersonalTurnFixtureProvider(test.native)
    with test.storage.session() as session, session.transaction() as scope:
        initialize_local_identity_in_session(session, scope=scope)
        test.principal = require_personal_scope(session)
