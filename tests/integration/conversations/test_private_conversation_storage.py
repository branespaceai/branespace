from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
    get_private_conversation_in_transaction,
    list_private_conversations_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.identity import (
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicyDenied
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


def _clock() -> datetime:
    return datetime(2026, 10, 5, 12, tzinfo=UTC)


class ResourceOwnershipEvidenceContract:
    """The same bounded canonical ownership proof on every selected adapter."""

    def ownership_provider(self):
        return self.provider()

    def test_local_identity_is_shared_only_inside_one_admitted_read(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider = self.ownership_provider()
        sqlite_fixture = type(provider) is SQLiteConversationStorageProvider
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        provider = replace(provider, expected_history=history)
        with provider.phase_session() as owner:
            # Absence is also a fact, but only for this immutable observation.
            with owner.admitted_read() as (session, _):
                module = import_module(type(session.local_identity).__module__)
                with (
                    patch.object(
                        module, "read_local_identity", wraps=module.read_local_identity
                    ) as load,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_identity",
                        wraps=fact_readers._acquire_retained_identity,
                    ) as retained_load,
                ):
                    for _ in range(4):
                        self.assertIsNone(session.local_identity.read())
                    self.assertEqual(load.call_count + retained_load.call_count, 1)
            with (
                owner.admitted_transaction() as (session, scope, _),
                patch.object(
                    module, "read_local_identity", wraps=module.read_local_identity
                ) as load,
                patch.object(
                    fact_readers,
                    "_acquire_retained_identity",
                    wraps=fact_readers._acquire_retained_identity,
                ) as retained_load,
            ):
                self.assertIsNone(session.local_identity.read())
                self.assertIsNone(session.local_identity.read())
                # SQLite excludes other writers with BEGIN IMMEDIATE. These
                # ordinary native writers have no protected prompt interval.
                self.assertEqual(
                    load.call_count + retained_load.call_count, 1 if sqlite_fixture else 2
                )
                identity = initialize_local_identity_in_session(session, scope=scope)
                self.assertEqual(session.local_identity.read(), identity)
                session.transactions.accept_phase_owned_writes(scope)
            for _ in range(2):
                with (
                    owner.admitted_read() as (session, _),
                    patch.object(
                        module, "read_local_identity", wraps=module.read_local_identity
                    ) as load,
                    patch.object(
                        fact_readers,
                        "_acquire_retained_identity",
                        wraps=fact_readers._acquire_retained_identity,
                    ) as retained_load,
                ):
                    self.assertEqual(session.local_identity.read(), identity)
                    # This concrete fixture uses SQLite's guarded local stamp;
                    # all native fixtures retain the original witness assertion.
                    native_method = "checkpoint" if sqlite_fixture else "_observe"
                    if sqlite_fixture:
                        self.assertIsNotNone(session.transactions._phase_guard)
                        self.assertTrue(session.transactions._phase_guard_active)
                    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[3])
                    with (
                        patch.object(
                            session.transactions._storage_phase,
                            native_method,
                            side_effect=AssertionError("Repeated native observation"),
                        ),
                        meter.enabled(),
                        meter.measure("identity_hits"),
                    ):
                        for _ in range(4):
                            self.assertEqual(session.local_identity.read(), identity)
                    self.assertEqual(
                        meter.report()["windows"]
                        .get("identity_hits", {})
                        .get("product", {})
                        .get("execute", 0),
                        0,
                    )
                    self.assertEqual(load.call_count + retained_load.call_count, 1)
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        foreign = executor.submit(session.local_identity.read)
                        with self.assertRaises(TransactionScopeError):
                            foreign.result()
                    with (
                        patch.object(session.local_identity, "_connection", object()),
                        self.assertRaises(TransactionScopeError),
                    ):
                        session.local_identity.read()
                    self.assertEqual(load.call_count + retained_load.call_count, 1)
        # A later observation must inspect the current canonical graph again.
        with provider.session() as session, session.transaction():
            self.ownership_edit(
                session,
                "UPDATE branes SET brane_type=:kind WHERE id=:id",
                {"kind": "fixture.invalid_identity", "id": identity.principal_id},
            )
        with (
            provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
            self.assertRaises(LocalIdentityUnavailable),
        ):
            session.local_identity.read()

    def owned_resource(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership

        provider = self.ownership_provider()
        with provider.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            registry = self.ownership_registry(session)
            resource = registry.create_brane_in_current_transaction(
                scope=scope, brane_type="fixture.owned.resource", actor_id=None
            )
            ownership = record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=scope,
                principal_scope=principal,
                resource_id=resource.id,
                actor_id=None,
            )
        return provider, principal, resource, ownership

    def ownership_registry(self, session):
        return BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        )

    def ownership_edit(self, session, statement, parameters):
        # Deliberately corrupt only the disposable projection, through its own
        # adapter and current transaction. Events remain append-only.
        module = import_module(type(session.ownership).__module__)
        if ".sqlite." in module.__name__:
            return session._connection.execute(statement, parameters)
        if ".oracle." not in module.__name__:
            for name in parameters:
                statement = statement.replace(":" + name, "%(" + name + ")s")
        if ".postgresql." in module.__name__:
            return session._connection.execute(statement, parameters)
        return module.execute(session._connection, statement, parameters)

    def owned_conversations(self, count=3):
        provider, principal, _, _ = self.owned_resource()
        with provider.session() as session, session.transaction() as scope:
            records = tuple(
                create_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=principal,
                    clock=_clock,
                    authority_scope="metadata-read-fixture",
                    idempotency_key=str(uuid4()),
                )[0]
                for _ in range(count)
            )
        return provider, principal, records

    def test_private_metadata_join_preserves_exact_page_and_current_ownership(self):
        provider, principal, records = self.owned_conversations()
        ordered = tuple(sorted(records, key=lambda item: (item.created_at, item.conversation_id)))
        # Direct repository callers also receive one coherent snapshot.
        with provider.session(readonly=True) as session:
            self.assertEqual(
                session.conversations.list_private_sessions(
                    principal, limit=2, order_by="created_asc"
                ),
                ordered[:2],
            )
            self.assertEqual(
                session.conversations.list_private_sessions(principal, limit=2),
                tuple(
                    sorted(
                        records,
                        key=lambda item: (item.updated_at, item.conversation_id),
                        reverse=True,
                    )
                )[:2],
            )
            self.assertEqual(
                session.conversations.get_private_session(records[0].conversation_id, principal),
                records[0],
            )
            self.assertIsNone(session.conversations.get_private_session(str(uuid4()), principal))

        class RollbackProbe(Exception):
            pass

        with self.assertRaises(RollbackProbe), provider.session() as session, session.transaction():
            self.ownership_edit(
                session,
                "DELETE FROM resource_ownerships WHERE resource_id=:id",
                {"id": records[0].conversation_id},
            )
            self.assertIsNone(
                session.conversations.get_private_session(records[0].conversation_id, principal)
            )
            self.assertEqual(
                len(session.conversations.list_private_sessions(principal, limit=10)), 2
            )
            raise RollbackProbe
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.conversations.get_private_session(records[0].conversation_id, principal),
                records[0],
            )
            self.assertEqual(
                len(session.conversations.list_private_sessions(principal, limit=10)), 3
            )

    def test_private_metadata_join_rejects_corrupt_projection_and_canonical_graph(self):
        provider, principal, records = self.owned_conversations(1)
        record = records[0]
        with provider.session(readonly=True) as session, session.read_snapshot():
            ownership = session.ownership.get_owned(record.conversation_id, principal)
            private_relation = session.local_identity.read().ownership_relation_id
        changes = (
            (
                "UPDATE resource_ownerships SET source_event_id=:value WHERE resource_id=:id",
                record.conversation_id,
                record.source_event_id,
            ),
            (
                "UPDATE resource_ownerships SET ownership_relation_id=:value WHERE resource_id=:id",
                record.conversation_id,
                private_relation,
            ),
            (
                "UPDATE relations SET weight=:value WHERE id=:id",
                ownership.ownership_relation_id,
                2.0,
            ),
            (
                "UPDATE relation_participants SET role=:value WHERE relation_id=:id AND position=2",
                ownership.ownership_relation_id,
                "other",
            ),
        )
        for statement, identity, value in changes:
            for listing in (False, True):
                with (
                    self.subTest(statement=statement, listing=listing),
                    self.assertRaises(ResourceAuthorityError),
                    provider.session() as session,
                    session.transaction(),
                ):
                    self.ownership_edit(session, statement, {"id": identity, "value": value})
                    if listing:
                        session.conversations.list_private_sessions(principal, limit=10)
                    else:
                        session.conversations.get_private_session(record.conversation_id, principal)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.conversations.get_private_session(record.conversation_id, principal), record
            )

    def test_ordinary_writer_acquires_private_metadata_and_ownership_together_each_time(self):
        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            read_private_session,
        )
        from tests.support.agents.performance.timer import StageTimer

        provider, principal, (record,) = self.owned_conversations(1)
        with provider.session() as session, session.transaction():
            meter = StageTimer()
            meter.watch(read_private_session, kind="count", label="joined")
            meter.watch(
                session.conversations._get_private_session.__func__, kind="count", label="scalar"
            )
            with meter:
                self.assertEqual(
                    session.conversations.get_private_session(record.conversation_id, principal),
                    record,
                )
                self.assertIsNone(
                    session.conversations.get_private_session(str(uuid4()), principal)
                )
            calls = {item["boundary"]: item["calls"] for item in meter.snapshot()["calls"]}
            self.assertEqual(calls.get("joined"), 2)
            self.assertEqual(calls.get("scalar", 0), 0)

    def test_private_metadata_exclusions_precede_page_limit_and_graph_materialization(self):
        provider, principal, records = self.owned_conversations()
        ordered = tuple(sorted(records, key=lambda item: (item.created_at, item.conversation_id)))
        with provider.session(readonly=True) as session, session.read_snapshot():
            metadata = session.conversations
            # Supply the canonical exclusion reader's output; the real native SQL
            # must exclude it before pagination and before validating returned rows.
            if hasattr(session.ownership, "restored_exclusions"):
                exclusion = patch.object(
                    session.ownership,
                    "restored_exclusions",
                    return_value=(ordered[0].conversation_id,),
                )
            else:
                module = import_module(type(metadata).__module__)
                exclusion = patch.object(
                    module, "excluded_conversation_ids", return_value=(ordered[0].conversation_id,)
                )
            proof = session.ownership._require_ownership_records
            with (
                exclusion,
                patch.object(
                    session.ownership, "_require_ownership_records", wraps=proof
                ) as checked,
            ):
                self.assertIsNone(
                    metadata.get_private_session(ordered[0].conversation_id, principal)
                )
                checked.assert_not_called()
                self.assertEqual(
                    metadata.list_private_sessions(principal, limit=1, order_by="created_asc"),
                    ordered[1:2],
                )
                self.assertEqual(checked.call_count, 1)
                self.assertEqual(checked.call_args.args[0].resource_id, ordered[1].conversation_id)
            self.assertEqual(
                metadata.list_private_sessions(principal, limit=1, order_by="created_asc"),
                ordered[:1],
            )

    def test_owned_resource_proof_is_fresh_exact_and_rollback_safe(self):
        provider, principal, resource, ownership = self.owned_resource()
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)
            self.assertIsNone(session.ownership.get_owned(str(uuid4()), principal))
            self.assertIsNone(
                session.ownership.get_owned(
                    resource.id, replace(principal, principal_id=str(uuid4()))
                )
            )

        class RollbackProbe(Exception):
            pass

        with self.assertRaises(RollbackProbe), provider.session() as session, session.transaction():
            self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)
            self.ownership_edit(
                session,
                "DELETE FROM resource_ownerships WHERE resource_id=:id",
                {"id": resource.id},
            )
            self.assertIsNone(session.ownership.get_owned(resource.id, principal))
            raise RollbackProbe
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)

    def test_owned_resource_proof_rejects_projection_and_graph_tampering(self):
        provider, principal, resource, ownership = self.owned_resource()
        with provider.session(readonly=True) as session, session.read_snapshot():
            private_owner = session.local_identity.read().ownership_relation_id
        changes = (
            (
                "UPDATE resource_ownerships SET source_event_id=:value WHERE resource_id=:id",
                resource.source_event_id,
                resource.id,
            ),
            (
                "UPDATE resource_ownerships SET ownership_relation_id=:value WHERE resource_id=:id",
                private_owner,
                resource.id,
            ),
            (
                "UPDATE branes SET source_event_id=:value WHERE id=:id",
                ownership.source_event_id,
                resource.id,
            ),
            (
                "UPDATE relations SET source_event_id=:value WHERE id=:id",
                resource.source_event_id,
                ownership.ownership_relation_id,
            ),
            (
                "UPDATE relations SET weight=:value WHERE id=:id",
                2.0,
                ownership.ownership_relation_id,
            ),
            (
                "UPDATE relations SET schema_version=:value WHERE id=:id",
                2,
                ownership.ownership_relation_id,
            ),
            (
                "UPDATE relation_participants SET role=:value WHERE relation_id=:id AND position=2",
                "other",
                ownership.ownership_relation_id,
            ),
            (
                "DELETE FROM relation_participants WHERE relation_id=:id AND position=:value",
                3,
                ownership.ownership_relation_id,
            ),
        )
        for statement, value, identity in changes:
            with self.subTest(statement=statement):
                # The expected authority failure rolls back each corruption.
                with (
                    self.assertRaises(ResourceAuthorityError),
                    provider.session() as session,
                    session.transaction(),
                ):
                    self.ownership_edit(session, statement, {"id": identity, "value": value})
                    session.ownership.get_owned(resource.id, principal)
                with provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)

    def test_owned_resource_proof_rejects_competing_resource_at_any_position(self):
        for position in (1, 4):
            with self.subTest(resource_position=position):
                provider, principal, resource, ownership = self.owned_resource()
                with (
                    self.assertRaises(ResourceAuthorityError),
                    provider.session() as session,
                    session.transaction() as scope,
                ):
                    participants = (
                        RelationParticipant("resource", "brane", resource.id, position),
                        RelationParticipant("owner", "brane", principal.principal_id, 2),
                        RelationParticipant("space", "brane", principal.private_space_id, 3),
                    )
                    if position == 4:
                        context = self.ownership_registry(
                            session
                        ).create_brane_in_current_transaction(
                            scope=scope, brane_type="fixture.context", actor_id=None
                        )
                        participants = (
                            RelationParticipant("context", "brane", context.id, 1),
                            *participants,
                        )
                    participants = tuple(sorted(participants, key=lambda p: p.position))
                    registry = self.ownership_registry(session)
                    for kind in (
                        "fixture.other.one",
                        "fixture.other.two",
                        "fixture.other.three",
                    ):
                        registry.create_relation_in_current_transaction(
                            scope=scope,
                            relation_type=kind,
                            participants=participants,
                            actor_id=None,
                        )
                    self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                        participants=participants,
                        actor_id=None,
                    )
                    session.ownership.get_owned(resource.id, principal)

    def test_owned_resource_proof_bounds_excess_participants(self):
        provider, principal, resource, ownership = self.owned_resource()
        with (
            self.assertRaises(ResourceAuthorityError),
            provider.session() as session,
            session.transaction() as scope,
        ):
            registry = self.ownership_registry(session)
            for position in range(4, 104):
                extra = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="fixture.extra", actor_id=None
                )
                self.ownership_edit(
                    session,
                    "INSERT INTO relation_participants (relation_id,position,role,target_type,target_id) "
                    "VALUES (:id,:position,'extra','brane',:target)",
                    {
                        "id": ownership.ownership_relation_id,
                        "position": position,
                        "target": extra.id,
                    },
                )
            module = import_module(type(session.ownership).__module__)
            parameters = dict(
                kind=RESOURCE_OWNERSHIP_RELATION_TYPE,
                resource_id=resource.id,
                relation_id=ownership.ownership_relation_id,
                event_id=ownership.source_event_id,
            )
            if hasattr(module, "rows"):
                records = module.rows(session._connection, module._FACT_QUERY, parameters)
            else:
                records = session._connection.execute(module._FACT_QUERY, parameters).fetchall()
            self.assertEqual(len(records), 4)
            session.ownership.get_owned(resource.id, principal)


