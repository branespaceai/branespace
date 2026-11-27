"""Prompt-owned canonical configuration omits SQL without retaining authority."""

import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.registration_storage.fixture import runtime, storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    REVIEW,
    SelectionFixture,
)
from tests.integration.extensions.catalogs.test_selected_client_selections import (
    write_graph_fixture,
)
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver
from tests.support.substrate.database import mutate_native_from_process


class SelectionProvenanceContract(SelectionFixture):
    def prepare_selection(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            self.registration = commands.register_from_controlling_terminal(**arguments)
        self.selected = self.select(query=query)
        self._graph_code = self.selection_module().read_registration_graph.__code__

    def selection_module(self):
        path = (
            "sqlite.governance.connections.oauth_registration_selections"
            if self.dialect == "sqlite"
            else self.dialect + ".tools.registration_selections"
        )
        return import_module("branespace.data_layer." + path)

    def owner(self):
        return PreparationObservations(
            provider=self.provider,
            history=self.provider.expected_history,
            require_local=lambda: None,
        )

    def acquire(self, owner, *, current=False, paired=False):
        statements = []
        graphs = []
        original = LeaseConnection._invoke_native
        previous = sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is self._graph_code:
                graphs.append(True)
            if previous is not None:
                previous(frame, event, argument)

        def capture(handle, call, *args, **kwargs):
            if (
                getattr(call, "__name__", "") in ("execute", "executemany", "executescript")
                and args
                and type(args[0]) is str
                and args[0].lstrip().upper().startswith(("SELECT", "WITH"))
            ):
                statements.append(args[0])
            return original(handle, call, *args, **kwargs)

        with owner.stage() as stage:
            proof = stage.session.observe_prompt_reads(dependency="authorization")
            registrations = stage.session.registration_store(
                require_origin_current=self.deny_admission
            )
            selections = stage.session.registration_selection_store(
                require_choice_current=self.deny_admission
            )
            sys.setprofile(profile)
            try:
                with (
                    patch.object(LeaseConnection, "_invoke_native", capture)
                    if self.dialect == "sqlite"
                    else nullcontext()
                ):
                    if paired:
                        result = selections.get_current_with_registration(
                            registration_slot_digest=self.registration.payload["slot_digest"],
                            selection_slot_digest=self.selected.payload["slot_digest"],
                        )
                    elif current:
                        result = (
                            registrations.get_current(self.registration.payload["slot_digest"]),
                            selections.get_current(self.selected.payload["slot_digest"]),
                        )
                    else:
                        result = (
                            registrations.get_registration(
                                self.registration.payload["registration_id"]
                            ),
                            selections.get_selection(self.selected.payload["selection_id"]),
                        )
            finally:
                sys.setprofile(previous)
        return result, statements, len(graphs), proof is not None

    def assert_warm(self, acquisition):
        _, statements, graphs, proof = acquisition
        # A native adapter without protected proof must run the original reader.
        self.assertEqual(graphs == 0, proof)
        if self.dialect == "sqlite":
            self.assertEqual(statements, [])

    def assert_cold(self, acquisition):
        self.assertGreater(acquisition[2], 0)
        if self.dialect == "sqlite":
            # Both exact publications, their canonical graphs and the parent
            # set must run; a separate redundant native proof query need not.
            self.assertGreaterEqual(len(acquisition[1]), 5)
            self.assertEqual(
                sum("WHERE oauth_registration_id = ?" in sql for sql in acquisition[1]), 1
            )
            self.assertEqual(
                sum("WHERE oauth_selection_id = ?" in sql for sql in acquisition[1]), 1
            )
            self.assertEqual(
                sum("b.brane_type AS b_brane_type" in sql for sql in acquisition[1]), 2
            )

    def corrupt_selection(self, writer):
        table = "[__core__].branes" if self.dialect == "sqlserver" else "branes"
        write_graph_fixture(
            writer,
            f"UPDATE {table} SET brane_type=? WHERE id=?",
            ("fixture.invalid.selection", self.selected.payload["selection_id"]),
        )

    def test_prompt_reuse_crosses_factories_but_current_heads_are_fresh(self):
        with self.owner() as owner:
            cold = self.acquire(owner)
            expected = cold[0]
            warm = self.acquire(owner)
            returned = warm[0]
            self.assertEqual(returned, expected)
            self.assert_cold(cold)
            self.assert_warm(warm)
            current = self.acquire(owner, current=True)
            self.assertEqual(current[0], expected)
            if self.dialect == "sqlite":
                self.assertLessEqual(len(cold[1]), 6)
                self.assertEqual(sum("current_slot_head_keys" in sql for sql in current[1]), 2)
                self.assertEqual(
                    len(current[1]), 2
                )  # Both fresh heads share the native phase proof.
            object.__setattr__(returned[0], "payload", {"reader_mutation": True})
            object.__setattr__(returned[1], "payload", {"reader_mutation": True})
            self.assertEqual(self.acquire(owner)[0], expected)
            # A human wait discards prompt reuse; a new prompt cannot inherit it.
            owner.discard_prompt_facts()
            self.assert_cold(self.acquire(owner))
        with self.owner() as next_prompt:
            self.assert_cold(self.acquire(next_prompt))

    def test_committed_local_graph_change_invalidates_historical_provenance(self):
        with self.owner() as owner:
            self.acquire(owner)
            self.assert_warm(self.acquire(owner))
            with self.provider.session() as writer, writer.transaction():
                self.corrupt_selection(writer)
            with self.assertRaises(RegistrationSelectionUnavailable):
                self.acquire(owner)

    def test_foreign_process_graph_change_invalidates_historical_provenance(self):
        with self.owner() as owner:
            self.acquire(owner)
            self.assert_warm(self.acquire(owner))
            generation = self.provider.local_changes.prompt_generation
            if self.dialect == "sqlite":
                script = """import json,sqlite3,sys
path,identity=json.loads(sys.stdin.read())
with sqlite3.connect(path) as db:
 db.execute('UPDATE branes SET brane_type=? WHERE id=?',('fixture.invalid.selection',identity))
"""
                subprocess.run(
                    [sys.executable, "-c", script],
                    input=json.dumps([str(self.path), self.selected.payload["selection_id"]]),
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
            else:
                table = "[__core__].branes" if self.dialect == "sqlserver" else "branes"
                marker = (
                    (lambda name: ":" + name)
                    if self.dialect == "oracle"
                    else (lambda name: "%(" + name + ")s")
                )
                mutate_native_from_process(
                    self,
                    self.provider,
                    dialect=self.dialect,
                    statement=f"UPDATE {table} SET brane_type={marker('kind')} WHERE id={marker('id')}",
                    parameters={
                        "kind": "fixture.invalid.selection",
                        "id": self.selected.payload["selection_id"],
                    },
                )
            self.assertEqual(self.provider.local_changes.prompt_generation, generation)
            with self.assertRaises(RegistrationSelectionUnavailable):
                self.acquire(owner)

    def test_rollback_and_replaced_validator_cannot_reuse_prompt_provenance(self):
        with self.owner() as owner:
            self.acquire(owner)
            with (
                patch.object(
                    self.selection_module(),
                    "read_registration_graph",
                    side_effect=RegistrationSelectionUnavailable,
                ),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                self.acquire(owner)
            with self.assertRaisesRegex(ValueError, "host_preparation_observation_unavailable"):
                self.acquire(owner)
        with self.owner() as owner:
            expected = self.acquire(owner)[0]
            with (
                self.provider.session() as writer,
                self.assertRaisesRegex(RuntimeError, "rollback"),
                writer.transaction(),
            ):
                self.corrupt_selection(writer)
                raise RuntimeError("rollback")
            actual = self.acquire(owner)
            self.assertEqual(actual[0], expected)
            self.assert_cold(actual)

    def test_retired_current_slots_do_not_revoke_or_revive_historical_records(self):
        with self.owner() as owner:
            expected = self.acquire(owner)[0]
            self.assertEqual(self.acquire(owner, current=True)[0], expected)
            with self.provider.session() as writer, writer.transaction() as scope:
                selections = writer.registration_selection_store(
                    require_choice_current=self.deny_admission
                )
                selections.clear(
                    scope=scope, expected=selections.get_slot(self.selected.payload["slot_digest"])
                )
                registrations = writer.registration_store(
                    require_origin_current=self.deny_admission
                )
                registrations.retire(
                    scope=scope,
                    expected=registrations.get_slot(self.registration.payload["slot_digest"]),
                    actor_id="local.node.operator",
                )
            self.assertEqual(self.acquire(owner, current=True)[0], (None, None))
            self.assertEqual(self.acquire(owner)[0], expected)

    def test_replaced_current_graph_validator_bypasses_same_phase_memo(self):
        with self.owner() as owner, owner.stage() as stage:
            store = stage.session.registration_selection_store(
                require_choice_current=self.deny_admission
            )
            slot = self.selected.payload["slot_digest"]
            self.assertEqual(store.get_current(slot), self.selected)
            with (
                patch.object(
                    self.selection_module(),
                    "read_registration_graph",
                    side_effect=RegistrationSelectionUnavailable,
                ),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                store.get_current(slot)

    def test_current_pair_reuses_checked_heads_only_under_complete_prompt_proof(self):
        with self.owner() as owner:
            expected = self.acquire(owner)[0]
            for index in range(2):
                actual = self.acquire(owner, paired=True)
                self.assertEqual(actual[0], expected)
                if self.dialect == "sqlite":
                    statements = actual[1]
                    self.assertTrue(actual[3], "The fixture must exercise protected prompt reuse")
                    self.assertEqual(
                        sum("current_pair_heads" in sql for sql in statements), 1 - index
                    )
                    self.assertLessEqual(len(statements), 3)
                    self.assertFalse(any("current_slot_head_keys" in sql for sql in statements))
            returned = actual[0]
            object.__setattr__(returned[0], "payload", {"reader_mutation": True})
            object.__setattr__(returned[1], "payload", {"reader_mutation": True})
            self.assertEqual(self.acquire(owner, paired=True)[0], expected)
            owner.discard_prompt_facts()
            self.assert_cold(self.acquire(owner, paired=True))
        with self.owner() as next_prompt:
            self.assert_cold(self.acquire(next_prompt, paired=True))

    def test_current_pair_replacement_and_rollback_discard_retained_configuration(self):
        with self.owner() as owner:
            self.acquire(owner, paired=True)
            self.acquire(owner, paired=True)
            self.advance_parent()
            expected = self.registration, self.selected
            self.assertEqual(self.acquire(owner, paired=True)[0], expected)
            with (
                self.provider.session() as writer,
                self.assertRaisesRegex(RuntimeError, "rollback"),
                writer.transaction(),
            ):
                self.corrupt_selection(writer)
                raise RuntimeError("rollback")
            actual = self.acquire(owner, paired=True)
            self.assertEqual(actual[0], expected)
            self.assert_cold(actual)

    def test_current_pair_writer_reads_slots_each_time_and_sees_its_own_change(self):
        with self.owner() as owner:
            expected = self.acquire(owner, paired=True)[0]
            self.acquire(owner, paired=True)
            with (
                self.provider.session() as writer,
                writer.transaction(),
                owner.bind_session(writer),
            ):
                store = writer.registration_selection_store(
                    require_choice_current=self.deny_admission
                )
                arguments = dict(
                    registration_slot_digest=self.registration.payload["slot_digest"],
                    selection_slot_digest=self.selected.payload["slot_digest"],
                )
                self.assertEqual(store.get_current_with_registration(**arguments), expected)
                self.corrupt_selection(writer)
                with self.assertRaises(RegistrationSelectionUnavailable):
                    store.get_current_with_registration(**arguments)

    @contextmanager
    def pair_writer_phase(self, owner):
        with (
            self.provider.phase_session(
                readonly=False,
                expected_history=self.provider.expected_history,
            ) as lease,
            lease.admitted_readback_transaction() as (session, scope, _),
            owner.bind_session(session),
        ):
            yield session, scope

    def measured_writer_pair(self, session):
        store = session.registration_selection_store(require_choice_current=self.deny_admission)
        code, reads, previous = type(store)._read_current_pair.__code__, [], sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is code:
                reads.append(True)
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            result = store.get_current_with_registration(
                registration_slot_digest=self.registration.payload["slot_digest"],
                selection_slot_digest=self.selected.payload["slot_digest"],
            )
        finally:
            sys.setprofile(previous)
        return result, len(reads)

    def test_current_pair_admitted_writer_reuses_only_its_pristine_excluded_phase(self):
        with self.owner() as owner:
            expected = self.acquire(owner, paired=True)[0]
            for _ in range(2):
                with self.pair_writer_phase(owner) as (session, _):
                    eligible = (
                        fixed_writer_reads_excluded(session)
                        and session.transactions._observation_witness() is not None
                    )
                    first, cold = self.measured_writer_pair(session)
                    second, warm = self.measured_writer_pair(session)
                    self.assertEqual((first, second), (expected, expected))
                    self.assertEqual(
                        cold, 1
                    )  # No prompt or previous writer can supply the first read.
                    self.assertEqual(warm, 0 if eligible else 1)
                    if self.dialect == "sqlite":
                        self.assertTrue(eligible)

    def test_current_pair_writer_rechecks_after_savepoint_rollback_and_releases_nothing(self):
        released = []
        with self.owner() as owner:
            expected = self.acquire(owner, paired=True)[0]
            with self.assertRaises(TransactionScopeError):
                with self.pair_writer_phase(owner) as (session, scope):
                    self.assertEqual(self.measured_writer_pair(session)[0], expected)
                    phase = session.transactions._storage_phase
                    checkpoint = phase.checkpoint(scope)
                    begin = (
                        "SAVE TRANSACTION config_probe"
                        if self.dialect == "sqlserver"
                        else "SAVEPOINT config_probe"
                    )
                    rollback = (
                        "ROLLBACK TRANSACTION config_probe"
                        if self.dialect == "sqlserver"
                        else "ROLLBACK TO SAVEPOINT config_probe"
                    )
                    write_graph_fixture(session, begin, ())
                    self.corrupt_selection(session)
                    with self.assertRaises(RegistrationSelectionUnavailable):
                        self.measured_writer_pair(session)
                    write_graph_fixture(session, rollback, ())
                    if self.dialect not in ("oracle", "sqlserver"):
                        write_graph_fixture(session, "RELEASE SAVEPOINT config_probe", ())
                    result, reads = self.measured_writer_pair(session)
                    self.assertEqual(result, expected)
                    self.assertEqual(reads, 1)  # Restored bytes do not restore the native proof.
                    phase.require_unchanged(scope, checkpoint)
                released.append(True)
            self.assertEqual(released, [])
            with self.pair_writer_phase(owner) as (session, _):
                result, reads = self.measured_writer_pair(session)
                self.assertEqual((result, reads), (expected, 1))

    def test_current_pair_next_writer_rejects_foreign_change_without_local_notification(self):
        with self.owner() as owner:
            with self.pair_writer_phase(owner) as (session, _):
                self.measured_writer_pair(session)
                self.measured_writer_pair(session)
            generation = self.provider.local_changes.prompt_generation
            table = "[__core__].branes" if self.dialect == "sqlserver" else "branes"
            sql = f"UPDATE {table} SET brane_type='fixture.invalid.selection' WHERE id=?"
            identity = self.selected.payload["selection_id"]
            if self.dialect == "sqlite":
                script = (
                    "import json,sqlite3,sys; p,s,k=json.loads(sys.stdin.read()); "
                    "c=sqlite3.connect(p); c.execute(s,(k,)); c.commit(); c.close()"
                )
                subprocess.run(
                    [sys.executable, "-c", script],
                    input=json.dumps([str(self.path), sql, identity]),
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
            else:
                marker = ":record" if self.dialect == "oracle" else "%(record)s"
                mutate_native_from_process(
                    self,
                    self.provider,
                    dialect=self.dialect,
                    statement=sql.replace("?", marker),
                    parameters={"record": identity},
                )
            self.assertEqual(self.provider.local_changes.prompt_generation, generation)
            with (
                self.assertRaises(RegistrationSelectionUnavailable),
                self.pair_writer_phase(owner) as (session, _),
            ):
                self.measured_writer_pair(session)

    def test_current_pair_warm_writer_does_not_hide_substituted_validator(self):
        with self.owner() as owner, self.pair_writer_phase(owner) as (session, _):
            self.measured_writer_pair(session)
            with (
                patch.object(
                    self.selection_module(),
                    "read_registration_graph",
                    side_effect=RegistrationSelectionUnavailable,
                ) as changed,
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                self.measured_writer_pair(session)
            changed.assert_called_once()

    def test_current_pair_replaced_validator_cannot_hide_behind_a_prompt_hit(self):
        with self.owner() as owner:
            self.acquire(owner, paired=True)
            self.acquire(owner, paired=True)
            with (
                patch.object(
                    self.selection_module(),
                    "read_registration_graph",
                    side_effect=RegistrationSelectionUnavailable,
                ),
                self.assertRaises(RegistrationSelectionUnavailable),
            ):
                self.acquire(owner, paired=True)

    def test_current_pair_rejects_local_and_foreign_projection_mutation(self):
        table = (
            "[__core__].external_authorization_registration_selection_slots"
            if self.dialect == "sqlserver"
            else "external_authorization_registration_selection_slots"
        )
        sql = f"UPDATE {table} SET revision=revision+1 WHERE slot_digest=?"
        slot = self.selected.payload["slot_digest"]
        for foreign in (False, True):
            with self.subTest(foreign=foreign), self.owner() as owner:
                self.acquire(owner, paired=True)
                warm = self.acquire(owner, paired=True)
                if self.dialect == "sqlite":
                    self.assertTrue(warm[3])
                    self.assertFalse(any("current_pair_heads" in sql for sql in warm[1]))
                generation = self.provider.local_changes.prompt_generation
                if foreign and self.dialect == "sqlite":
                    script = (
                        "import json,sqlite3,sys; p,s,k=json.loads(sys.stdin.read()); "
                        "c=sqlite3.connect(p); c.execute(s,(k,)); c.commit(); c.close()"
                    )
                    subprocess.run(
                        [sys.executable, "-c", script],
                        input=json.dumps([str(self.path), sql, slot]),
                        text=True,
                        capture_output=True,
                        check=True,
                        timeout=10,
                    )
                elif foreign:
                    marker = ":slot" if self.dialect == "oracle" else "%(slot)s"
                    mutate_native_from_process(
                        self,
                        self.provider,
                        dialect=self.dialect,
                        statement=sql.replace("?", marker),
                        parameters={"slot": slot},
                    )
                else:
                    with self.provider.session() as writer, writer.transaction():
                        write_graph_fixture(writer, sql, (slot,))
                if foreign:
                    self.assertEqual(self.provider.local_changes.prompt_generation, generation)
                with self.assertRaises(RegistrationSelectionUnavailable):
                    self.acquire(owner, paired=True)
            with self.provider.session() as writer, writer.transaction():
                write_graph_fixture(writer, sql.replace("revision+1", "revision-1"), (slot,))

    def advance_parent(self, *, select=True):
        registration = type(self.registration)(
            dict(self.registration.payload)
            | {
                "registration_id": str(uuid4()),
            }
        )
        with self.provider.session() as writer, writer.transaction() as scope:
            registrations = writer.registration_store(require_origin_current=lambda *_: None)
            registrations.publish(
                scope=scope,
                expected=registrations.get_slot(registration.payload["slot_digest"]),
                registration=registration,
                actor_id="local.node.operator",
            )
            self.registration = registration
            if select:
                selection = type(self.selected)(
                    dict(self.selected.payload)
                    | {
                        "selection_id": str(uuid4()),
                        "revision": self.selected.payload["revision"] + 1,
                        "registration_id": registration.payload["registration_id"],
                        "registration_record_digest": registration.digest,
                    }
                )
                selections = writer.registration_selection_store(
                    require_choice_current=lambda *_: None
                )
                selections.publish(
                    scope=scope,
                    expected=selections.get_slot(selection.payload["slot_digest"]),
                    selection=selection,
                )
                self.selected = selection

    def test_parent_audit_keeps_all_publications_across_physical_batches(self):
        selected = [self.selected]
        for _ in range(4):
            self.advance_parent()
            selected.append(self.selected)
        with (
            self.provider.session(readonly=True) as reader,
            reader.read_snapshot(),
            patch(
                "branespace.data_layer.common.authorization_journal.source.selection_history._BATCH",
                2,
            ),
        ):
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            self.assertEqual(store.audit(self.selected.payload["slot_digest"]).revision, 5)
            for record in selected:
                self.assertEqual(store.get_selection(record.payload["selection_id"]), record)

    def test_historical_registration_cutoff_rejects_later_choice_with_old_parent(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
            SELECTION_EVENT_SOURCE,
            selection_event,
        )

        original = self.selected
        self.advance_parent(select=False)
        candidate = type(original)(
            dict(original.payload) | {"selection_id": str(uuid4()), "revision": 2}
        )
        with self.provider.session() as writer, writer.transaction():
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            first = store._publication(original.payload["selection_id"])
            self.assertEqual(store.get_selection(original.payload["selection_id"]), original)
            kind, payload = selection_event(
                store.get_slot(original.payload["slot_digest"]), candidate
            )
            later = writer.events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            store._require_historical_parents(original, first)
            with self.assertRaises(RegistrationSelectionUnavailable):
                store._require_historical_parents(candidate, later)

    def test_source_and_connection_parent_cutoffs_are_independent(self):
        binding = self.selected.payload["consumer_binding"]["remote_source_binding"]
        with (
            self.assertRaisesRegex(RuntimeError, "restore source"),
            self.provider.session() as writer,
            writer.transaction() as scope,
        ):
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            first = store._publication(self.selected.payload["selection_id"])
            source = writer.remote_sources.get(binding["source_brane_id"])
            writer.remote_sources.compare_and_set(
                scope=scope,
                expected=source,
                replacement=replace(source, revision=source.revision + 1, state="disabled"),
            )
            store._require_historical_parents(self.selected, first)
            with self.assertRaises(RegistrationSelectionUnavailable), store._snapshot():
                store._require_historical_parents(
                    self.selected, replace(first, sequence=writer.events.head_sequence() + 1)
                )
            raise RuntimeError("restore source")
        with self.provider.session() as writer, writer.transaction():
            self.assertEqual(writer.remote_sources.get(binding["source_brane_id"]), source)
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            created = writer.events.get_event_at_sequence(
                self.selected.payload["connection_revision"]
            )
            later = writer.events.append(
                event_type=created.event_type,
                source=created.source,
                actor_id=created.actor_id,
                payload=created.payload,
            )
            store._require_historical_parents(self.selected, first)
            with self.assertRaises(RegistrationSelectionUnavailable):
                store._require_historical_parents(
                    self.selected, replace(first, sequence=later.sequence + 1)
                )

    def test_parent_rows_reject_wrong_envelopes_and_missing_canonical_registration(self):
        from branespace.data_layer.common.authorization_journal.source import selection_history

        # Keep native acquisition/decoding, but fault its returned canonical rows.
        # Immutable stored events and their append-only guards are untouched.
        original = selection_history._rows
        for role, field in (
            ("source", "actor_id"),
            ("connection", "source"),
            ("registration", None),
        ):
            changed = []

            def corrupt(*args, role=role, field=field, changed=changed, **kwargs):
                for raw in original(*args, **kwargs):
                    raw = dict(raw)
                    if raw.get("parent_role") == role:
                        changed.append(True)
                        if field is None:
                            continue
                        raw = dict(raw) | {field: "fixture.foreign.owner"}
                    yield raw

            with (
                self.subTest(role=role),
                self.provider.session(readonly=True) as reader,
                reader.read_snapshot(),
            ):
                store = reader.registration_selection_store(
                    require_choice_current=self.deny_admission
                )
                fact = store._publication(self.selected.payload["selection_id"])
                store._require_historical_parents(self.selected, fact)
                with (
                    patch.object(selection_history, "_rows", corrupt),
                    self.assertRaises(RegistrationSelectionUnavailable),
                ):
                    store._require_historical_parents(self.selected, fact)
                with (
                    patch.object(selection_history, "_rows", corrupt),
                    self.assertRaises(RegistrationSelectionUnavailable),
                ):
                    store.audit(self.selected.payload["slot_digest"])
                self.assertTrue(
                    changed, "The native parent query did not reach the injected canonical row"
                )

    def test_foreign_slot_duplicate_publication_cannot_hide_from_audit(self):
        with self.provider.session() as writer, writer.transaction():
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            fact = store._publication(self.selected.payload["selection_id"])
            writer.events.append(
                event_type=fact.event_type,
                source=fact.source,
                actor_id=fact.actor_id,
                payload=dict(fact.payload) | {"slot_digest": "sha256:" + "a" * 64},
            )
            with self.assertRaises(RegistrationSelectionUnavailable):
                store.audit(self.selected.payload["slot_digest"])

    def test_empty_slot_and_missing_projection_keep_distinct_canonical_evidence(self):
        from branespace.data_layer.common.authorization_journal.source.current_slot import (
            read_current_slot,
        )

        event = (
            self.selection_module().event_from_row
            if self.dialect == "sqlite"
            else self.selection_module()._event
        )
        slot = self.selected.payload["slot_digest"]
        with self.provider.session() as writer, writer.transaction():
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            self.assertEqual(
                read_current_slot(
                    store, "sha256:" + "9" * 64, kind="selection", dialect=self.dialect, event=event
                ),
                ((), None),
            )
            heads, pointer = read_current_slot(
                store, slot, kind="selection", dialect=self.dialect, event=event
            )
            self.assertEqual((len(heads), pointer["last_event_id"]), (1, heads[0].id))
            table = (
                "[__core__].external_authorization_registration_selection_slots"
                if self.dialect == "sqlserver"
                else "external_authorization_registration_selection_slots"
            )
            write_graph_fixture(writer, f"DELETE FROM {table} WHERE slot_digest=?", (slot,))
            after, pointer = read_current_slot(
                store, slot, kind="selection", dialect=self.dialect, event=event
            )
            self.assertEqual(after, heads)
            self.assertIsNone(pointer)
            with self.assertRaises(RegistrationSelectionUnavailable):
                store.get_current(slot)


class SelectionProvenanceTests(SelectionProvenanceContract, unittest.TestCase):
    dialect = "sqlite"
    reopen = runtime.SQLiteRuntimeStorageTests.reopen

    def setUp(self):
        self.sqlite_setup()
        self.prepare_selection()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectionProvenanceTests(SelectionProvenanceContract, unittest.TestCase):
    dialect = "postgresql"
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        self.postgres_setup()
        self.prepare_selection()

    def test_foreign_slot_duplicate_publication_cannot_hide_from_audit(self):
        from psycopg.errors import UniqueViolation

        from branespace.data_layer.common.authorization_journal.source import selection_history
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.tools.registration_selections import (
            PostgreSQLAuthorizationRegistrationSelectionStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        selection_id, slot = (
            self.selected.payload[name] for name in ("selection_id", "slot_digest")
        )
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            original = store._publication(selection_id)
            expected = store.audit(slot)
        foreign_slot, duplicate_id = "sha256:" + "a" * 64, str(uuid4())
        self.assertNotEqual(slot, foreign_slot)
        statement = "INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (%s,%s,%s,%s,%s)"
        parameters = (
            duplicate_id,
            original.event_type,
            original.actor_id,
            original.source,
            json.dumps(to_json_compatible(dict(original.payload) | {"slot_digest": foreign_slot})),
        )
        index_query = (
            "SELECT indexrelid::text AS identity,indisunique FROM pg_index "
            "WHERE indexrelid='external_authorization_selection_identity'::regclass"
        )
        with open_connection(self.native_operator_destination) as database:
            index = database.execute(index_query).fetchone()
            self.assertIsNotNone(index)
            self.assertIs(index["indisunique"], True)
            # PostgreSQL prevents this corruption at INSERT, independently of
            # the changed slot. Preserve that native protection as an assertion.
            with (
                database.transaction(force_rollback=True),
                self.assertRaises(UniqueViolation) as rejected,
            ):
                database.execute(statement, parameters)
            self.assertEqual(
                rejected.exception.diag.constraint_name, "external_authorization_selection_identity"
            )
            # Only this disposable operator transaction may bypass the index.
            # The real audit reads its uncommitted duplicate on the same native
            # connection, with no retained owner or altered permission verdict.
            with database.transaction(force_rollback=True):
                database.execute("DROP INDEX external_authorization_selection_identity")
                database.execute(statement, parameters)
                rows = database.execute(
                    "SELECT id,oauth_slot_digest FROM events WHERE oauth_selection_id=%s ORDER BY sequence",
                    (selection_id,),
                ).fetchall()
                self.assertEqual(
                    [(row["id"], row["oauth_slot_digest"]) for row in rows],
                    [(original.id, slot), (duplicate_id, foreign_slot)],
                )
                store = PostgreSQLAuthorizationRegistrationSelectionStore(
                    database,
                    transactions=PostgreSQLUnitOfWork(database),
                    require_choice_current=self.deny_admission,
                )
                reached, previous = [], sys.gettrace()
                code = selection_history.publications.__code__

                def observe(frame, event, argument):
                    if (
                        frame.f_code is code
                        and event == "exception"
                        and argument[0] is RegistrationSelectionUnavailable
                    ):
                        values = frame.f_locals
                        key = values["key"]
                        reached.append(
                            (
                                key,
                                values["raw"]["id"],
                                getattr(values["result"].get(key), "id", None),
                            )
                        )
                    if previous is not None:
                        previous(frame, event, argument)
                    return observe

                sys.settrace(observe)
                try:
                    with self.assertRaises(RegistrationSelectionUnavailable):
                        store.audit(slot)
                finally:
                    sys.settrace(previous)
                self.assertEqual(reached, [(selection_id, duplicate_id, original.id)])
            # PostgreSQL rolls back the DDL and corrupt event together. Check
            # the same index identity, then reopen the normal selected reader.
            self.assertEqual(database.execute(index_query).fetchone(), index)
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            self.assertEqual(store._publication(selection_id), original)
            self.assertEqual(store.audit(slot), expected)


class MySQLSelectionProvenanceTests(SelectionProvenanceContract, mysql._MySQLAuthorizationFixture):
    dialect = "mysql"

    def setUp(self):
        super().setUp()
        self.prepare_selection()


class OracleSelectionProvenanceTests(
    SelectionProvenanceContract, oracle._OracleAuthorizationFixture
):
    dialect = "oracle"

    def setUp(self):
        super().setUp()
        self.prepare_selection()


class SQLServerSelectionProvenanceTests(
    SelectionProvenanceContract, sqlserver._SQLServerAuthorizationFixture
):
    dialect = "sqlserver"

    def setUp(self):
        super().setUp()
        self.prepare_selection()
