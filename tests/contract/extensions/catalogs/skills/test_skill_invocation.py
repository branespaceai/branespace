import unittest

from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
)


class SkillInvocationTests(unittest.TestCase):
    def test_dollar_amounts_keep_numeric_skill_names_available_by_qualification(self):
        text = "/100k We have a $100k budget. $5 $1,000 $20m $2bn $PATH $3d $local.app:100k $name"
        self.assertEqual(explicit_skill_references(text), ("100k", "3d", "local.app:100k", "name"))
        self.assertEqual(explicit_skill_references("We have a $100k budget"), ())

    def test_money_paths_escapes_code_and_quotes_do_not_invoke(self):
        text = "/Users/me/project costs $50 and $12.50; \\$review; `$writing`\n> use $review\n```python\n$code\n```"
        self.assertEqual(explicit_skill_references(text), ())
