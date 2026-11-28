"""Attribution ranks verified Core call sites and bounds inspection on checkout."""

import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.common.transactions.connections import operation
from branespace.data_layer.sqlite.transactions import write_queue
from branespace.kernel.ports.substrate import storage


def _frame(module, *, parent=None, line=100):
    return SimpleNamespace(
        f_globals=vars(module),
        f_code=SimpleNamespace(co_filename=module.__file__),
        f_lineno=line,
        f_back=parent,
    )


def _site(frame):
    with patch.object(operation.sys, "_getframe", return_value=frame):
        return operation.acquisition_site()


class AcquisitionSiteTests(unittest.TestCase):
    def test_nearest_verified_host_operation_takes_priority_over_storage(self):
        host = _frame(storage, parent=_frame(storage, line=95), line=42)
        forged = _frame(storage, parent=host, line=19)
        forged.f_globals = dict(vars(storage))
        caller = _frame(write_queue, parent=forged)
        self.assertEqual(_site(caller), "kernel.ports.substrate.storage:42")
        caller.f_back = None
        self.assertEqual(_site(caller), "data_layer.sqlite.transactions.write_queue:100")

    @unittest.skipUnless(find_spec("oracledb"), "requires the optional Oracle driver")
    def test_direct_oracle_entry_and_more_specific_storage_caller(self):
        from branespace.data_layer.oracle.database import connection, statements

        entry = _frame(connection)
        self.assertEqual(_site(entry), "data_layer.oracle.database.connection:100")
        entry.f_back = _frame(statements, line=31)
        self.assertEqual(_site(entry), "data_layer.oracle.database.statements:31")

    def test_private_metadata_stays_out_and_unavailable_inspection_is_harmless(self):
        foreign = _frame(storage)
        foreign.f_code.co_filename = "/private/credential"
        self.assertEqual(_site(foreign), "unavailable")
        # A legitimate site beyond the bounded stack walk cannot become a holder label.
        frame = _frame(storage)
        for _ in range(70):
            frame = _frame(operation, parent=frame)
        self.assertEqual(_site(frame), "unavailable")
        with patch.object(operation.sys, "_getframe", side_effect=RuntimeError("private detail")):
            self.assertEqual(operation.acquisition_site(), "unavailable")
