import unittest

from branespace.app.services.extensions.management.skills.catalog import InstalledSkill
from branespace.app.services.extensions.management.skills.invocation import (
    explicit_skill_references,
    resolve_explicit_skills,
)
from branespace.kernel.domain.extensions.skills import PluginSkillDeclaration


class SkillInvocationTests(unittest.TestCase):
    def test_dollar_and_leading_slash_share_exact_names(self):
        self.assertEqual(
            explicit_skill_references("/review please use $writing and $local.work:review"),
            ("review", "writing", "local.work:review"),
        )

    def test_money_paths_escapes_code_and_quotes_do_not_invoke(self):
        text = "/Users/me/project costs $50 and $12.50; \\$review; `$writing`\n> use $review\n```python\n$code\n```"
        self.assertEqual(explicit_skill_references(text), ())

    def test_ambiguous_names_require_the_qualified_identity(self):
        skills = tuple(
            InstalledSkill(
                plugin,
                "0.1.0",
                "sha256:" + "a" * 64,
                "sha256:" + "b" * 64,
                PluginSkillDeclaration("review", "Review", "skills/review/SKILL.md"),
            )
            for plugin in ("local.first", "local.second")
        )
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            resolve_explicit_skills("$review", skills)
        self.assertEqual(
            resolve_explicit_skills("$local.first:review", skills), ("local.first:review",)
        )
        with self.assertRaisesRegex(ValueError, "unavailable"):
            resolve_explicit_skills("$missing", skills)

    def test_unclosed_and_longer_fences_do_not_invoke_examples(self):
        self.assertEqual(explicit_skill_references("```sh\n$example"), ())
        self.assertEqual(
            explicit_skill_references("~~~sh\n$example\n~~~~\nUse $review"), ("review",)
        )
        self.assertEqual(explicit_skill_references("Open $review/file or /tmp/$review"), ())
        self.assertEqual(explicit_skill_references("/123 do this"), ("123",))
