from __future__ import annotations

import unittest

from .memory_operation_app_contract_architecture_cases import (
    _MemoryBindingConstructorReferenceHelperCases,
    _MemoryOperationAppContractArchitectureCases,
)
from .memory_operation_app_invocation_architecture_cases import (
    _MemoryOperationAppInvocationArchitectureCases,
    _MemorySemanticAdmissionArchitectureCases,
)
from .memory_operation_app_mediation_architecture_cases import (
    _MemoryOperationAppMediationArchitectureCases,
)


class MemoryBindingConstructorReferenceHelperTests(
    _MemoryBindingConstructorReferenceHelperCases,
    unittest.TestCase,
):
    pass


class MemoryOperationAppArchitectureTests(
    _MemoryOperationAppContractArchitectureCases,
    _MemoryOperationAppMediationArchitectureCases,
    _MemoryOperationAppInvocationArchitectureCases,
    unittest.TestCase,
):
    pass


class MemorySemanticAdmissionArchitectureTests(
    _MemorySemanticAdmissionArchitectureCases,
    unittest.TestCase,
):
    pass
