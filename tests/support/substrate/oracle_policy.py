"""Native participants for policy boundary tests, not a complete Core provider."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class OraclePolicyFixtureProvider:
    def __init__(self, fixture):
        self.fixture = fixture

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
        from branespace.data_layer.oracle.governance.authority.policies import (
            OracleAgentRunPolicyStore,
            OracleComputerDelegationPolicyStore,
            OracleResponseConstructionSelectionStore,
        )
        from branespace.data_layer.oracle.substrate.settings import OracleSettingsStore

        with self.fixture.session() as session:
            connection, transactions = session.connection, session.transactions
            session._connection = connection
            session.require_rolled_back = transactions.require_rolled_back
            session.runtime = OracleRuntimeStore(connection, transactions)
            session.agent_run_policy = OracleAgentRunPolicyStore(
                connection, transactions=transactions
            )
            session.computer_delegation_policy = OracleComputerDelegationPolicyStore(
                connection, transactions=transactions
            )
            session.response_construction_selection = OracleResponseConstructionSelectionStore(
                connection, transactions=transactions
            )
            session.settings_registry = OracleSettingsStore(connection, transactions)

            def require_participants():
                for name in (
                    "events",
                    "runtime",
                    "agent_run_policy",
                    "computer_delegation_policy",
                    "response_construction_selection",
                    "settings_registry",
                ):
                    participant = getattr(session, name)
                    if (
                        participant._connection is not connection
                        or participant._transactions is not transactions
                    ):
                        raise TransactionScopeError("A policy test participant is foreign.")

            @contextmanager
            def transaction():
                if readonly:
                    raise TransactionScopeError("The policy test session is read-only.")
                require_participants()
                with transactions.transaction() as scope:
                    yield scope

            @contextmanager
            def read_snapshot():
                require_participants()
                with transactions.read_snapshot():
                    yield

            def require_active(scope):
                require_participants()
                transactions.require_active(scope)

            session.transaction = transaction
            session.read_snapshot = read_snapshot
            session.require_active = require_active
            yield session
