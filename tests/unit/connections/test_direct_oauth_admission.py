import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor

from branespace.app.services.governance.capabilities.invocations.oauth_admission import (
    DirectOAuthAdmission,
)


class DirectOAuthAdmissionTests(unittest.TestCase):
    def test_admission_is_exact_one_use_and_cannot_be_copied_or_serialized(self):
        request, runtime = object(), object()
        admission = DirectOAuthAdmission(request, runtime)
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(admission)
        for wrong in ((object(), runtime), (request, object())):
            with self.assertRaises(ValueError):
                admission.consume(*wrong)
        admission.consume(request, runtime)
        with self.assertRaises(ValueError):
            admission.consume(request, runtime)

    def test_concurrent_invokers_cannot_both_enter_maintenance(self):
        request, runtime = object(), object()
        admission = DirectOAuthAdmission(request, runtime)

        def consume(_):
            try:
                admission.consume(request, runtime)
            except ValueError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(sum(executor.map(consume, range(8))), 1)
