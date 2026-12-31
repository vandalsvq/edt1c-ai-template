"""Проверка модели `check`: фикстура на правило, примеры чистые."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fmlib import SCHEMA_PATH  # noqa: E402
from fmlib.attributes import Paths, dcs_kind, dcs_title, path_title  # noqa: E402
from fmlib.model import check, load_model  # noqa: E402
from fmlib.schema import SchemaError, SchemaValidator  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "check"
EXAMPLES = ROOT / "examples"
CLI = ROOT / "formmockup.py"

# Фикстура → (правило, число замечаний). Фикстура ловит только своё правило.
EXPECTED = {
    "schema": ("schema", 6),
    "foreign-property": ("foreign-property", 1),
    "duplicate-name": ("duplicate-name", 1),
    "empty-container": ("empty-container", 2),
    "single-page": ("single-page", 1),
    "table-no-columns": ("table-no-columns", 1),
    "current-page": ("current-page", 1),
    "too-many-items": ("too-many-items", 1),
    "group-depth": ("group-depth", 1),
    "data-path": ("data-path", 4),
    "style-color": ("style-color", 3),
}


class CheckRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)

    def issues(self, path: Path):
        return check(load_model(path), self.validator)

    def test_every_rule_has_fixture(self):
        names = {path.stem for path in FIXTURES.glob("*.json")}
        self.assertEqual(names, set(EXPECTED))

    def test_fixture_catches_only_its_rule(self):
        for name, (code, count) in EXPECTED.items():
            with self.subTest(fixture=name):
                issues = self.issues(FIXTURES / f"{name}.json")
                self.assertEqual({issue.code for issue in issues}, {code})
                self.assertEqual(len(issues), count, [issue.message for issue in issues])

    def test_html_sample(self):
        field = {"type": "HTMLDocumentField", "name": "Лента"}
        model = {"version": 1, "form": {"items": [field]}}
        self.assertEqual(check(model, self.validator), [])
        for value in ("", "<p>Пример</p>"):
            field["sample"] = value
            self.assertEqual(check(model, self.validator), [])
        for value in (True, 123, ["HTML"], None):
            field["sample"] = value
            self.assertTrue(check(model, self.validator))
        field.update(type="TextDocumentField", sample="Текст")
        self.assertTrue(check(model, self.validator))

    def test_tree_sample(self):
        table = {"type": "Table", "name": "Узлы", "representation": "Tree",
                 "items": [{"type": "LabelField", "name": "Текст"}]}
        model = {"version": 1, "form": {"items": [table]}}

        def issues(rows):
            table["sample"] = rows
            return check(model, self.validator)

        root = {"level": 0, "values": ["А", False, 1]}
        self.assertEqual(issues([["А"], ["Б"]]), [])
        self.assertEqual(issues([dict(root, picture="StdPicture.Document"), dict(root, picture="CommonPicture.Макет")]), [])
        deep = [dict(root, level=i) for i in range(100)] + [dict(root, level=1), root]
        self.assertEqual(issues(deep), [])
        for bad in ([dict(root, level=1)], [root, dict(root, level=2)], [root, ["Б"]], [["А"], root],
                    [dict(root, collapsed=True)], [dict(root, values=[None])], [dict(root, values="А")],
                    [{"level": 0}], [{"values": []}], [dict(root, wrong=True)],
                    [dict(root, picture=False)], [dict(root, picture=" ")],
                    *([dict(root, level=x)] for x in (-1, 0.5, False, "0"))):
            with self.subTest(rows=bad):
                found = issues(bad)
                self.assertEqual({issue.code for issue in found}, {"schema"})
                self.assertIn("sample", found[0].path)
        table["representation"] = "List"
        self.assertTrue(issues([root]))
        self.assertEqual(issues([["А"], ["Б"]]), [])
        table.update(representation="Tree", dataPath="Компоновщик.Settings.Filter", items=[])
        self.assertTrue(issues([root]))
        self.assertEqual(issues([[True, "  Группа"]]), [])

    def test_examples_are_clean(self):
        examples = sorted(EXAMPLES.glob("*.json"))
        self.assertTrue(examples)
        for path in examples:
            with self.subTest(example=path.name):
                self.assertEqual(self.issues(path), [])

    def test_hidden_items_not_counted(self):
        model = json.loads((FIXTURES / "too-many-items.json").read_text(encoding="utf-8"))
        model["form"]["items"][0]["visible"] = False
        self.assertEqual(check(model, self.validator), [])

    def test_data_path_silent_without_attributes(self):
        """Модель без `attributes` - без замечаний о путях, как в ранних версиях модели."""
        model = json.loads((FIXTURES / "data-path.json").read_text(encoding="utf-8"))
        del model["attributes"]
        self.assertEqual(check(model, self.validator), [])

    def test_type_not_string_does_not_crash(self):
        model = {"version": 1, "form": {"items": [
            {"type": {"a": 1}, "name": "Объект"},
            {"type": ["UsualGroup"], "name": "Массив", "items": []},
        ]}}
        issues = check(model, self.validator)
        self.assertEqual([issue.code for issue in issues], ["schema", "schema"])
        self.assertTrue(all("строка" in issue.message for issue in issues))

    def test_unsupported_schema_keyword_rejected(self):
        with self.assertRaises(SchemaError):
            SchemaValidator({"type": "object", "patternProperties": {}})


class CheckCommandTest(unittest.TestCase):
    def run_check(self, path: Path):
        return subprocess.run([sys.executable, str(CLI), "check", str(path)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_exit_codes(self):
        self.assertEqual(self.run_check(EXAMPLES / "zakaz-pokupatelya.json").returncode, 0)
        result = self.run_check(FIXTURES / "duplicate-name.json")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Группа/Контрагент", result.stdout)

    def test_not_json_is_code_2(self):
        result = self.run_check(Path(__file__))
        self.assertEqual(result.returncode, 2)
        self.assertIn("не JSON", result.stderr)


class DcsCheckTest(unittest.TestCase):
    """Проверка `check` и `Paths.members()` для таблиц СКД (`Filter`, `Order`, `Selection`)."""

    @classmethod
    def setUpClass(cls):
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)

    def composer_model(self, items, attributes=None):
        model = {"version": 1, "form": {"title": "Отчет", "items": items}}
        if attributes is not None:
            model["attributes"] = attributes
        return model

    def test_dcs_tables_without_columns_are_clean(self):
        attrs = [{"name": "КомпоновщикНастроек", "valueType": "DataCompositionSettingsComposer"}]
        items = [
            {"type": "Table", "name": "Отбор", "dataPath": "КомпоновщикНастроек.Settings.Filter", "items": []},
            {"type": "Table", "name": "Порядок", "dataPath": "КомпоновщикНастроек.Settings.Order"},
            {"type": "Table", "name": "Выбор", "dataPath": "КомпоновщикНастроек.Настройки.Выбор", "items": []},
        ]
        self.assertEqual(check(self.composer_model(items, attrs), self.validator), [])
        # Минимальная ручная модель без ключа `attributes`: распознается по 3-сегментному пути
        self.assertEqual(check(self.composer_model(items), self.validator), [])

    def test_dcs_explicit_columns_paths_are_clean(self):
        attrs = [{"name": "Компоновщик", "valueType": "DataCompositionSettingsComposer"}]
        items = [{
            "type": "Table", "name": "Отбор", "dataPath": "Компоновщик.Settings.Filter",
            "items": [
                {"type": "CheckBoxField", "name": "ОтборИспользование", "dataPath": "Компоновщик.Settings.Filter.Use"},
                {"type": "InputField", "name": "ОтборПоле", "dataPath": "Компоновщик.Settings.Filter.LeftValue"},
            ],
        }, {
            "type": "Table", "name": "Порядок", "dataPath": "Компоновщик.Настройки.Порядок",
            "items": [
                {"type": "InputField", "name": "ПорядокПоле", "dataPath": "Компоновщик.Настройки.Порядок.Поле"},
            ],
        }]
        self.assertEqual(check(self.composer_model(items, attrs), self.validator), [])

    def test_negative_and_boundary_cases(self):
        # Неверный тип реквизита
        wrong_type = self.composer_model(
            [{"type": "Table", "name": "Отбор", "dataPath": "Компоновщик.Settings.Filter", "items": []}],
            [{"name": "Компоновщик", "valueType": "ValueTable"}],
        )
        self.assertEqual({issue.code for issue in check(wrong_type, self.validator)}, {"table-no-columns"})

        # Пустой список `attributes: []`
        empty_attrs = self.composer_model(
            [{"type": "Table", "name": "Отбор", "dataPath": "Компоновщик.Settings.Filter", "items": []}],
            [],
        )
        self.assertEqual({issue.code for issue in check(empty_attrs, self.validator)}, {"table-no-columns", "data-path"})

        # Лишний 4-й сегмент пути у таблицы без колонок
        four_segments = self.composer_model(
            [{"type": "Table", "name": "Отбор", "dataPath": "Компоновщик.Settings.Filter.Use", "items": []}],
            [{"name": "Компоновщик", "valueType": "DataCompositionSettingsComposer"}],
        )
        self.assertEqual([issue.code for issue in check(four_segments, self.validator)], ["table-no-columns"])

        # Несуществующая русская колонка у СКД-таблицы
        bad_col = self.composer_model(
            [{"type": "Table", "name": "Отбор", "dataPath": "Компоновщик.Настройки.Отбор",
              "items": [{"type": "InputField", "name": "К", "dataPath": "Компоновщик.Настройки.Отбор.ЧужоеПоле"}]}],
            [{"name": "Компоновщик", "valueType": "DataCompositionSettingsComposer"}],
        )
        self.assertEqual([issue.code for issue in check(bad_col, self.validator)], ["data-path"])

    def test_paths_members_direct_and_path_title_scope(self):
        attrs = [
            {"name": "Компоновщик", "valueType": "DataCompositionSettingsComposer"},
            {"name": "Таблица", "valueType": "ValueTable", "columns": [{"name": "Filter", "valueType": "String"}]},
        ]
        paths = Paths(attrs, {})
        root_members = paths.members(attrs[0])
        self.assertEqual(set(root_members), {"Settings"})
        settings_members = paths.members(root_members["Settings"])
        self.assertEqual(set(settings_members), {"Filter", "Order", "Selection"})

        expected = {
            "Filter": {
                "Use", "LeftValuePicture", "LeftValue", "ComparisonType", "RightValuePicture", "RightValue",
                "Date", "GroupType", "Application", "ViewMode", "Presentation",
                "Использование", "КартинкаЛевогоЗначения", "ЛевоеЗначение", "ВидСравнения", "КартинкаПравогоЗначения",
                "ПравоеЗначение", "Дата", "ТипГруппы", "Применение", "РежимОтображения", "Представление",
            },
            "Order": {"Use", "FieldPicture", "Field", "OrderType", "Использование", "КартинкаПоля", "Поле", "ТипУпорядочивания"},
            "Selection": {
                "Use", "FieldPicture", "Field", "TitlePicture", "Title", "Placement",
                "Использование", "КартинкаПоля", "Поле", "КартинкаЗаголовка", "Заголовок", "Расположение",
            },
        }
        for kind, cols in expected.items():
            with self.subTest(kind=kind):
                self.assertEqual(set(paths.members(settings_members[kind])), cols)

        self.assertEqual(dcs_kind("Компоновщик.Settings.Filter", attrs), "Filter")
        self.assertEqual(dcs_title("Компоновщик.Настройки.Порядок", attrs), "Порядок")
        # Вне СКД слово `Filter` не переводится как «Отбор»
        self.assertEqual(path_title(paths, "Таблица.Filter"), "Filter")
        self.assertEqual(path_title(paths, "Компоновщик.Settings.Selection"), "Выбор")


if __name__ == "__main__":
    unittest.main()
