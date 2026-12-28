"""Тесты структурной валидации по JSON Schema (`mblib/schema.py`)."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mblib import SCHEMA_PATH, load_block  # noqa: E402
from mblib.schema import SchemaError, SchemaValidator, format_path  # noqa: E402

SKLAD_PATH = ROOT / "examples" / "sklad.json"


class SchemaValidatorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)
        cls.sklad = load_block(SKLAD_PATH)

    def test_sklad_example_valid(self):
        findings = self.validator.validate(self.sklad)
        self.assertEqual(findings, [])

    def test_x_platform_registry_loaded(self):
        self.assertIn("status", self.validator.platform)
        self.assertIn("registerRecords", self.validator.platform)
        self.assertTrue(self.validator.platform_mark("purpose").startswith("нет в 1С:"))
        self.assertTrue(self.validator.platform_mark("type").startswith("в 1С не напрямую:"))
        self.assertEqual(self.validator.platform_mark("synonym"), "")

    def test_unsupported_keyword_raises_schema_error(self):
        bad_schema = {"type": "object", "dependentRequired": {"a": ["b"]}}
        with self.assertRaises(SchemaError):
            SchemaValidator(bad_schema)

    def test_unknown_x_platform_property_raises_schema_error(self):
        with open(SCHEMA_PATH, encoding="utf-8") as file:
            raw = json.load(file)
        raw["x-platform"]["model"]["несуществующееСвойство"] = "описание"
        with self.assertRaises(SchemaError):
            SchemaValidator(raw)

    def test_invalid_object_fqn_key_rejected(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Doc.Заказ"] = {"status": "new"}
        findings = self.validator.validate(block)
        paths = [format_path(f.path) for f in findings]
        self.assertIn("objects.Doc.Заказ", paths)

    def test_foreign_property_reported_with_owners(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПоступлениеТоваров"]["registerType"] = "Balance"
        findings = self.validator.validate(block)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "foreign-property")
        self.assertIn("AccumulationRegister", findings[0].message)

    def test_empty_objects_violates_min_properties(self):
        block = {"version": 1, "block": "Пустой", "objects": {}}
        findings = self.validator.validate(block)
        self.assertTrue(any(format_path(f.path) == "objects" for f in findings))

    def test_boolean_rejected_for_integer_field(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПоступлениеТоваров"]["numberLength"] = True
        findings = self.validator.validate(block)
        self.assertTrue(any(format_path(f.path).endswith("numberLength") for f in findings))

    def test_boolean_rejected_for_const_version(self):
        block = copy.deepcopy(self.sklad)
        block["version"] = True
        findings = self.validator.validate(block)
        self.assertTrue(any(format_path(f.path) == "version" for f in findings))

    def test_maximum_digits_checked(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["DefinedType.КоличествоТовара"]["digits"] = 45
        findings = self.validator.validate(block)
        self.assertTrue(any("больше 38" in f.message for f in findings))

    def test_one_of_value_type_array_and_invalid(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.Склады"]["attributes"][0]["type"] = ["CatalogRef.Склады", "CatalogRef.Номенклатура"]
        self.assertEqual(self.validator.validate(block), [])

        block["objects"]["Catalog.Склады"]["attributes"][0]["type"] = []
        findings = self.validator.validate(block)
        self.assertTrue(any("элементов меньше 1" in f.message for f in findings))


if __name__ == "__main__":
    unittest.main()
