"""Offline principals, exact issuer bindings and private ownership on real Oracle."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityDenied,
    ManagedIdentityError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.managed_identity import require_active_membership
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_identity import initialize_fixture, own_resource


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleIdentityTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self)

    def provision(self, session, scope, key=None):
        return session.membership_service.provision(
            key or ExternalIdentityKey("team", "https://id.example.test", str(uuid4())),
            actor_id="local.node.operator",
            scope=scope,
        )

    def test_offline_local_identity_survives_restart_without_new_events(self):
        with self.native.session() as session:
            local = session.local_bootstrap.ensure()
            head = session.events.head_sequence()
        with self.native.session() as session:
            self.assertEqual(session.local_bootstrap.ensure(), local)
            self.assertEqual(session.events.head_sequence(), head)
            session.ownership.require_private_scope(
                PrincipalScope(local.principal_id, local.private_space_id)
            )

    def test_competing_local_initializers_get_one_canonical_identity(self):
        barrier = Barrier(2, timeout=3)

        def ensure():
            with self.native.session() as session:
                barrier.wait()
                return session.local_bootstrap.ensure()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(ensure) for _ in range(2)]
            first, second = (future.result(5) for future in futures)
        self.assertEqual(first, second)

    def test_membership_read_keeps_one_snapshot_across_concurrent_revocation(self):
        from branespace.data_layer.oracle.governance.identity import managed_identity

        with self.native.session() as session, session.transactions.transaction() as scope:
            member = self.provision(session, scope)

        original_rows = managed_identity.rows
        interleaved = False

        def read_then_revoke(connection, statement, parameters=None):
            nonlocal interleaved
            records = original_rows(connection, statement, parameters)
            if not interleaved and "FROM managed_identity_bindings" in statement:
                interleaved = True
                with (
                    self.native.session() as writer,
                    writer.transactions.transaction() as scope,
                ):
                    writer.membership_service.set_state(
                        member.key,
                        state="revoked",
                        expected_revision=1,
                        actor_id="operator",
                        scope=scope,
                    )
            return records

        with self.native.session() as reader:
            with patch.object(managed_identity, "rows", side_effect=read_then_revoke):
                self.assertEqual(reader.memberships.get_binding(member.key), member)
            self.assertTrue(interleaved)
            current = reader.memberships.get_binding(member.key)
            self.assertEqual((current.state, current.revision), ("revoked", 2))

    def test_lost_local_projection_never_creates_a_replacement_principal(self):
        with self.native.session() as session:
            local = session.local_bootstrap.ensure()
            with session.transactions.transaction(), session.connection.cursor() as cursor:
                cursor.execute("DELETE FROM local_identity_bindings")
            head = session.events.head_sequence()
            with self.assertRaises(LocalIdentityUnavailable):
                session.local_bootstrap.ensure()
            self.assertEqual(session.events.head_sequence(), head)
            self.assertIsNotNone(session.branes.get_brane(local.principal_id))

    def test_personal_and_managed_identities_remain_distinct(self):
        with self.native.session() as session:
            local = session.local_bootstrap.ensure()
            with session.transactions.transaction() as scope:
                managed = self.provision(session, scope)
            self.assertNotEqual(local.principal_id, managed.principal_scope.principal_id)
            self.assertNotEqual(local.private_space_id, managed.principal_scope.private_space_id)

    def test_exact_context_issuer_subject_bindings_survive_fresh_connections(self):
        base = ExternalIdentityKey("team", "https://id.example.test", "person")
        keys = (
            base,
            replace(base, issuer="https://work.example.test"),
            replace(base, context_id="other"),
            replace(base, subject="Person"),
            replace(base, subject="é"),
            replace(base, subject="é"),
            replace(base, subject=" person "),
        )
        with self.native.session() as session, session.transactions.transaction() as scope:
            created = [self.provision(session, scope, key) for key in keys]
        self.assertEqual(len({item.principal_scope for item in created}), len(keys))
        with self.native.session() as session:
            for key, expected in zip(keys, created, strict=True):
                self.assertEqual(session.memberships.get_binding(key), expected)

    def test_maximum_unicode_issuer_and_subject_preserve_protocol_equality(self):
        issuer = "https://id.example.test/" + "🪐" * (2048 - len("https://id.example.test/"))
        key = ExternalIdentityKey("🪐" * 255, issuer, "🪐" * 255)
        with self.native.session() as session, session.transactions.transaction() as scope:
            created = self.provision(session, scope, key)
        with self.native.session() as session:
            self.assertEqual(session.memberships.get_binding(key), created)
            self.assertIsNone(session.memberships.get_binding(replace(key, subject="different")))

    def test_lookup_does_not_provision_or_activate_membership(self):
        key = ExternalIdentityKey("team", "https://id.example.test", "unprovisioned")
        with self.native.session() as session, session.transactions.transaction():
            head = session.events.head_sequence()
            self.assertIsNone(session.memberships.get_binding(key))
            with self.assertRaises(ManagedIdentityDenied):
                require_active_membership(session.memberships, key)
            self.assertEqual(session.events.head_sequence(), head)

    def test_membership_revocation_and_explicit_activation_use_exact_revisions(self):
        with self.native.session() as session, session.transactions.transaction() as scope:
            created = self.provision(session, scope)
            revoked = session.membership_service.set_state(
                created.key, state="revoked", expected_revision=1, actor_id="operator", scope=scope
            )
            with self.assertRaises(ManagedIdentityDenied):
                require_active_membership(session.memberships, created.key)
            with self.assertRaises(ManagedIdentityDenied):
                self.provision(session, scope, created.key)
            with self.assertRaises(ManagedIdentityError):
                session.membership_service.set_state(
                    created.key,
                    state="active",
                    expected_revision=1,
                    actor_id="operator",
                    scope=scope,
                )
            active = session.membership_service.set_state(
                created.key,
                state="active",
                expected_revision=revoked.revision,
                actor_id="operator",
                scope=scope,
            )
        with self.native.session() as session:
            self.assertEqual(require_active_membership(session.memberships, created.key), active)

    def test_missing_binding_projection_cannot_hide_canonical_provisioning(self):
        with self.native.session() as session, session.transactions.transaction() as scope:
            created = self.provision(session, scope)
            with session.connection.cursor() as cursor:
                cursor.execute("DELETE FROM managed_identity_bindings")
            with self.assertRaises(ManagedIdentityError):
                self.provision(session, scope, created.key)

    def test_corrupt_membership_projection_cannot_restore_authority(self):
        with self.native.session() as session, session.transactions.transaction() as scope:
            created = self.provision(session, scope)
            with session.connection.cursor() as cursor:
                cursor.execute("UPDATE managed_memberships SET revision=99")
            with self.assertRaises(ManagedIdentityError):
                require_active_membership(session.memberships, created.key)

    def test_private_resource_is_available_only_to_its_exact_owner_and_space(self):
        with self.native.session() as session, session.transactions.transaction() as scope:
            first, second = self.provision(session, scope), self.provision(session, scope)
            owned = own_resource(session, scope, first.principal_scope)
        with self.native.session() as session:
            self.assertEqual(
                session.ownership.get_owned(owned.resource_id, first.principal_scope), owned
            )
            self.assertIsNone(
                session.ownership.get_owned(owned.resource_id, second.principal_scope)
            )
            self.assertIsNone(
                session.ownership.get_owned(
                    owned.resource_id,
                    PrincipalScope(
                        first.principal_scope.principal_id, second.principal_scope.private_space_id
                    ),
                )
            )
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.require_private_scope(
                    PrincipalScope(
                        first.principal_scope.principal_id, second.principal_scope.private_space_id
                    )
                )

    def test_owner_projection_cannot_override_canonical_ownership(self):
        with self.native.session() as session, session.transactions.transaction() as scope:
            first, second = self.provision(session, scope), self.provision(session, scope)
            owned = own_resource(session, scope, first.principal_scope)
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE resource_ownerships SET principal_id=:principal_id, private_space_id=:space_id",
                    {
                        "principal_id": second.principal_scope.principal_id,
                        "space_id": second.principal_scope.private_space_id,
                    },
                )
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.get_owned(owned.resource_id, second.principal_scope)

    def test_membership_and_graph_rollback_together(self):
        key = ExternalIdentityKey("team", "https://id.example.test", "rolled-back")
        with self.native.session() as session:
            head = session.events.head_sequence()
            with (
                self.assertRaisesRegex(RuntimeError, "rollback"),
                session.transactions.transaction() as scope,
            ):
                created = self.provision(session, scope, key)
                raise RuntimeError("rollback")
        with self.native.session() as session:
            self.assertIsNone(session.memberships.get_binding(key))
            self.assertIsNone(session.branes.get_brane(created.principal_scope.principal_id))
            self.assertEqual(session.events.head_sequence(), head)

    def test_forced_binding_hash_collision_never_links_distinct_subjects(self):
        from branespace.data_layer.oracle.governance.identity.managed_identity import _binding_key

        key = ExternalIdentityKey("team", "https://id.example.test", "first")
        with self.native.session() as session, session.transactions.transaction() as scope:
            original = self.provision(session, scope, key)
            with (
                patch(
                    "branespace.data_layer.oracle.governance.identity.managed_identity._binding_key",
                    return_value=_binding_key(key),
                ),
                self.assertRaises(ManagedIdentityError),
            ):
                self.provision(session, scope, replace(key, subject="second"))
            self.assertEqual(session.memberships.get_binding(key), original)

    def test_identity_mutations_reject_foreign_transaction_scope(self):
        with self.native.session() as first, self.native.session() as second:
            local = first.local_bootstrap.ensure()
            with (
                first.transactions.transaction() as scope,
                self.assertRaises(TransactionScopeError),
            ):
                second.identities.create(local, scope=scope)

    def test_current_identity_whole_queries_keep_exact_index_probes_as_graph_grows(self):
        from branespace.data_layer.oracle.governance.identity import current
        from branespace.kernel.domain.governance.identity import (
            LOCAL_IDENTITY_EVENT_TYPE,
            PRINCIPAL_BRANE_TYPE,
            PRIVATE_SPACE_BRANE_TYPE,
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            RESOURCE_OWNERSHIP_RELATION_TYPE,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        with self.native.session() as session:
            identity = session.local_bootstrap.ensure()
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        previous = 0
        growing = {"BRANES", "EVENTS", "RELATIONS", "RELATION_PARTICIPANTS"}
        for count in (1, 100):
            with (
                self.native.session(owner=True) as session,
                session.transactions.transaction() as scope,
            ):

                def brane(kind):
                    return session.service.create_brane_in_current_transaction(
                        scope=scope, brane_type=kind, actor_id="local.node.operator"
                    )

                def relation(kind, coordinates):
                    session.service.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=kind,
                        actor_id="local.node.operator",
                        participants=tuple(
                            RelationParticipant(role, RelationTargetType.BRANE, target, position)
                            for position, (role, target) in enumerate(coordinates, 1)
                        ),
                    )

                for _ in range(previous, count):
                    resource = brane("fixture.identity.resource")
                    relation(
                        RESOURCE_OWNERSHIP_RELATION_TYPE,
                        (
                            ("resource", resource.id),
                            ("owner", identity.principal_id),
                            ("space", identity.private_space_id),
                        ),
                    )
                    other, space = brane(PRINCIPAL_BRANE_TYPE), brane(PRIVATE_SPACE_BRANE_TYPE)
                    relation(
                        PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                        (("owner", other.id), ("space", space.id)),
                    )
            previous = count
            with (
                self.subTest(resources=count, other_spaces=count),
                self.native.session(owner=True) as session,
            ):
                connection = session.connection
                with connection.cursor() as cursor:
                    for table in growing:
                        cursor.callproc(
                            "DBMS_STATS.GATHER_TABLE_STATS", [self.native.owner.user, table]
                        )
                with session.transactions.read_snapshot():
                    self.assertEqual(session.identities.read(), identity)
                    session.ownership.require_private_scope(principal)
                with connection.cursor() as cursor:
                    index_tables = dict(
                        cursor.execute("SELECT index_name,table_name FROM user_indexes").fetchall()
                    )
                    for name, statement, parameters in (
                        (
                            "local",
                            current._LOCAL,
                            {
                                "identity_kind": LOCAL_IDENTITY_EVENT_TYPE,
                                "owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                            },
                        ),
                        (
                            "scope",
                            current._SCOPE,
                            {
                                "principal_id": identity.principal_id,
                                "private_space_id": identity.private_space_id,
                                "owner_kind": PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                            },
                        ),
                    ):
                        plan_id = "IDENTITY_" + name.upper() + "_" + str(count)
                        cursor.execute(
                            "EXPLAIN PLAN SET STATEMENT_ID='" + plan_id + "' FOR " + statement,
                            parameters,
                        )
                        plan = cursor.execute(
                            "SELECT operation,options,object_name FROM plan_table "
                            "WHERE statement_id=:plan_id ORDER BY id",
                            {"plan_id": plan_id},
                        ).fetchall()
                        self.assertTrue(
                            any(
                                operation == "INDEX"
                                and option == "RANGE SCAN"
                                and target == "IDENTITY_SPACE_PARTICIPANT_IDX"
                                for operation, option, target in plan
                            ),
                            plan,
                        )
                        if count == 100:
                            for operation, option, target in plan:
                                table = (
                                    target
                                    if operation == "TABLE ACCESS"
                                    else index_tables.get(target)
                                )
                                self.assertFalse(
                                    table in growing and "FULL" in (option or ""), plan
                                )
                connection.rollback()
