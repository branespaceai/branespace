from __future__ import annotations

import unittest

from .memory_profile_provider_database_admission_adversarial_cases import (
    MemoryProfileProviderDatabaseAdmissionAdversarialCases,
)
from .memory_profile_provider_database_admission_custody_cases import (
    MemoryProfileProviderDatabaseAdmissionCustodyCases,
)
from .memory_profile_provider_database_admission_support import (
    MemoryProfileProviderDatabaseAdmissionSupport,
)


class MemoryProfileProviderDatabaseAdmissionTests(
    MemoryProfileProviderDatabaseAdmissionSupport,
    MemoryProfileProviderDatabaseAdmissionCustodyCases,
    MemoryProfileProviderDatabaseAdmissionAdversarialCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
