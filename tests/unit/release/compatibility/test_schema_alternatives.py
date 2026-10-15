import unittest

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    validate_schema_value,
)


class SchemaAlternativeTests(unittest.TestCase):
    def validate(self, value, schema):
        validate_schema_value(value, schema=schema, root=schema, path="$", depth=0)

    def test_exactly_one_alternative_is_required(self):
        schema = {"oneOf": [{"const": "safari"}, {"const": "firefox"}]}
        self.validate("safari", schema)
        self.validate("firefox", schema)
        for invalid in ("unknown", {}, True, None):
            with self.subTest(invalid=invalid), self.assertRaises(CompatibilityLockError):
                self.validate(invalid, schema)

    def test_ambiguous_matching_branches_are_rejected(self):
        with self.assertRaises(CompatibilityLockError):
            self.validate("firefox", {"oneOf": [{"const": "firefox"}, {"type": "string"}]})

    def test_alternatives_follow_references_and_preserve_parent_constraints(self):
        schema = {
            "type": "string",
            "maxLength": 7,
            "$defs": {"browser": {"const": "firefox"}},
            "oneOf": [{"$ref": "#/$defs/browser"}, {"const": 12}, {"const": "too-long-name"}],
        }
        self.validate("firefox", schema)
        for invalid in (12, "too-long-name"):
            with self.subTest(invalid=invalid), self.assertRaises(CompatibilityLockError):
                self.validate(invalid, schema)

    def test_malformed_and_recursive_alternatives_fail_closed(self):
        for choices in ([], {}, None, ["firefox"]):
            with self.subTest(choices=choices), self.assertRaises(CompatibilityLockError):
                self.validate("firefox", {"oneOf": choices})
        schema = {"$defs": {"loop": {"oneOf": [{"$ref": "#/$defs/loop"}]}}, "$ref": "#/$defs/loop"}
        with self.assertRaises(CompatibilityLockError):
            self.validate("firefox", schema)
