"""Closed Memory facts preserve fresh grants and defer all changed frontiers."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.data_layer.common.transactions.fact_readers import FactComponents
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.memory.currentness import MemoryParticipantFactsRequest
from branespace.kernel.ports.substrate.transactions import TransactionError, TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class MemoryParticipantFactsContract:
    def test_projection_grant_set_preserves_scalar_order_absence_and_canonical_drift(self):
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
        )
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError

        self.prepare_facts()
        missing = replace(self.grant, capability_name="fixture.absent")
        wanted = (self.grant, missing, self.grant)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.selected.session() as session, session.transaction():
            store = session.scoped_permissions
            expected = tuple(store.get(**asdict(grant)) for grant in wanted)
            with meter.enabled(), meter.measure("projection_set"):
                self.assertEqual(store.get_projection_set(grants=wanted), expected)
            with meter.enabled(), meter.measure("empty_set"):
                self.assertEqual(store.get_projection_set(grants=()), ())
            # The consumption owner compares raw rows with its captured set.
            # A contradictory latest event must not change this reader into
            # the separately available canonical reconciliation interface.
            session.events.append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                source="fixture.invalid.authority",
                actor_id="fixture.operator",
                payload=asdict(self.grant) | {"authority_scope": self.grant_payload},
            )
            self.assertEqual(store.get_projection_set(grants=wanted), expected)
            with self.assertRaises(ScopedPermissionGrantReadError):
                store.get_current_with_event_revision(**asdict(self.grant))
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["projection_set"]["product"]["execute"], 1)
        self.assertEqual(
            report["windows"].get("empty_set", {}).get("product", {}).get("execute", 0), 0
        )

    def _mutate_projection_grants(self, session, assignment):
        table = (
            "[__core__].scoped_permission_grants"
            if self.dialect == "sqlserver"
            else "scoped_permission_grants"
        )
        sql = "UPDATE " + table + " SET " + assignment
        if self.dialect in ("sqlite", "postgresql"):
            session._connection.execute(sql).close()
        else:
            import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                session._connection, sql
            )

    def test_projection_grant_set_preserves_raw_revocation_and_malformed_refusal(self):
        self.prepare_facts()
        with self.selected.session() as session, session.transaction():
            store = session.scoped_permissions
            original = store.get_projection_set(grants=(self.grant,))[0]
            self._mutate_projection_grants(
                session,
                "status='revoked',revoked_by='fixture.operator',revoked_at='2026-11-18T00:00:00.000Z'",
            )
            scalar = store.get(**asdict(self.grant))
            self.assertNotEqual(scalar, original)
            self.assertEqual(scalar.status.value, "revoked")
            self.assertEqual(store.get_projection_set(grants=(self.grant,)), (scalar,))
            self._mutate_projection_grants(session, "authority_scope_json='{}'")
            with self.assertRaises(ValueError) as scalar_error:
                store.get(**asdict(self.grant))
            with self.assertRaises(type(scalar_error.exception)):
                store.get_projection_set(grants=(self.grant,))

    def test_projection_grant_set_runs_substituted_scalar_and_validator(self):
        self.prepare_facts()
        with self.selected.session(readonly=True) as session, session.read_snapshot():
            store = session.scoped_permissions
            self.assertIsNotNone(store.get_projection_set(grants=(self.grant,))[0])
            with (
                patch.object(store, "get", side_effect=RuntimeError("scalar veto")) as called,
                self.assertRaisesRegex(RuntimeError, "scalar veto"),
            ):
                store.get_projection_set(grants=(self.grant,))
            self.assertEqual(called.call_count, 1)
            module = import_module(type(store).__module__)
            with (
                patch.object(
                    module, "ScopedPermissionGrant", side_effect=RuntimeError("selector veto")
                ) as called,
                self.assertRaisesRegex(RuntimeError, "selector veto"),
            ):
                store.get_projection_set(grants=(self.grant,))
            self.assertEqual(called.call_count, 1)
            decoder = "record_from_row" if self.dialect == "sqlite" else "_record_from_row"
            with (
                patch.object(module, decoder, side_effect=RuntimeError("decoder veto")) as called,
                self.assertRaisesRegex(RuntimeError, "decoder veto"),
            ):
                store.get_projection_set(grants=(self.grant,))
            self.assertEqual(called.call_count, 1)
            if self.dialect == "postgresql":
                with patch.object(module, "_KEY_PREDICATE", module._KEY_PREDICATE + " AND 1=0"):
                    self.assertIsNone(store.get(**asdict(self.grant)))
                    self.assertEqual(store.get_projection_set(grants=(self.grant,)), (None,))
            if self.dialect not in ("sqlite", "postgresql"):
                with (
                    patch.object(
                        store._rows, "validate", side_effect=RuntimeError("coordinate veto")
                    ) as called,
                    self.assertRaisesRegex(RuntimeError, "coordinate veto"),
                ):
                    store.get_projection_set(grants=(self.grant,))
                self.assertEqual(called.call_count, 1)

    def test_pair_authority_is_one_snapshot_with_current_grants_and_scoped_runtime_changes(self):
        self.prepare_facts()
        request = replace(
            self.request.authority,
            runtime_cursors=self.request.authority.runtime_cursors[:1],
            settings_plugin_ids=(),
        )
        name = (
            "_resource_read_phase"
            if hasattr(self.selected, "_resource_read_phase")
            else "phase_session"
        )
        opened = getattr(type(self.selected), name)
        modes = []

        @contextmanager
        def acquire(provider, **options):
            with opened(provider, **options) as owner:
                modes.append(
                    options["readonly"]
                    if name == "phase_session"
                    else owner._session._idle_proof._readonly
                )
                yield owner

        with patch.object(type(self.selected), name, acquire):
            facts = self.selected.memory_pair_authority_facts(request)
        self.assertEqual(modes, [True])
        self.assertEqual(facts.request, request)
        self.assertEqual(facts.scoped_grants[0].record.status.value, "active")
        self.assertEqual(facts.runtime_changes[0].changed_keys, frozenset())
        with self.selected.session() as writer:
            self.change_grant(writer, revoke=True)
            with writer.transaction():
                writer.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    source=PLUGIN_EVENT_SOURCE,
                    actor_id="test-user",
                    payload={"plugin_id": "test.unrelated"},
                )
        facts = self.selected.memory_pair_authority_facts(request)
        self.assertEqual(facts.scoped_grants[0].record.status.value, "revoked")
        self.assertIn(("plugin_runtime", "test.unrelated"), facts.runtime_changes[0].changed_keys)
        self.assertFalse(facts.runtime_changes[0].affects((("plugin_runtime", "test.memory"),)))

        @contextmanager
        def lost_cleanup(provider, **options):
            with opened(provider, **options) as owner:
                yield owner
            if self.dialect == "sqlite":
                # The private SQLite reader reports cleanup failure directly.
                raise CoreStorageUnavailable("SQLite read cleanup could not be confirmed.")
            owner._session._fact_cleanup_receipt.confirmed = False

        with (
            patch.object(type(self.selected), name, lost_cleanup),
            self.assertRaises(
                CoreStorageUnavailable if self.dialect == "sqlite" else TransactionScopeError
            ),
        ):
            self.selected.memory_pair_authority_facts(request)
        foreign_history = replace(
            request.history, identity=replace(request.history.identity, store_id=str(uuid4()))
        )
        foreign = replace(
            request,
            history=foreign_history,
            runtime_cursors=(
                replace(request.runtime_cursors[0], store_id=foreign_history.identity.store_id),
            ),
        )
        with self.assertRaises((TransactionError, CoreStorageUnavailable)):
            self.selected.memory_pair_authority_facts(foreign)

    def prepare_facts(self):
        provider = self.provider() if callable(self.provider) else self.provider
        payload = {"fixture": "memory-participant"}
        self.grant = ScopedPermissionGrant(
            "test.memory.caller",
            "memory.observe",
            RiskClass.HIGH,
            "test.memory.scope.v1",
            scoped_authority_scope_digest(payload),
        )
        self.grant_payload = payload
        with provider.session() as writer:
            with writer.transaction():
                writer.lifecycle.install(
                    plugin_id="test.memory",
                    name="Memory fixture",
                    version="1.0.0",
                    source_root="/fixture/memory",
                    manifest_path="/fixture/memory/plugin.json",
                )
                writer.settings.upsert(
                    plugin_id="test.memory",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:" + "b" * 64,
                    revision=str(uuid4()),
                    settings={"value": 1},
                )
            self.change_grant(writer)
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            cursor = session.preparation_changes.read().cursor
        self.selected = replace(provider, expected_history=history)
        self.request = MemoryParticipantFactsRequest(
            str(uuid4()),
            RuntimeAuthorityRequest(
                history,
                (cursor, cursor),
                ("test.memory",),
                (self.grant,),
            ),
            cursor,
        )

    def change_grant(self, writer, *, revoke=False):
        service = ScopedPermissionGrantService(
            grants=writer.scoped_permissions, events=writer.events, transactions=writer.transactions
        )
        values = dict(
            caller_plugin_id=self.grant.caller_plugin_id,
            capability_name=self.grant.capability_name,
            risk_class=self.grant.risk_class,
            authority_scope_schema_id=self.grant.authority_scope_schema_id,
            authority_scope_digest=self.grant.authority_scope_digest,
            actor_id="test-user",
        )
        if revoke:
            service.revoke(**values)
        else:
            service.grant(**values, authority_scope=self.grant_payload)

    def test_fresh_memory_facts_match_owners_and_keep_revocation_and_detachment(self):
        self.prepare_facts()
        # Prime only the physical profile; every measured acquisition still
        # executes the complete fresh query, with no retained payload or verdict.
        self.selected.memory_participant_facts(self.request)
        for status in ("active", "revoked", "active"):
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("memory"):
                result = self.selected.memory_participant_facts(self.request)
            self.assertFalse(result.needs_full_read)
            self.assertEqual(result.authority.scoped_grants[0].record.status.value, status)
            self.assertIsNot(result.request, self.request)
            with self.selected.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    result.activation_facts,
                    session.lifecycle.current_activation_facts(plugin_ids=("test.memory",)),
                )
                self.assertEqual(
                    result.authority.settings,
                    (("test.memory", session.settings.get(plugin_id="test.memory")),),
                )
                self.assertEqual(
                    result.metadata_changes.cursor, session.preparation_changes.read().cursor
                )
            self.assertTrue(meter.report()["valid"])
            if self.dialect in {"sqlite", "postgresql"}:
                self.assertEqual(meter.report()["windows"]["memory"]["product"]["execute"], 1)
            object.__setattr__(result.authority.settings[0][1], "revision", "caller-mutated")
            fresh = self.selected.memory_participant_facts(self.request)
            self.assertNotEqual(fresh.authority.settings[0][1].revision, "caller-mutated")
            with self.selected.session() as writer:
                self.change_grant(writer, revoke=status == "active")
        # No settings or activation owner is requested by the Recall shape.
        recall = replace(
            self.request,
            authority=replace(
                self.request.authority,
                settings_plugin_ids=(),
                scoped_grants=(replace(self.grant, capability_name="memory.recall"),),
            ),
        )
        result = self.selected.memory_participant_facts(recall)
        self.assertFalse(result.needs_full_read)
        self.assertEqual(result.activation_facts, ())
        self.assertIsNone(result.authority.scoped_grants[0].record)

    def test_memory_frontier_misses_drop_payload_and_preserve_full_reader_semantics(self):
        self.prepare_facts()
        original = self.request
        with self.selected.session() as session, session.transaction():
            session.events.append(
                event_type="test.memory.audit", source="test.memory", actor_id=None, payload={}
            )
        self.assertFalse(self.selected.memory_participant_facts(original).needs_full_read)
        with self.selected.session() as session, session.transaction():
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.unrelated"},
            )
        miss = self.selected.memory_participant_facts(original)
        self.assertTrue(miss.needs_full_read)
        self.assertIsNone(miss.authority)
        self.assertEqual(miss.activation_facts, ())
        self.assertIsNone(miss.metadata_changes)
        with self.selected.session(readonly=True) as session, session.read_snapshot():
            changes = session.preparation_changes.read(
                cursor=original.authority.runtime_cursors[0], runtime_only=True
            )
        self.assertFalse(changes.invalidate_all)
        self.assertIn(("plugin_runtime", "test.unrelated"), changes.changed_keys)
        self.assertFalse(changes.affects((("plugin_runtime", "test.memory"),)))
        current = changes.cursor
        request = replace(
            original,
            authority=replace(original.authority, runtime_cursors=(current, current)),
            embedding_metadata_cursor=current,
        )
        self.assertFalse(self.selected.memory_participant_facts(request).needs_full_read)
        # Runtime-only publications are unchanged, but the full metadata
        # frontier must notice settings and change-back events independently.
        with self.selected.session() as session, session.transaction():
            for value in (2, 1):
                session.events.append(
                    event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
                    source=PLUGIN_SETTINGS_EVENT_SOURCE,
                    actor_id="test-user",
                    payload={"plugin_id": "test.memory", "value": value},
                )
        self.assertTrue(self.selected.memory_participant_facts(request).needs_full_read)
        self.assertTrue(
            self.selected.memory_participant_facts(
                replace(request, embedding_metadata_cursor=None)
            ).needs_full_read
        )
        invalid = replace(current, event_id=str(uuid4()))
        self.assertTrue(
            self.selected.memory_participant_facts(
                replace(
                    request,
                    authority=replace(request.authority, runtime_cursors=(invalid, current)),
                )
            ).needs_full_read
        )
        self.assertEqual(original.authority.runtime_cursors, self.request.authority.runtime_cursors)

    def test_memory_probe_rejects_malformed_evidence_and_withholds_failed_cleanup(self):
        self.prepare_facts()
        original = FactComponents.read

        def corrupt(components, *args, **kwargs):
            return tuple(
                dict(row, memory_frontier_0_changed=2)
                if row["record_role"] == "memory_frontier_0_row"
                else row
                for row in original(components, *args, **kwargs)
            )

        with patch.object(FactComponents, "read", corrupt), self.assertRaises(ValueError):
            self.selected.memory_participant_facts(self.request)
        name = (
            "_resource_read_phase"
            if hasattr(self.selected, "_resource_read_phase")
            else "phase_session"
        )
        opened = getattr(type(self.selected), name)

        @contextmanager
        def failed_cleanup(provider, **options):
            with opened(provider, **options) as owner:
                yield owner
            raise RuntimeError("fixture cleanup acknowledgement lost")

        with (
            patch.object(type(self.selected), name, failed_cleanup),
            self.assertRaises(RuntimeError),
        ):
            self.selected.memory_participant_facts(self.request)
        self.assertFalse(self.selected.memory_participant_facts(self.request).needs_full_read)
        with self.assertRaises(ValueError):
            replace(
                self.request,
                authority=replace(
                    self.request.authority,
                    scoped_grants=(replace(self.grant, capability_name="fixture.other"),),
                ),
            )

    def test_joined_memory_facts_keep_the_original_read_phase_and_detach_every_result(self):
        self.prepare_facts()
        expected = self.selected.memory_participant_facts(self.request)
        with (
            self.selected.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("joined"):
                result = session.memory_participant_facts(self.request)
            self.assertEqual(result, expected)
            self.assertTrue(meter.report()["valid"])
            if self.dialect in {"sqlite", "postgresql"}:
                expected_guards = 0
                self.assertEqual(
                    meter.report()["windows"]["joined"]["product"]["execute"],
                    1 + expected_guards,
                )
                # The enclosing admitted visit owns native entry/exit checks;
                # this exact payload program does not create another boundary.
                self.assertEqual(
                    sum(
                        call["method"] == "execute"
                        and not call["driver_internal"]
                        and any(site.endswith(":readonly_observation") for site in call["sites"])
                        for call in meter.report()["calls"]
                    ),
                    expected_guards,
                )
            object.__setattr__(result.authority.settings[0][1], "revision", "caller-mutated")
            self.assertEqual(session.memory_participant_facts(self.request), expected)
            # Writer acknowledgement bookkeeping cannot supply a replacement
            # baseline for this readonly join's original admission witness.
            phase = session.transactions._storage_phase
            with patch.object(phase, "_accepted", (phase, object())):
                self.assertEqual(session.memory_participant_facts(self.request), expected)
            self.assertEqual(
                session.settings.get(plugin_id="test.memory"), expected.authority.settings[0][1]
            )
            expired = session.memory_participant_facts
        with self.assertRaises(TransactionScopeError):
            expired(self.request)
        with (
            self.selected.session(readonly=True) as plain,
            plain.read_snapshot(),
            self.assertRaises(TransactionScopeError),
        ):
            plain.memory_participant_facts(self.request)
        with (
            self.selected.phase_session() as owner,
            owner.admitted_transaction() as (writer, _, _),
            self.assertRaises(TransactionScopeError),
        ):
            writer.memory_participant_facts(self.request)
        with self.selected.session() as writer:
            self.change_grant(writer, revoke=True)
        with (
            self.selected.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                session.memory_participant_facts(self.request)
                .authority.scoped_grants[0]
                .record.status.value,
                "revoked",
            )

    def test_joined_memory_fixed_reader_shares_checkpoint_but_substitution_is_bracketed(self):
        self.prepare_facts()
        with (
            self.selected.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            phase = session.transactions._storage_phase
            with patch.object(phase, "checkpoint", wraps=phase.checkpoint) as checked:
                expected = session.memory_participant_facts(self.request)
                checked.assert_not_called()
                original = FactComponents.read
                with patch.object(
                    FactComponents,
                    "read",
                    lambda self, *args, **kwargs: original(self, *args, **kwargs),
                ):
                    self.assertEqual(session.memory_participant_facts(self.request), expected)
                self.assertEqual(checked.call_count, 2)

    def test_fixed_join_rollback_is_refused_before_the_outer_visit_releases(self):
        self.prepare_facts()
        returned = released = False
        with self.assertRaises((TransactionError, CoreStorageUnavailable)):
            with (
                self.selected.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                phase = session.transactions._storage_phase
                with patch.object(phase, "checkpoint", wraps=phase.checkpoint) as checked:
                    self.assertFalse(session.memory_participant_facts(self.request).needs_full_read)
                    checked.assert_not_called()
                returned = True
                if self.dialect == "sqlserver":
                    with session._connection.cursor() as cursor:
                        cursor.execute("ROLLBACK TRANSACTION")
                else:
                    session._connection.rollback()
            released = True
        self.assertTrue(returned)
        self.assertFalse(released)
        self.assertFalse(self.selected.memory_participant_facts(self.request).needs_full_read)

    def test_joined_memory_facts_refuse_foreign_participants_and_replaced_native_snapshot(self):
        self.prepare_facts()
        with (
            self.selected.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            phase = session.transactions._storage_phase
            with self.selected.session(readonly=True) as foreign:
                with (
                    patch.object(foreign.transactions, "_storage_phase", phase),
                    self.assertRaises(TransactionScopeError),
                ):
                    foreign.memory_participant_facts(self.request)
                with (
                    patch.object(session, "settings", foreign.settings),
                    self.assertRaises(TransactionScopeError),
                ):
                    session.memory_participant_facts(self.request)
        original = FactComponents.read
        acquired = None
        replaced = False

        def replace_snapshot(components, *args, **kwargs):
            nonlocal replaced
            result = original(components, *args, **kwargs)
            if not replaced:
                replaced = True
                if self.dialect == "sqlserver":
                    cursor = session._connection.cursor()
                    try:
                        cursor.execute("ROLLBACK TRANSACTION")
                    finally:
                        cursor.close()
                else:
                    session._connection.rollback()
            return result

        with (
            self.assertRaises((TransactionError, CoreStorageUnavailable)),
            self.selected.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
            patch.object(FactComponents, "read", replace_snapshot),
        ):
            acquired = session.memory_participant_facts(self.request)
        self.assertTrue(replaced)
        self.assertIsNone(acquired)
        self.assertFalse(self.selected.memory_participant_facts(self.request).needs_full_read)

    def test_writer_facts_use_exact_scope_and_rollback_keeps_the_committed_frontier(self):
        self.prepare_facts()
        expected = self.selected.memory_participant_facts(self.request)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            self.selected.phase_session() as owner,
            owner.transaction() as (session, scope),
        ):
            for invalid in (None, object()):
                with self.assertRaises(TransactionScopeError):
                    session.memory_participant_facts(self.request, scope=invalid)
            self.assertEqual(session.memory_participant_facts(self.request, scope=scope), expected)
            session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.unrelated"},
            )
            changed = session.memory_participant_facts(self.request, scope=scope)
            self.assertFalse(changed.needs_full_read)
            self.assertEqual(changed.request, self.request)
            self.assertIn(
                ("plugin_runtime", "test.unrelated"),
                changed.authority.runtime_changes[0].changed_keys,
            )
            expired = session.memory_participant_facts
            raise RuntimeError("rollback fixture")
        with self.assertRaises(TransactionScopeError):
            expired(self.request, scope=scope)
        self.assertEqual(self.selected.memory_participant_facts(self.request), expected)


class SQLiteMemoryParticipantFactsTests(MemoryParticipantFactsContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory())) / "home"
        initialize_selected_core(home)
        self.provider = self.enterContext(select_core_storage(home)).conversation_storage()


class PostgreSQLMemoryParticipantFactsTests(
    MemoryParticipantFactsContract, PostgreSQLRestoreFixture
):
    dialect = "postgresql"


class MySQLMemoryParticipantFactsTests(MemoryParticipantFactsContract, MySQLRestoreFixture):
    dialect = "mysql"


class OracleMemoryParticipantFactsTests(MemoryParticipantFactsContract, OracleRestoreFixture):
    dialect = "oracle"


class SQLServerMemoryParticipantFactsTests(MemoryParticipantFactsContract, SQLServerRestoreFixture):
    dialect = "sqlserver"
