from __future__ import annotations

import unittest

from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_claim_cases import (
    MemoryProfileScopedCallerEvidenceClaimCases,
)
from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_finalization_cases import (
    MemoryProfileScopedCallerEvidenceFinalizationCases,
)
from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_seal_cases import (
    MemoryProfileScopedCallerEvidenceSealCases,
)
from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_support import (
    MemoryProfileScopedCallerEvidenceSupport,
)


class MemoryProfileScopedCallerEvidenceTests(
    MemoryProfileScopedCallerEvidenceClaimCases,
    MemoryProfileScopedCallerEvidenceFinalizationCases,
    MemoryProfileScopedCallerEvidenceSealCases,
    MemoryProfileScopedCallerEvidenceSupport,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
