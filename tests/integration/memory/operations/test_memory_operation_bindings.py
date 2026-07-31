from __future__ import annotations

import unittest

from .memory_operation_binding_cases import (
    _MemoryOperationBindingDerivationCases,
    _MemoryOperationProfileCases,
)
from .memory_operation_dependency_cases import _MemoryOperationDependencyCases


class MemoryOperationProfileTests(_MemoryOperationProfileCases, unittest.TestCase):
    pass


class MemoryOperationDependencyTests(_MemoryOperationDependencyCases, unittest.TestCase):
    pass


class MemoryOperationBindingDerivationTests(
    _MemoryOperationBindingDerivationCases,
    unittest.TestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