class PrivateConversationStorageTests(ResourceOwnershipEvidenceContract, unittest.TestCase):
    def ownership_provider(self):
        return self.provider

    def test_private_metadata_read_budget_does_not_repeat_history_for_each_row(self):
        provider, principal, records = self.owned_conversations(20)
        counts = []
        for size in (1, 20):
            with (
                self.subTest(size=size),
                provider.session(readonly=True) as session,
                session.read_snapshot(),
            ):
                statements = []
                session._connection.set_trace_callback(statements.append)
                try:
                    result = session.conversations.list_private_sessions(principal, limit=size)
                finally:
                    session._connection.set_trace_callback(None)
                self.assertEqual(len(result), size)
                reads = [
                    sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))
                ]
                counts.append(len(reads))
                self.assertLessEqual(len(reads), 5, reads)
        self.assertEqual(counts[0], counts[1])

    def test_owned_resource_read_budget_is_independent_of_unrelated_graph_size(self):
        provider, principal, resource, ownership = self.owned_resource()
        counts = []
        for unrelated in (0, 100):
            if unrelated:
                with provider.session() as session, session.transaction() as scope:
                    registry = self.ownership_registry(session)
                    for _ in range(unrelated):
                        registry.create_brane_in_current_transaction(
                            scope=scope, brane_type="fixture.unrelated", actor_id=None
                        )
            with provider.session(readonly=True) as session, session.read_snapshot():
                statements = []
                session._connection.set_trace_callback(statements.append)
                try:
                    self.assertEqual(session.ownership.get_owned(resource.id, principal), ownership)
                finally:
                    session._connection.set_trace_callback(None)
                reads = [
                    sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))
                ]
                counts.append(len(reads))
                self.assertLessEqual(len(reads), 3, reads)
        self.assertEqual(counts[0], counts[1])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = ensure_home(Path(self.directory.name) / "managed")
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        SQLiteCoreStorageBootstrap(database_path(self.home)).initialize(identity)
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))
        self.first = self._provision()
        self.second = self._provision()

    def _provision(self) -> PrincipalScope:
        # Synthetic admitted principals for the storage contract test. OIDC
        # verification and administrator membership provisioning are separate.
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            principal = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=PRINCIPAL_BRANE_TYPE,
                actor_id=None,
            )
            space = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=PRIVATE_SPACE_BRANE_TYPE,
                actor_id=None,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                    RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
                ),
                actor_id=None,
            )
            return PrincipalScope(principal.id, space.id)

    def _create(self, principal_scope: PrincipalScope, key: str = "same-browser-key"):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                clock=_clock,
                authority_scope="managed-service",
                idempotency_key=key,
            )

    def _get(self, principal_scope: PrincipalScope, resource_id: str):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return get_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                conversation_id=resource_id,
            )

    def _list(self, principal_scope: PrincipalScope):
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            return list_private_conversations_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=principal_scope,
                limit=10,
            )

    def test_create_direct_read_list_and_receipts_are_separate_for_each_principal(self) -> None:
        first, duplicate = self._create(self.first)
        second, _ = self._create(self.second)
        self.assertFalse(duplicate)
        self.assertNotEqual(first.conversation_id, second.conversation_id)
        self.assertEqual(self._create(self.first), (first, True))
        self.assertEqual(self._create(self.second), (second, True))
        self.assertEqual(self._get(self.first, first.conversation_id), first)
        self.assertIsNone(self._get(self.first, second.conversation_id))
        self.assertIsNone(self._get(self.second, first.conversation_id))
        self.assertEqual(self._list(self.first), (first,))
        self.assertEqual(self._list(self.second), (second,))
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM resource_ownerships").fetchone()[0], 2
            )
            self.assertEqual(
                connection.execute("SELECT count(*) FROM command_idempotency").fetchone()[0], 2
            )

    def test_mixed_principal_and_space_cannot_read_or_create(self) -> None:
        first, _ = self._create(self.first)
        mixed = PrincipalScope(self.first.principal_id, self.second.private_space_id)
        for operation in (
            lambda: self._create(mixed),
            lambda: self._get(mixed, first.conversation_id),
            lambda: self._list(mixed),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_unowned_legacy_record_has_no_managed_fallback(self) -> None:
        legacy, _ = create_conversation(
            provider=self.provider,
            clock=_clock,
            authority_scope="personal-home",
            idempotency_key="legacy",
            actor_id="local.node.operator",
            origin="local.http",
        )
        self.assertIsNone(self._get(self.first, legacy.conversation_id))
        self.assertEqual(self._list(self.first), ())

    def test_projection_failure_rolls_back_receipt_graph_and_metadata(self) -> None:
        with closing(connect_database(database_path(self.home))) as connection:
            before = self._counts(connection)
            connection.execute("""
                CREATE TRIGGER test_resource_failure BEFORE INSERT ON resource_ownerships
                BEGIN SELECT RAISE(ABORT, 'disposable ownership failure'); END
            """)
        with self.assertRaises(ConversationStorageError):
            self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            self.assertEqual(self._counts(connection), before)
            connection.execute("DROP TRIGGER test_resource_failure")
        _, duplicate = self._create(self.first)
        self.assertFalse(duplicate)

    def test_projection_owner_swap_does_not_disclose_another_principals_record(self) -> None:
        first, _ = self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE resource_ownerships SET principal_id = ?, private_space_id = ? "
                "WHERE resource_id = ?",
                (self.second.principal_id, self.second.private_space_id, first.conversation_id),
            )
        for operation in (
            lambda: self._get(self.second, first.conversation_id),
            lambda: self._list(self.second),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_receipt_repointed_to_another_principals_resource_fails_closed(self) -> None:
        first, _ = self._create(self.first)
        second, _ = self._create(self.second)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE command_idempotency SET invocation_id = ? WHERE invocation_id = ?",
                (second.conversation_id, first.conversation_id),
            )
        with self.assertRaises(AgentSessionUnavailable):
            self._create(self.first)

    def test_receipt_repointed_to_another_owned_resource_fails_closed(self) -> None:
        first, _ = self._create(self.first)
        second, _ = self._create(self.first, "another-conversation")
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE command_idempotency SET invocation_id = ? WHERE invocation_id = ?",
                (second.conversation_id, first.conversation_id),
            )
        with self.assertRaises(AgentSessionUnavailable):
            self._create(self.first)

    def test_conflicting_resource_ownership_facts_deny_projection_selected_owner(self) -> None:
        first, _ = self._create(self.first)
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=transaction,
                relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        "resource", RelationTargetType.BRANE, first.conversation_id, 1
                    ),
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.second.principal_id, 2
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, self.second.private_space_id, 3
                    ),
                ),
                actor_id=self.second.principal_id,
            )
        for operation in (
            lambda: self._get(self.first, first.conversation_id),
            lambda: self._list(self.first),
            lambda: self._create(self.first),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_private_space_provenance_is_validated_before_any_record_read(self) -> None:
        first, _ = self._create(self.first)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE branes SET source_event_id = (SELECT source_event_id FROM branes WHERE id = ?) "
                "WHERE id = ?",
                (first.conversation_id, self.first.principal_id),
            )
        for operation in (
            lambda: self._get(self.first, first.conversation_id),
            lambda: self._list(self.first),
            lambda: self._create(self.first),
        ):
            with self.assertRaises(ResourceAuthorityError):
                operation()

    def test_later_matching_creation_fact_cannot_rewrite_ownership_history(self) -> None:
        first, _ = self._create(self.first)
        for brane_id in (
            self.first.principal_id,
            self.first.private_space_id,
            first.conversation_id,
        ):
            with self.subTest(brane_id=brane_id):
                with closing(connect_database(database_path(self.home))) as connection:
                    original_id = connection.execute(
                        "SELECT source_event_id FROM branes WHERE id = ?", (brane_id,)
                    ).fetchone()[0]
                    events = SQLiteEventStore(connection)
                    original = events.get_event(original_id)
                    later = events.append(
                        event_type=original.event_type,
                        actor_id=original.actor_id,
                        source=original.source,
                        payload=original.payload,
                    )
                    connection.execute(
                        "UPDATE branes SET source_event_id = ? WHERE id = ?",
                        (later.id, brane_id),
                    )
                try:
                    for operation in (
                        lambda: self._get(self.first, first.conversation_id),
                        lambda: self._list(self.first),
                        lambda: self._create(self.first),
                    ):
                        with self.assertRaises(ResourceAuthorityError):
                            operation()
                finally:
                    with closing(connect_database(database_path(self.home))) as connection:
                        connection.execute(
                            "UPDATE branes SET source_event_id = ? WHERE id = ?",
                            (original_id, brane_id),
                        )

    def test_local_http_does_not_enter_managed_creation_command(self) -> None:
        with (
            self.provider.session() as session,
            session.transactions.transaction() as transaction,
            self.assertRaises(CommandPolicyDenied),
        ):
            create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=self.first,
                clock=_clock,
                authority_scope="managed-service",
                idempotency_key="unadmitted",
                origin="local.http",
            )

    def test_conflicting_private_space_owners_fail_closed_for_both_principals(self) -> None:
        with self.provider.session() as session, session.transactions.transaction() as transaction:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=transaction,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.second.principal_id, 1
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, self.first.private_space_id, 2
                    ),
                ),
                actor_id=None,
            )
        for principal_scope in (
            self.first,
            PrincipalScope(self.second.principal_id, self.first.private_space_id),
        ):
            with self.assertRaises(ResourceAuthorityError):
                self._list(principal_scope)

    @staticmethod
    def _counts(connection) -> tuple[int, ...]:
        return tuple(
            connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in (
                "branes",
                "relations",
                "events",
                "resource_ownerships",
                "command_idempotency",
                "conversation_agent_sessions",
            )
        )


class PostgreSQLResourceOwnershipTests(ResourceOwnershipEvidenceContract, PostgreSQLRestoreFixture):
    pass
