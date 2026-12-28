from __future__ import annotations

import unittest
from contextlib import closing
from threading import Event, Thread, current_thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)


class FunctionToolProfileGrantExecutionTests(unittest.TestCase):
    def test_authorization_waits_for_currentness_without_holding_the_writer(self):
        harness = profile_fixture.FunctionToolProfilePreparationTests.harness(self)
        profile = prepare_function_tool_profile(
            **profile_fixture.FunctionToolProfilePreparationTests.arguments(self, harness)
        )
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        inspection = grants.inspect()
        held, requested = Event(), Event()
        observed = {}
        owner_thread, real_gate = current_thread(), snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        original = grants._require_current

        class ObservedGate:
            def __enter__(self):
                if current_thread() is owner_thread:
                    requested.set()
                real_gate.acquire()

            def __exit__(self, *_args):
                real_gate.release()

        def currentness(session, scope):
            # Retained plugin callbacks can enter this runtime lane.
            with snapshot_imports.plugin_runtime_callback_gate():
                return original(session, scope)

        def other_run():
            with snapshot_imports.plugin_runtime_callback_gate():
                held.set()
                observed["requested"] = requested.wait(2)
                with closing(connect_existing_database(database_path(harness.home))) as database:
                    database.execute("PRAGMA busy_timeout = 100")
                    try:
                        with SQLiteUnitOfWork(database).transaction():
                            observed["writer_available"] = True
                    except SQLiteWriterAdmissionTimeout:
                        observed["writer_available"] = False

        with (
            patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedGate()),
            patch.object(grants, "_require_current", side_effect=currentness),
        ):
            thread = Thread(target=other_run)
            thread.start()
            try:
                self.assertTrue(held.wait(2))
                grants.authorize_all(
                    grant_requirements_snapshot_id=inspection.grant_requirements_snapshot_id,
                    expected_preset_revision=inspection.preset_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.http",
                )
            finally:
                thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(observed["requested"])
        self.assertTrue(observed["writer_available"])
        self.assertTrue(
            all(item.grant_status == "active" for item in grants.inspect().requirements)
        )
        self.assertEqual(harness.requests(), [])


if __name__ == "__main__":
    unittest.main()
