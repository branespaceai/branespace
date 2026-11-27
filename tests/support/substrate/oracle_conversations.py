"""Native participants for conversation metadata tests, not a Core startup provider."""

from contextlib import contextmanager

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class OracleConversationFixtureProvider:
    def __init__(self, fixture):
        self.fixture = fixture

    @contextmanager
    def session(self, *, readonly=False):
        from branespace.data_layer.common.transactions.canonical_commands import (
            ObservedBraneCommands,
        )
        from branespace.data_layer.oracle.agents.conversations.metadata import (
            OracleConversationMetadataStore,
        )
        from branespace.data_layer.oracle.extensions.runtime import OracleRuntimeStore
        from branespace.data_layer.oracle.substrate.content import OracleStructuredContentStore

        with self.fixture.session() as session:
            connection, transactions = session.connection, session.transactions
            session.idempotency = session.commands
            session.managed_identities = session.memberships
            session.local_identity = session.identities
            session.runtime = OracleRuntimeStore(connection, transactions)
            session.brane_commands = ObservedBraneCommands(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=transactions,
                dialect="oracle",
            )
            session.structured_content = OracleStructuredContentStore(
                connection,
                transactions,
                require_readable=lambda: transactions.require_readable(connection),
            )
            session.conversations = OracleConversationMetadataStore(
                connection, transactions, session.ownership
            )

            def require_participants(scope=None):
                for name in (
                    "events",
                    "branes",
                    "relations",
                    "idempotency",
                    "conversations",
                    "structured_content",
                    "ownership",
                    "managed_identities",
                    "local_identity",
                    "runtime",
                    "history",
                ):
                    participant = getattr(session, name)
                    if (
                        participant._connection is not connection
                        or participant._transactions is not transactions
                    ):
                        raise TransactionScopeError("A conversation test participant is foreign.")
                if scope is not None:
                    transactions.require_active(scope)

            @contextmanager
            def transaction():
                if readonly:
                    raise TransactionScopeError("The conversation test session is read-only.")
                require_participants()
                with transactions.transaction() as scope:
                    yield scope

            @contextmanager
            def read_snapshot():
                require_participants()
                with transactions.read_snapshot():
                    yield

            session.require_participants = require_participants
            session.require_active = require_participants
            session.require_rolled_back = transactions.require_rolled_back
            session.transaction = transaction
            session.read_snapshot = read_snapshot
            yield session


def prepare_conversations(test):
    import tempfile
    from pathlib import Path

    from tests.support.substrate.oracle_identity import initialize_fixture

    test.native = initialize_fixture(test)
    test.provider = OracleConversationFixtureProvider(test.native)
    test.home = Path(test.enterContext(tempfile.TemporaryDirectory())) / "absent"


def seed_activity_projection(session, scope, conversation_id, *, state="queued", stamp):
    """Synthetic metadata input, not evidence of admitted turn execution."""
    from uuid import uuid4

    from branespace.data_layer.oracle.database.statements import execute

    turn = session.service.create_brane_in_current_transaction(
        scope=scope, brane_type="core.conversation.turn", actor_id="fixture"
    )
    message = session.service.create_brane_in_current_transaction(
        scope=scope, brane_type="core.message", actor_id="fixture"
    )
    event = session.events.append(
        event_type="kernel.conversation.turn.accepted",
        source="kernel.conversation.runtime",
        actor_id="fixture",
        payload={
            "turn_id": turn.id,
            "conversation_id": conversation_id,
            "submitted_message_id": message.id,
            "submitted_content_object_id": "a" * 64,
        },
    )
    values = {
        "turn_id": turn.id,
        "conversation_id": conversation_id,
        "submitted_message_id": message.id,
        "submitted_content_object_id": "a" * 64,
        "preset_id": "preset_" + "a" * 32,
        "preset_revision": "rev_" + "b" * 32,
        "preset_display_name": "Fixture",
        "agent_provider_id": "fixture.agent",
        "agent_provider_plugin_id": "fixture.agent",
        "conversation_authority_agent_provider_id": "fixture.agent",
        "conversation_authority_agent_provider_plugin_id": "fixture.agent",
        "model_provider_id": "fixture.model",
        "model_provider_plugin_id": "fixture.model",
        "model_id": "fixture",
        "execution_profile": "agent.run.single_move.model_only.v1",
        "state": state,
        "revision": 1,
        "command_origin": "local.cli",
        "accepted_event_id": event.id,
        "accepted_event_sequence": event.sequence,
        "latest_event_id": event.id,
        "latest_event_sequence": event.sequence,
        "reason_code": "fixture",
        "reason": "Synthetic activity projection.",
        "created_at": stamp,
        "updated_at": stamp,
        "history_id": session.history.current().history_id,
    }
    if state == "failed":
        values |= {"claimed_generation_id": str(uuid4()), "started_at": stamp, "terminal_at": stamp}
    elif state != "queued":
        raise ValueError("Synthetic metadata fixture supports queued or failed activity only.")
    execute(
        session._connection,
        "INSERT INTO conversation_agent_turns ("
        + ",".join(values)
        + ") VALUES ("
        + ",".join(":" + name for name in values)
        + ")",
        values,
    )
    return turn.id, event
