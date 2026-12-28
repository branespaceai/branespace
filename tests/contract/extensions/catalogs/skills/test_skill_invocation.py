import unittest

from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
)


class SkillInvocationTests(unittest.TestCase):
    def test_money_paths_escapes_code_and_quotes_do_not_invoke(self):
        text = "/Users/me/project costs $50 and $12.50; \\$review; `$writing`\n> use $review\n```python\n$code\n```"
        self.assertEqual(explicit_skill_references(text), ())
