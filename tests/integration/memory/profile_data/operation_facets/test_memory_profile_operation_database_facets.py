from __future__ import annotations

import unittest

from .memory_profile_operation_database_facet_concurrency_cases import (
    _MemoryProfileOperationDatabaseFacetConcurrencyCases,
)
from .memory_profile_operation_database_facet_custody_cases import (
    _MemoryProfileOperationDatabaseFacetCustodyCases,
)
from .memory_profile_operation_database_facet_finalization_cases import (
    _MemoryProfileOperationDatabaseFacetFinalizationCases,
)
from .memory_profile_operation_database_facet_outcome_cases import (
    _MemoryProfileOperationDatabaseFacetOutcomeCases,
)
from .memory_profile_operation_database_facet_release_cases import (
    _MemoryProfileOperationDatabaseFacetReleaseCases,
)
from .memory_profile_operation_database_facet_support import (
    _MemoryProfileOperationDatabaseFacetAssertions,
)


class MemoryProfileOperationDatabaseFacetTests(
    _MemoryProfileOperationDatabaseFacetAssertions,
    _MemoryProfileOperationDatabaseFacetCustodyCases,
    _MemoryProfileOperationDatabaseFacetFinalizationCases,
    _MemoryProfileOperationDatabaseFacetReleaseCases,
    _MemoryProfileOperationDatabaseFacetConcurrencyCases,
    _MemoryProfileOperationDatabaseFacetOutcomeCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
