"""Explicit local Core ownership for query receipt and status fixtures."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from tests.support.substrate.home import sqlite_storage_provider


def bind_storage(owner, home):
    owner._storage_provider = sqlite_storage_provider(home)
    with owner._storage_provider.session(readonly=True) as session:
        source = RelevanceSourceStorage(session=session)
        owner._storage_history, owner._storage_principal = source.history, source.principal
    owner._fixture_conversations = {}


def private_conversation(owner, key=None):
    key = key or str(uuid4())
    if key not in owner._fixture_conversations:
        with owner._storage_provider.session() as session, session.transaction() as scope:
            record, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=owner._storage_principal,
                clock=lambda: datetime(2026, 10, 8, 12, tzinfo=UTC),
                authority_scope="operational-query-fixture",
                idempotency_key=key,
            )
        owner._fixture_conversations[key] = record.conversation_id
    return owner._fixture_conversations[key]


def nonblocking_queries(owner):
    provider = owner._storage_provider
    owner._storage_provider = SimpleNamespace(
        session=lambda **values: provider.session(**(values | {"wait_for_locks": False}))
    )
