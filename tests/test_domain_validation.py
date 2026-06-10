from __future__ import annotations

import unittest

from branespace.kernel.domain.events import EventValidationError
from branespace.kernel.domain.events import require_non_empty as require_event_value
from branespace.kernel.domain.settings import SettingsValidationError
from branespace.kernel.domain.settings import require_non_empty as require_setting_value


class DomainValidationTests(unittest.TestCase):
    def test_event_required_string_rejects_non_string_with_domain_error(self) -> None:
        with self.assertRaises(EventValidationError):
            require_event_value("event_type", 42)  # type: ignore[arg-type]

    def test_setting_required_string_rejects_non_string_with_domain_error(self) -> None:
        with self.assertRaises(SettingsValidationError):
            require_setting_value("key", 42)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
