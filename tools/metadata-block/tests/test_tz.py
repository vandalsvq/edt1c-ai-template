"""Тесты генератора раздела ТЗ (`mblib/tz.py`), словаря (`mblib/dictionary.py`) и CLI (`metadatablock.py`)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mblib import DICTIONARY_PATH, SCHEMA_PATH, load_block  # noqa: E402
from mblib.dictionary import format_type, load_dictionary, translate  # noqa: E402
from mblib.schema import SchemaValidator  # noqa: E402
from mblib.tz import build_tz  # noqa: E402

CLI = ROOT / "metadatablock.py"
SKLAD_PATH = ROOT / "examples" / "sklad.json"


class TzAndCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dictionary = load_dictionary(DICTIONARY_PATH)
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)
        cls.sklad = load_block(SKLAD_PATH)

    def test_build_tz_sklad_contents_and_mermaid(self):
        md = build_tz(self.sklad, self.dictionary, source_ref="sklad.json")
        self.assertIn("## Учётный блок «Учёт товаров на складах»", md)
        self.assertIn("### Состав объектов блока", md)
        self.assertIn("### Схема движений и источников данных", md)
        self.assertIn("```mermaid\nflowchart LR", md)
        self.assertIn('-->|"Приход"|', md)
        self.assertIn('-->|"Расход [контроль остатков]"|', md)
        self.assertIn('-.->|"на основании"|', md)
        self.assertIn('-->|"ОстаткиИОбороты"|', md)
        self.assertIn('-->|"СрезПоследних"|', md)
        self.assertIn("### Матрица движений", md)
        self.assertIn("#### Регистр накопления «Товары на складах» (`AccumulationRegister.ТоварыНаСкладах`)", md)
        self.assertIn("ОпределяемыйТип.КоличествоТовара", md)
        self.assertIn("Интерактивное проведение", md)
        # Существующий объект Пользователи есть в сводной таблице, но не засоряет карточки новых/изменённых
        self.assertIn("| Справочник | `Пользователи` |", md)
        self.assertNotIn("#### Справочник «Пользователи»", md)
        # Стандарт тире: никаких длинных тире в выводе
        self.assertNotIn("\u2014", md)
        self.assertNotIn("\u2013", md)

    def test_build_tz_no_mermaid_flag(self):
        md = build_tz(self.sklad, self.dictionary, include_mermaid=False)
        self.assertNotIn("```mermaid", md)

    def test_build_tz_without_edges_skips_mermaid(self):
        block = {
            "version": 1,
            "block": "Справочник",
            "objects": {
                "Catalog.Склады": {
                    "status": "new",
                    "synonym": "Склады",
                    "purpose": "Места хранения",
                }
            },
        }
        md = build_tz(block, self.dictionary)
        self.assertNotIn("```mermaid", md)
        self.assertNotIn("### Матрица движений", md)

    def test_mermaid_escapes_quotes_and_angles(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПоступлениеТоваров"]["synonym"] = 'Поступление "Главное" <1>'
        md = build_tz(block, self.dictionary)
        mermaid_block = md.split("```mermaid", 1)[1].split("```", 1)[0]
        self.assertIn("Поступление 'Главное' 1", mermaid_block)
        self.assertNotIn('Поступление "Главное"', mermaid_block)
        self.assertNotIn("<1>", mermaid_block)

    def test_format_type_and_translate(self):
        self.assertEqual(format_type(self.dictionary, {"type": "String", "length": 0}), "Строка (неограниченная)")
        self.assertEqual(
            format_type(self.dictionary, {"type": "Number", "digits": 15, "fractionDigits": 2, "nonNegative": True}),
            "Число (15, 2, >= 0)",
        )
        self.assertEqual(format_type(self.dictionary, {"type": "Date", "dateFractions": "Date"}), "Дата")
        matches = translate(self.dictionary, "registerType", self.validator)
        self.assertTrue(any("Вид регистра накопления" in m for m in matches))
        rev = translate(self.dictionary, "ОстаткиИОбороты", self.validator)
        self.assertTrue(any("BalanceAndTurnovers" in m for m in rev))

    def test_cli_check_tz_ru(self):
        res_ok = subprocess.run(
            [sys.executable, str(CLI), "check", str(SKLAD_PATH), "--strict", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        payload = json.loads(res_ok.stdout)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["warnings"], 0)

        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "tz.md"
            res_tz = subprocess.run(
                [sys.executable, str(CLI), "tz", str(SKLAD_PATH), "-o", str(out_md)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_tz.returncode, 0, res_tz.stderr)
            self.assertTrue(out_md.is_file())
            self.assertIn("ТоварыНаСкладах", out_md.read_text(encoding="utf-8"))

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not-json", encoding="utf-8")
            res_bad = subprocess.run(
                [sys.executable, str(CLI), "check", str(bad_json)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_bad.returncode, 2)

        res_ru = subprocess.run(
            [sys.executable, str(CLI), "ru", "control=balance"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(res_ru.returncode, 0)
        self.assertIn("Контроль остатков", res_ru.stdout)

        # CLI check --json на структурно битой коллекции возвращает валидный JSON и код 1, без падения
        with tempfile.TemporaryDirectory() as tmp:
            broken = copy.deepcopy(self.sklad)
            broken["objects"]["Document.ПоступлениеТоваров"]["registerRecords"] = 42
            broken_path = Path(tmp) / "broken.json"
            broken_path.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
            res_broken = subprocess.run(
                [sys.executable, str(CLI), "check", str(broken_path), "--strict", "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(res_broken.returncode, 1)
            payload = json.loads(res_broken.stdout)
            self.assertGreater(payload["errors"], 0)

    def test_tz_renders_removed_status_for_variants_forms_params_and_predefined(self):
        block = {
            "version": 1,
            "block": "Доработка отчёта и справочника",
            "objects": {
                "Catalog.Склады": {
                    "status": "changed",
                    "predefined": [
                        {"name": "СтарыйСклад", "description": "Старый склад", "status": "removed", "note": "Переименован в Удалить*"}
                    ],
                },
                "Report.Итоги": {
                    "status": "changed",
                    "variants": [
                        {"name": "СтарыйВариант", "presentation": "Старый вариант", "status": "removed", "note": "Заменён новым"}
                    ],
                    "parameters": [
                        {"name": "СтарыйПараметр", "type": "Date", "status": "removed"}
                    ],
                    "forms": [
                        {"name": "ФормаОтчета", "formKind": "ReportForm", "default": True, "status": "removed"}
                    ],
                },
                "DocumentJournal.ЖурналСклада": {
                    "status": "changed",
                    "columns": [
                        {
                            "name": "СтараяГрафа",
                            "synonym": "Старая графа",
                            "status": "removed",
                            "indexing": "Index",
                            "references": ["Document.ПоступлениеТоваров.Attribute.Склад"],
                        }
                    ],
                },
            },
        }
        md = build_tz(block, self.dictionary)
        self.assertIn("| `СтарыйСклад` | Старый склад | Удалён |", md)
        self.assertIn("**Старый вариант** (`СтарыйВариант`) [Удалён]", md)
        self.assertIn("`СтарыйПараметр` [Удалён]", md)
        self.assertIn("`ФормаОтчета` [Удалён] - Форма отчёта (была основной)", md)
        self.assertIn("**Графы журнала:**", md)
        self.assertIn("| `СтараяГрафа` | Старая графа | Удалён |", md)


if __name__ == "__main__":
    unittest.main()
