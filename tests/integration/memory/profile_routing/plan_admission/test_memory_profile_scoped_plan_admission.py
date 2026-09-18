from __future__ import annotations

import unittest

from .profile_scoped_plan_admission_claim_cases import (
    MemoryProfileScopedPlanAdmissionClaimCases,
)
from .profile_scoped_plan_admission_embedding_cases import (
    MemoryProfileScopedPlanAdmissionEmbeddingCases,
)
from .profile_scoped_plan_admission_route_cases import (
    MemoryProfileScopedPlanAdmissionRouteCases,
)


class MemoryProfileScopedPlanAdmissionTests(
    MemoryProfileScopedPlanAdmissionClaimCases,
    MemoryProfileScopedPlanAdmissionRouteCases,
    MemoryProfileScopedPlanAdmissionEmbeddingCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
