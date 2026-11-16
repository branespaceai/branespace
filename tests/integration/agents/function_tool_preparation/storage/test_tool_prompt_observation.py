"""A live tool's private catalog derivation never replaces fresh binding facts."""

import json
import subprocess
import sys
import unittest

from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.connections.catalog import saved_observations
from branespace.data_layer.sqlite.database.manager import database_path
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture


class SQLiteToolPromptObservationTests(RemoteExecutionFixture, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen

    def warm(self):
        self.arrange_profile()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        (self.prepared,) = self.profile.remote_tools
        self.builds = 0
        code = saved_observations._materialize_public_saved.__code__
        previous = sys.getprofile()

        def count(frame, event, _):
            if frame.f_code is code and event == "call":
                self.builds += 1

        self.addCleanup(sys.setprofile, previous)
        sys.setprofile(count)
        first, second = self.read(), self.read()
        self.assertEqual(first.selection, second.selection)
        self.assertEqual(self.builds, 1)

    def read(self):
        return self.prepared._binding_observation(maintenance=True, admitted_run=True,
                                                  _prompt_observations=self.observed)

    def corrupt(self, *, external):
        self.warm()
        sql = "UPDATE connections SET status='disabled', disabled_at=created_at WHERE connection_id=?"
        values = (self.connection.connection_id,)
        if external:
            result = subprocess.run([sys.executable, "-c",
                "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                str(database_path(self.home)), sql, json.dumps(values)],
                capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with self.provider.session() as storage, storage.transaction():
                storage._connection.execute(sql, values)
        with self.assertRaises(RuntimeError):
            self.read()
        self.assertFalse(self.source.requests())

    def test_local_binding_change_refuses_next_tool_exit(self):
        self.corrupt(external=False)

    def test_other_process_binding_change_refuses_next_tool_exit(self):
        self.corrupt(external=True)

    def test_operation_end_discards_private_derivation(self):
        self.warm()
        self.observed.close()
        with self.assertRaises(RuntimeError):
            self.read()
