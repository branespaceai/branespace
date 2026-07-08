from __future__ import annotations

import sqlite3
import unittest

from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork


class SQLiteUnitOfWorkTests(unittest.TestCase):
    def test_commit_failure_rolls_back_active_transaction(self) -> None:
        connection = CommitFailingConnection()

        with (
            self.assertRaises(sqlite3.OperationalError),
            SQLiteUnitOfWork(connection).transaction(),  # type: ignore[arg-type]
        ):
            pass

        self.assertEqual(connection.calls, ["BEGIN IMMEDIATE", "COMMIT", "ROLLBACK"])
        self.assertFalse(connection.in_transaction)


class CommitFailingConnection:
    def __init__(self) -> None:
        self.in_transaction = False
        self.calls: list[str] = []

    def execute(self, statement: str) -> None:
        self.calls.append(statement)
        if statement == "BEGIN IMMEDIATE":
            self.in_transaction = True
            return
        if statement == "COMMIT":
            raise sqlite3.OperationalError("commit failed")
        if statement == "ROLLBACK":
            self.in_transaction = False
            return
        raise AssertionError(f"unexpected statement: {statement}")


if __name__ == "__main__":
    unittest.main()
