"""Opt-in native console rehearsal; requires two fresh, visible confirmations.

Run directly with --interactive from a classic Windows console with all three
standard handles attached. The normal lifecycle test substitutes only its
terminal; this rehearsal uses the product's real local approval presenter.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import unittest

from tests.system.computer.windows.test_lifecycle import NativeWindowsPluginLifecycleTests
from tests.system.computer.windows.test_registry_lifecycle import (
    NativeWindowsRegistryLifecycleTests,
)


class _InteractiveLifecycle(NativeWindowsPluginLifecycleTests):
    def _approval_context(self):
        return contextlib.nullcontext()


class _InteractiveRegistry(NativeWindowsRegistryLifecycleTests):
    def _approval_context(self):
        return contextlib.nullcontext()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interactive", action="store_true", required=True)
    parser.add_argument("--registry", action="store_true")
    arguments = parser.parse_args()
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(
            _InteractiveRegistry if arguments.registry else _InteractiveLifecycle
        )
    )
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
