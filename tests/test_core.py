"""Tests for JSON Schema DFA Masker."""
import unittest
from json_schema_dfa_masker.core import EnumTrieDFA, JsonSchemaMasker


class TestJsonSchemaMasker(unittest.TestCase):
    def setUp(self):
        self.schema = {
            "type": "object",
            "required": ["action", "count"],
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string", "enum": ["search", "read"]},
                "count": {"type": "integer"},
                "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2},
            },
        }
        self.masker = JsonSchemaMasker(self.schema)

    def test_valid_prefix_and_complete_json(self):
        self.assertTrue(self.masker.accepts_prefix('{"action": "se'))
        self.assertTrue(self.masker.is_complete('{"action": "search", "count": 42}'))
        self.assertFalse(self.masker.is_complete('{"action": "search"'))

    def test_enum_and_candidate_masking(self):
        allowed = self.masker.mask_candidates('{"action": "se', ["arch", "lect", "nd"])
        self.assertEqual(allowed, ["arch"])
        self.assertFalse(self.masker.accepts_prefix('{"action": "delete"'))

    def test_required_keys_and_additional_properties_rejected(self):
        # Cannot close object before required keys are emitted
        self.assertFalse(self.masker.accepts_prefix('{"action": "read"}'))
        # Unknown key rejected when additionalProperties is False
        self.assertFalse(self.masker.accepts_prefix('{"unknown":'))

    def test_array_bounds_and_integer_rules(self):
        self.assertFalse(self.masker.accepts_prefix('{"action": "read", "count": 1.5}'))
        self.assertFalse(self.masker.accepts_prefix('{"action": "read", "count": 1, "tags": []}'))
        self.assertTrue(self.masker.is_complete('{"action": "read", "count": 1, "tags": ["a", "b"]}'))
        self.assertFalse(self.masker.accepts_prefix('{"action": "read", "count": 1, "tags": ["a", "b", "c"]}'))

    def test_enum_trie_dfa_errors(self):
        with self.assertRaises(ValueError):
            EnumTrieDFA([])
        with self.assertRaises(ValueError):
            JsonSchemaMasker({})
