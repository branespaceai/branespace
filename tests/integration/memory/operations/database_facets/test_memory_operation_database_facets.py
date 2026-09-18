from __future__ import annotations

import unittest

from .memory_operation_database_facet_classification_cases import (
    _MemoryOperationDatabaseFacetClassificationCases,
)
from .memory_operation_database_facet_custody_cases import (
    _MemoryOperationDatabaseFacetCustodyCases,
)
from .memory_operation_database_facet_transaction_cases import (
    _MemoryOperationDatabaseFacetTransactionCases,
)


class MemoryOperationDatabaseFacetBridgeTests(
    _MemoryOperationDatabaseFacetClassificationCases,
    _MemoryOperationDatabaseFacetCustodyCases,
    _MemoryOperationDatabaseFacetTransactionCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
