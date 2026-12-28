"""Actual ordinary boundaries acquire fresh bounded evidence; audits remain explicit."""

import importlib.util
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.conversation_turns import (
    composition as conversation_session,
)
from branespace.data_layer.sqlite.agents.conversation_turns import provider as conversation
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.extensions.configuration import composition as configuration
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from tests.unit.substrate.storage.schema import test_current_maintenance as maintenance


class OrdinaryAdmissionTests(unittest.TestCase):
    @contextmanager
    def admission(self, module, **options):
        with ExitStack() as patches:
            acquire = patches.enter_context(
                patch.object(module, "require_current_session_admission", **options)
            )
            if module is conversation:
                patches.enter_context(
                    patch.object(conversation_session, "require_current_session_admission", acquire)
                )
            yield acquire

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "core.sqlite3"
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.bootstrap = SQLiteCoreStorageBootstrap(self.path)
        self.bootstrap.initialize(self.identity)
        self.connection = connect_existing_database(self.path)
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.revision = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)

    def variants(self, **overrides):
        pins = dict(expected_identity=self.identity, expected_revision=self.revision)
        pins.update(overrides)
        return (
            (
                conversation,
                conversation.SQLiteConversationStorageProvider(self.path, **pins),
                ConversationStorageError,
            ),
            (
                configuration,
                configuration.SQLitePluginConfigurationProvider(self.path, **pins),
                PluginConfigurationStorageError,
            ),
        )

    def test_restore_keeps_exact_history_pin_and_rejects_unpinned_anchored_history(self):
        store, prior, transition = maintenance.CurrentSchemaMaintenanceTests.transition(
            self.connection, self.identity, self.transactions
        )
        with self.transactions.transaction() as scope:
            restored = store.publish(transition, scope=scope)
        for expected in (None, prior, restored):
            for _, provider, error in self.variants(expected_history=expected):
                with self.subTest(history=expected, provider=type(provider).__name__):
                    if expected != restored:
                        with self.assertRaises(error), provider.session(readonly=True):
                            self.fail("restored history adopted without exact pin")
                    else:
                        with provider.session(readonly=True) as session, session.read_snapshot():
                            self.assertEqual(session.history.require_current(restored), restored)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleStagedAdmissionTests(unittest.TestCase):
    """The fresh set preserves raw evidence and rejects an incomplete native result."""

    def acquire(self, read):
        from branespace.data_layer.oracle.runtime.history import acquire_current_admission_records

        return acquire_current_admission_records(read=read)

    @staticmethod
    def record(role="storage_initialization", key=None, position=0, **values):
        from branespace.data_layer.oracle.runtime.history import _CURRENT_ADMISSION_COLUMNS

        return {
            **{column.rpartition(" AS ")[2]: None for column in _CURRENT_ADMISSION_COLUMNS},
            "record_role": role,
            "record_key": key,
            "record_position": position,
            **values,
        }

    def audit(self, count, **values):
        return self.record("storage_locator_audit", position=count, **values)

    def test_queue_snapshot_and_claim_bind_each_parts_deletion_scope_independently(self):
        from branespace.data_layer.common.agent_custody.inputs.personal_reads import input_query
        from branespace.data_layer.common.agent_custody.inputs.snapshot import queue_heads_query
        from branespace.data_layer.common.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.governance.identity import PrincipalScope

        native = _Native("oracle")
        session_id = str(uuid4())
        principal = PrincipalScope(str(uuid4()), str(uuid4()))
        heads_sql, heads = queue_heads_query(native, session_id, principal, True, "NULL")
        for claim in (False, True):
            with self.subTest(claim=claim):
                ctes, selection, _, inputs, _ = input_query(
                    native,
                    principal,
                    (),
                    session_id,
                    joined_links=True,
                    include_claim_command=claim,
                )
                self.assertTrue(heads.keys().isdisjoint(inputs), heads.keys() & inputs.keys())
                for sql, bindings in ((heads_sql, heads), (ctes + selection, inputs)):
                    for value in (principal.principal_id, principal.private_space_id):
                        (key,) = [name for name, bound in bindings.items() if bound == value]
                        self.assertIn(native.bind(key), sql)

    def test_missing_duplicate_dirty_or_overflow_audit_refuses_complete_result(self):
        payload = self.record(key=str(uuid4()))
        for label, values in (
            ("missing", (payload,)),
            ("duplicate", (payload, self.audit(1), self.audit(1))),
            ("empty", (self.audit(0),)),
            ("overflow", (*((payload,) * 65), self.audit(65))),
            ("boolean_count", (payload, self.audit(True))),
            ("nonintegral_count", (payload, self.audit(1.5))),
            ("key", (payload, self.audit(1, record_key="unexpected"))),
            ("payload", (payload, self.audit(1, storage_e_payload_json="{}"))),
        ):
            with self.subTest(case=label):
                calls = []

                def read(sql, parameters, calls=calls, values=values):
                    calls.append(sql)
                    return values

                with self.assertRaises(CoreStorageUnavailable):
                    self.acquire(read)
                self.assertEqual(len(calls), 1)

    def test_malformed_columns_and_locator_coordinates_refuse_the_whole_result(self):
        payload = self.record(key=str(uuid4()))
        missing = dict(payload)
        del missing["storage_e_id"]
        for label, changed in (
            ("not_record", None),
            ("missing_column", missing),
            ("extra_column", dict(payload, unexpected=1)),
            ("unknown_role", dict(payload, record_role="foreign")),
            ("nontext_role", dict(payload, record_role=None)),
            ("key_bytes", dict(payload, record_key="é" * 257)),
            ("nontext_key", dict(payload, record_key=1)),
            ("position_overflow", dict(payload, record_position=2**63)),
            ("position_underflow", dict(payload, record_position=-(2**63) - 1)),
            ("boolean_position", dict(payload, record_position=True)),
        ):
            calls = []

            def read(sql, parameters, calls=calls, changed=changed):
                calls.append(sql)
                return changed, self.audit(1)

            with self.subTest(case=label), self.assertRaises(CoreStorageUnavailable):
                self.acquire(read)
            self.assertEqual(len(calls), 1)

    def test_absent_target_remains_a_null_payload_row_for_the_original_decoder(self):
        missing = self.record(key=str(uuid4()))
        calls = []

        def read(sql, parameters):
            calls.append(sql)
            return missing, self.audit(1)

        self.assertEqual(self.acquire(read), (missing,))
        self.assertEqual(len(calls), 1)
