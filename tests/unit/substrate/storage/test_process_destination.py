"""Native mutation fixtures cross process boundaries without serializing secrets."""

import multiprocessing
import os
import pickle
import secrets
import unittest
from dataclasses import replace
from hashlib import sha256

from branespace.data_layer.mysql.database.connection import MySQLDestination
from branespace.data_layer.oracle.database.connection import OracleDestination
from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
from branespace.data_layer.sqlserver.database.connection import SQLServerDestination
from tests.support.substrate.process_destination import process_destination


def _read_in_child(destination, digest, result):
    result.put(sha256(destination.password().encode()).hexdigest() == digest)


class ProcessDestinationTests(unittest.TestCase):
    def test_every_native_destination_keeps_only_a_temporary_reference(self):
        secret = secrets.token_urlsafe(24)
        def password():
            return secret
        destinations = (
            PostgreSQLDestination("127.0.0.1", 5432, "fixture", "fixture", "fixture", password),
            OracleDestination("127.0.0.1", 1522, "FREEPDB1", "FIXTURE", "FIXTURE", password),
            MySQLDestination("127.0.0.1", 3306, "fixture", "fixture", password),
            SQLServerDestination("127.0.0.1", 1433, "fixture", "dbo", "fixture", password),
        )
        process = multiprocessing.get_context("spawn")
        before = {key for key in os.environ if key.startswith("BRANESPACE_TEST_CHILD_PASSWORD_")}
        for original in destinations:
            with self.subTest(engine=type(original).__name__):
                results = process.Queue()
                with process_destination(original) as destination:
                    self.assertNotIn(secret.encode(), pickle.dumps(destination))
                    self.assertEqual(replace(destination, password=original.password), original)
                    child = process.Process(target=_read_in_child,
                        args=(destination, sha256(secret.encode()).hexdigest(), results))
                    child.start()
                child.join(10)
                if child.is_alive():
                    child.terminate()
                    child.join(5)
                    self.fail("Fixture child did not settle")
                self.assertEqual(child.exitcode, 0)
                self.assertIs(results.get(timeout=5), True)
                results.close()
                self.assertEqual({key for key in os.environ
                    if key.startswith("BRANESPACE_TEST_CHILD_PASSWORD_")}, before)

    def test_exception_retires_the_parent_reference(self):
        destination = MySQLDestination("127.0.0.1", 3306, "fixture", "fixture", lambda: "unused")
        with (self.assertRaisesRegex(RuntimeError, "fixture"),
              process_destination(destination) as forwarded):
            reference = forwarded.password.args[0]
            raise RuntimeError("fixture")
        self.assertNotIn(reference, os.environ)
