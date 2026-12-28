"""Тесты минимума решений, механических правил ОБЩ/ДОК/РН и целостности графа (`mblib/rules.py`)."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mblib import SCHEMA_PATH, load_block  # noqa: E402
from mblib.rules import check  # noqa: E402
from mblib.schema import SchemaValidator  # noqa: E402

SKLAD_PATH = ROOT / "examples" / "sklad.json"


class RulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)
        cls.sklad = load_block(SKLAD_PATH)

    def _check(self, block: dict):
        return check(block, self.validator)

    def _has(self, findings, severity: str, rule: str, substr: str = "") -> bool:
        return any(
            f.severity == severity and f.rule == rule and (not substr or substr in f.message)
            for f in findings
        )

    def test_sklad_example_clean(self):
        findings = self._check(self.sklad)
        self.assertEqual(findings, [])

    # --- ОБЩ-* ---

    def test_common_05_yo_and_name_length_and_synonym(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.УчётСкладов"] = {
            "status": "new",
            "synonym": "Учёт складов",
            "purpose": "Тест буквы ё",
        }
        long_name = "А" * 81
        block["objects"][f"Catalog.{long_name}"] = {
            "status": "new",
            "purpose": "Слишком длинное имя без синонима",
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ОБЩ-05", "ё"))
        self.assertTrue(self._has(findings, "warning", "ОБЩ-05", "синоним"))
        self.assertTrue(self._has(findings, "error", "ОБЩ-05", "превышает 80"))
        self.assertTrue(self._has(findings, "error", "ОБЩ-05", "обязателен синоним"))

    def test_common_06_string_rules(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.Склады"]["attributes"].extend([
            {"name": "КодВнешний", "type": "String", "allowedLength": "Fixed"},
            {"name": "ОписаниеПолное", "type": "String", "length": 0},
            {"name": "ТехДанные", "type": "String", "length": 0, "note": "JSON payload"},
        ])
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "ОБЩ-06", "фиксированная"))
        self.assertTrue(self._has(findings, "warning", "ОБЩ-06", "явно указать length"))
        # ОписаниеПолное даёт предупреждение, а ТехДанные с note - нет
        unlimited = [f for f in findings if f.rule == "ОБЩ-06" and "length: 0" in f.message]
        self.assertEqual(len(unlimited), 1)
        self.assertIn(3, unlimited[0].path)

    def test_common_07_unbounded_ref_with_and_without_note(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.Склады"]["attributes"].append(
            {"name": "ВладелецОбъект", "type": "AnyRef"}
        )
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ОБЩ-07", "AnyRef"))

        # С обоснованием в note - предупреждение вместо жёсткой ошибки (std 728 п. 2.1-2.2)
        block["objects"]["Catalog.Склады"]["attributes"][-1]["note"] = "Универсальный библиотечный механизм"
        findings = self._check(block)
        self.assertFalse(self._has(findings, "error", "ОБЩ-07"))
        self.assertTrue(self._has(findings, "warning", "ОБЩ-07", "AnyRef"))

    def test_common_07_mixed_composite_type(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.Склады"]["attributes"].append(
            {"name": "Значение", "type": ["CatalogRef.Склады", "String"], "length": 50}
        )
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["dimensions"][0]["type"] = [
            "CatalogRef.Склады", "String"
        ]
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "ОБЩ-07", "смешивает"))
        self.assertTrue(self._has(findings, "error", "РН-04", "примитивные типы"))

    def test_common_10_indexing_hint(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.Склады"]["attributes"][0]["indexing"] = "Index"
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "ОБЩ-10", "IndexWithAdditionalOrder"))

        block["objects"]["Catalog.Склады"]["attributes"][0]["note"] = "Сортировка не нужна"
        findings = self._check(block)
        self.assertFalse(self._has(findings, "warning", "ОБЩ-10"))

    def test_common_11_deprecated_and_removed(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.СтарыеСклады"] = {
            "status": "deprecated",
            "synonym": "Старые склады",
        }
        block["objects"]["Catalog.Номенклатура"]["attributes"].append(
            {"name": "СтарыйКод", "status": "removed"}
        )
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "ОБЩ-11", "Удалить"))
        self.assertTrue(self._has(findings, "warning", "ОБЩ-11", "не используется"))
        self.assertTrue(self._has(findings, "warning", "ОБЩ-11", "СтарыйКод"))

    # --- ДОК-* и МИН-ДОК ---

    def test_document_minimum_and_posting_rules(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПустойДокумент"] = {
            "status": "new",
            "synonym": "Пустой документ",
            "posting": "Allow",
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "МИН-ДОК", "purpose"))
        self.assertTrue(self._has(findings, "error", "МИН-ДОК", "numberType"))
        self.assertTrue(self._has(findings, "error", "МИН-ДОК", "realTimePosting"))
        self.assertTrue(self._has(findings, "warning", "ДОК-04", "без движений"))
        self.assertTrue(self._has(findings, "warning", "ДОК-10", "Комментарий"))

    def test_document_privileged_mode_exception_in_note(self):
        block = copy.deepcopy(self.sklad)
        doc = block["objects"]["Document.КорректировкаОстатковТоваров"]
        doc["postInPrivilegedMode"] = False
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ДОК-06", "postInPrivilegedMode"))

        doc["note"] = "Ручная корректировка регистров с ролью ИзменениеОстатков (std 689 п. 1.7)"
        findings = self._check(block)
        self.assertFalse(self._has(findings, "error", "ДОК-06"))
        self.assertTrue(self._has(findings, "warning", "ДОК-06", "postInPrivilegedMode"))

    def test_document_comment_wrong_length_is_error(self):
        block = copy.deepcopy(self.sklad)
        attrs = block["objects"]["Document.ПоступлениеТоваров"]["attributes"]
        comment = next(a for a in attrs if a["name"] == "Комментарий")
        comment["length"] = 200
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ДОК-10", "length: 0"))

    def test_document_record_type_and_control_and_missing_dimension(self):
        block = copy.deepcopy(self.sklad)
        # 1. Расход без control -> error ДОК-14
        del block["objects"]["Document.СписаниеТоваров"]["registerRecords"][0]["control"]
        # 2. Незаполненное измерение Склад -> error ДОК-12
        del block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][0]["fields"]["Склад"]
        # 3. recordType на регистре сведений -> error ДОК-12
        block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][1]["recordType"] = "Receipt"
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ДОК-14", "control"))
        self.assertTrue(self._has(findings, "error", "ДОК-12", "Склад"))
        self.assertTrue(self._has(findings, "error", "ДОК-12", "регистра сведений"))

    def test_document_deny_posting_with_records_without_and_with_note(self):
        block = copy.deepcopy(self.sklad)
        doc = block["objects"]["Document.ПоступлениеТоваров"]
        doc["posting"] = "Deny"
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ДОК-04", "непроводимый"))

        # Ручная операция с обоснованием в note (std 603 п. 2.3) - предупреждение для ревьюера, не ошибка
        doc["note"] = "Ручная операция со своей механикой записи движений (std 603 п. 2.3)"
        findings = self._check(block)
        self.assertFalse(self._has(findings, "error", "ДОК-04"))
        self.assertTrue(self._has(findings, "warning", "ДОК-04", "ручную операцию"))

    # --- РН-* и МИН-РН ---

    def test_rn_02_use_in_totals_balance_and_turnovers(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["dimensions"][0]["useInTotals"] = False
        block["objects"]["AccumulationRegister.Продажи"] = {
            "status": "new",
            "synonym": "Продажи",
            "purpose": "Обороты продаж",
            "registerType": "Turnovers",
            "enableTotalsSplitting": True,
            "dimensions": [
                {"name": "Номенклатура", "type": "CatalogRef.Номенклатура", "purpose": "Товар"}
            ],
            "resources": [
                {"name": "Количество", "type": "Number", "digits": 15, "fractionDigits": 3, "unit": "шт.", "purpose": "Кол-во"}
            ],
            "note": "Читается обработкой",
        }
        block["objects"]["Document.СписаниеТоваров"]["registerRecords"].append({
            "register": "AccumulationRegister.Продажи",
            "recordType": "Expense",
            "rows": "Товары",
            "fields": {"Номенклатура": "Товары.Номенклатура", "Количество": "Товары.Количество"},
        })
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "РН-02", "Balance"))
        self.assertTrue(self._has(findings, "error", "РН-02", "Turnovers"))
        self.assertTrue(self._has(findings, "error", "ДОК-12", "Turnovers"))

    def test_rn_04_and_rn_05_dimensions(self):
        block = copy.deepcopy(self.sklad)
        reg = block["objects"]["AccumulationRegister.ТоварыНаСкладах"]
        reg["dimensions"].append({
            "name": "ТекстовыйПризнак",
            "type": "String",
            "length": 50,
            "useInTotals": True,
            "purpose": "Подозрительное строковое измерение",
        })
        for idx in range(6):
            reg["dimensions"].append({
                "name": f"Аналитика{idx}",
                "type": "CatalogRef.Склады",
                "useInTotals": True,
                "purpose": "Доп. аналитика",
            })
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "РН-04", "String"))
        self.assertTrue(self._has(findings, "warning", "РН-05", "превышает 7"))

    def test_rn_06_non_numeric_resource(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["DefinedType.ТекстовыйТип"] = {
            "status": "new",
            "synonym": "Текстовый тип",
            "purpose": "Строка",
            "type": "String",
            "length": 100,
        }
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["resources"][0]["type"] = "DefinedType.ТекстовыйТип"
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "РН-06", "только числовой"))

    def test_rn_11_balance_without_expense_and_note_downgrade(self):
        block = copy.deepcopy(self.sklad)
        del block["objects"]["Document.СписаниеТоваров"]
        del block["objects"]["Document.КорректировкаОстатковТоваров"]
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "РН-11", "расходного"))

        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["note"] = "Расход реализуется в этапе 2"
        findings = self._check(block)
        self.assertFalse(self._has(findings, "error", "РН-11"))
        self.assertTrue(self._has(findings, "warning", "РН-11", "расходного"))

    def test_rn_12_register_without_readers(self):
        block = copy.deepcopy(self.sklad)
        del block["objects"]["Report.ОстаткиТоваров"]
        findings = self._check(block)
        self.assertTrue(self._has(findings, "warning", "РН-12", "читателей"))

    def test_rn_13_analytics_key_duplicate_dimension(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Catalog.КлючиАналитикиЗапасов"] = {
            "status": "new",
            "synonym": "Ключи аналитики запасов",
            "purpose": "Свёртка аналитик",
            "analyticsKey": True,
            "keyFields": ["Номенклатура", "Склад"],
            "codeLength": 0,
        }
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["dimensions"].append({
            "name": "АналитикаЗапасов",
            "type": "CatalogRef.КлючиАналитикиЗапасов",
            "useInTotals": True,
            "purpose": "Ключ аналитики",
        })
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "РН-13", "дублирует поле ключа аналитики"))

    def test_changed_register_tolerates_incomplete_graph(self):
        block = {
            "version": 1,
            "block": "Доработка регистра",
            "objects": {
                "AccumulationRegister.ТоварыНаСкладах": {
                    "status": "changed",
                    "registerType": "Balance",
                    "purpose": "Добавляем ресурс резерва",
                    "resources": [
                        {"name": "ВРезерве", "status": "added", "type": "Number", "digits": 15, "fractionDigits": 3, "unit": "шт.", "purpose": "Резерв"}
                    ],
                }
            },
        }
        findings = self._check(block)
        # Для changed не требуем полноты регистраторов, читателей и измерений в одном блоке
        self.assertEqual(findings, [])

    def test_information_register_recorder_position_with_independent_is_error(self):
        block = {
            "version": 1,
            "block": "Тест РС",
            "objects": {
                "InformationRegister.Цены": {
                    "status": "new",
                    "synonym": "Цены",
                    "purpose": "Цены товаров",
                    "informationRegisterPeriodicity": "RecorderPosition",
                    "writeMode": "Independent",
                    "note": "Читается обработкой",
                }
            },
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ГРАФ", "RecorderSubordinate"))

    def test_document_writing_to_independent_info_register_is_error(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["InformationRegister.ДатыПоследнихПоступлений"]["writeMode"] = "Independent"
        block["objects"]["InformationRegister.ДатыПоследнихПоступлений"]["informationRegisterPeriodicity"] = "Day"
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ГРАФ", "независимому регистру сведений"))

    def test_malformed_collections_do_not_crash_validator(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"] = 42
        block["objects"]["Document.СписаниеТоваров"]["attributes"] = "broken"
        block["objects"]["Document.СписаниеТоваров"]["tabularSections"] = 7
        block["objects"]["Document.КорректировкаОстатковТоваров"]["registerRecords"][0]["rows"] = [{}]
        block["objects"]["Document.КорректировкаОстатковТоваров"]["registerRecords"][0]["recordType"] = []
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["dimensions"] = 123
        block["objects"]["Report.ОстаткиТоваров"]["sources"] = {}
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "schema"))

    def test_minimum_for_new_catalog_info_register_and_tabular_section(self):
        block = copy.deepcopy(self.sklad)
        del block["objects"]["Catalog.Склады"]["hierarchical"]
        del block["objects"]["Catalog.Склады"]["codeLength"]
        del block["objects"]["InformationRegister.ДатыПоследнихПоступлений"]["informationRegisterPeriodicity"]
        del block["objects"]["InformationRegister.ДатыПоследнихПоступлений"]["writeMode"]
        del block["objects"]["Document.ПоступлениеТоваров"]["tabularSections"][0]["fillChecking"]
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "МИН", "hierarchical"))
        self.assertTrue(self._has(findings, "error", "МИН", "codeLength"))
        self.assertTrue(self._has(findings, "error", "МИН", "informationRegisterPeriodicity"))
        self.assertTrue(self._has(findings, "error", "МИН", "writeMode"))
        self.assertTrue(self._has(findings, "error", "МИН-ДОК", "табличной части"))

    def test_empty_field_mappings_in_register_records_rejected(self):
        for bad_expr in ("", "   ", "=", "=   "):
            with self.subTest(expr=bad_expr):
                block = copy.deepcopy(self.sklad)
                block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][0]["fields"]["Склад"] = bad_expr
                findings = self._check(block)
                self.assertTrue(self._has(findings, "error", "ДОК-12", "пустой источник"))
                self.assertTrue(self._has(findings, "error", "ДОК-12", "не заполнено измерение 'Склад'"))

    def test_rn_04_composite_primitives_and_rn_06_fraction_digits(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["dimensions"][0]["type"] = ["Number", "Boolean"]
        del block["objects"]["DefinedType.КоличествоТовара"]["fractionDigits"]
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["resources"].append({
            "name": "Сумма",
            "type": "Number",
            "digits": 15,
            "unit": "руб.",
            "purpose": "Сумма без точности",
        })
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "РН-04", "примитивные типы"))
        frac_warnings = [f for f in findings if f.severity == "warning" and f.rule == "РН-06" and "fractionDigits" in f.message]
        self.assertEqual(len(frac_warnings), 2)

    def test_changed_document_member_statuses(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ЗаказКлиента"] = {
            "status": "changed",
            "attributes": [
                {"name": "Комментарий", "status": "changed", "synonym": "Служебный комментарий"},
            ],
            "registerRecords": [
                # Контекстная существующая запись - не должна требовать recordType/rows/fields
                {"register": "AccumulationRegister.ТоварыНаСкладах", "status": "existing"},
                # Новая добавляемая запись - должна проверяться по минимуму нового движения
                {"register": "AccumulationRegister.ТоварыНаСкладах", "status": "added"},
            ],
        }
        findings = self._check(block)
        self.assertFalse(self._has(findings, "error", "ДОК-10"))
        added_errors = [f for f in findings if "registerRecords[1]" in ".".join(map(str, f.path)) or f.path[:4] == ("objects", "Document.ЗаказКлиента", "registerRecords", 1)]
        existing_errors = [f for f in findings if f.path[:4] == ("objects", "Document.ЗаказКлиента", "registerRecords", 0)]
        self.assertEqual(existing_errors, [])
        self.assertTrue(any(f.rule == "МИН-ДОК" and "rows" in f.message for f in added_errors))
        self.assertTrue(any(f.rule == "МИН-ДОК" and "recordType" in f.message for f in added_errors))
        self.assertTrue(any(f.rule == "МИН-ДОК" and "fields" in f.message for f in added_errors))

    def test_changed_register_record_with_explicit_empty_fields_fails(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ЗаказКлиента"] = {
            "status": "changed",
            "registerRecords": [
                {"register": "AccumulationRegister.ТоварыНаСкладах", "status": "changed", "fields": {}},
            ],
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ДОК-12", "пустое fields"))
        self.assertTrue(self._has(findings, "error", "ДОК-12", "не заполнено измерение 'Склад'"))

    def test_new_object_rejects_non_new_member_status_and_keeps_minimum(self):
        block = copy.deepcopy(self.sklad)
        block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][0]["status"] = "existing"
        del block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][0]["recordType"]
        block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["resources"][0]["status"] = "changed"
        del block["objects"]["AccumulationRegister.ТоварыНаСкладах"]["resources"][0]["unit"]
        block["objects"]["BusinessProcess.Согласование"] = {
            "status": "new",
            "synonym": "Согласование",
            "purpose": "Маршрут",
            "routePoints": [{"name": "Старт", "status": "removed"}],
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ГРАФ", "недопустим статус члена 'existing'"))
        self.assertTrue(self._has(findings, "error", "ГРАФ", "недопустим статус члена 'changed'"))
        self.assertTrue(self._has(findings, "error", "ГРАФ", "недопустим статус члена 'removed'"))
        self.assertTrue(self._has(findings, "error", "МИН-ДОК", "recordType"))
        self.assertTrue(self._has(findings, "error", "РН-06", "unit"))

    def test_information_register_graph_and_slice_totals(self):
        block = copy.deepcopy(self.sklad)
        # Удаляем единственное движение по подчинённому РС и убираем note про итоги среза
        block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"] = [
            block["objects"]["Document.ПоступлениеТоваров"]["registerRecords"][0]
        ]
        del block["objects"]["InformationRegister.ДатыПоследнихПоступлений"]["note"]
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ГРАФ", "нет ни одного регистратора"))
        self.assertTrue(self._has(findings, "warning", "ГРАФ", "std 708"))

        # Итоги среза на непериодическом РС -> error
        block["objects"]["InformationRegister.СправочныйРС"] = {
            "status": "new",
            "synonym": "Справочный РС",
            "purpose": "Связь",
            "informationRegisterPeriodicity": "Nonperiodical",
            "writeMode": "Independent",
            "enableTotalsSliceLast": True,
            "note": "Читается обработкой",
        }
        findings = self._check(block)
        self.assertTrue(self._has(findings, "error", "ГРАФ", "Nonperiodical"))


if __name__ == "__main__":
    unittest.main()
