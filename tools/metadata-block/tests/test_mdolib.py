"""Тесты общей читалки `.mdo` (`tools/mdolib`), извлечения черновика и сверки `--src`."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT.parent
FORM_MOCKUP_DIR = TOOLS_DIR / "form-mockup"
for entry in (str(ROOT), str(TOOLS_DIR), str(FORM_MOCKUP_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from fmlib import metadata as fm_metadata  # noqa: E402
from mblib import SCHEMA_PATH  # noqa: E402
from mblib.extract import extract_subsystem  # noqa: E402
from mblib.rules import check  # noqa: E402
from mblib.schema import SchemaValidator  # noqa: E402
from mdolib import Metadata, read_subsystem, subsystem_objects  # noqa: E402


MDO_DEFINED_TYPE = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:DefinedType xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Количество</name>
  <synonym><key>ru</key><value>Количество</value></synonym>
  <type>
    <types>Number</types>
    <numberQualifiers><precision>15</precision><scale>3</scale></numberQualifiers>
  </type>
</mdclass:DefinedType>
"""

MDO_REGISTER = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:AccumulationRegister xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Остатки</name>
  <synonym><key>ru</key><value>Остатки</value></synonym>
  <enableTotalsSplitting>true</enableTotalsSplitting>
  <dimensions>
    <name>Товар</name>
    <synonym><key>ru</key><value>Товар</value></synonym>
    <type><types>CatalogRef.Товары</types></type>
    <denyIncompleteValues>true</denyIncompleteValues>
    <useInTotals>true</useInTotals>
  </dimensions>
  <resources>
    <name>Количество</name>
    <synonym><key>ru</key><value>Количество</value></synonym>
    <type><types>DefinedType.Количество</types></type>
  </resources>
</mdclass:AccumulationRegister>
"""

MDO_DOCUMENT = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:Document xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Приход</name>
  <synonym><key>ru</key><value>Приход</value></synonym>
  <numberType>String</numberType>
  <numberLength>11</numberLength>
  <numberAllowedLength>Variable</numberAllowedLength>
  <numberPeriodicity>Year</numberPeriodicity>
  <checkUnique>true</checkUnique>
  <autonumbering>true</autonumbering>
  <realTimePosting>Deny</realTimePosting>
  <registerRecordsDeletion>AutoDeleteOnUnpost</registerRecordsDeletion>
  <postInPrivilegedMode>true</postInPrivilegedMode>
  <unpostInPrivilegedMode>true</unpostInPrivilegedMode>
  <registerRecords>AccumulationRegister.Остатки</registerRecords>
  <attributes>
    <name>Комментарий</name>
    <synonym><key>ru</key><value>Комментарий</value></synonym>
    <type><types>String</types><stringQualifiers/></type>
  </attributes>
</mdclass:Document>
"""

MDO_SUBSYSTEM_ROOT = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:Subsystem xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Учет</name>
  <synonym><key>ru</key><value>Учёт</value></synonym>
  <content>DefinedType.Количество</content>
  <content>Document.Приход</content>
  <subsystems>Регистры</subsystems>
</mdclass:Subsystem>
"""

MDO_SUBSYSTEM_CHILD = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:Subsystem xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Регистры</name>
  <synonym><key>ru</key><value>Регистры</value></synonym>
  <content>AccumulationRegister.Остатки</content>
</mdclass:Subsystem>
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class MdolibAndExtractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = SchemaValidator.from_file(SCHEMA_PATH)

    def _make_sample_edt(self, root: Path) -> Path:
        _write(root / "DefinedTypes" / "Количество" / "Количество.mdo", MDO_DEFINED_TYPE)
        _write(root / "AccumulationRegisters" / "Остатки" / "Остатки.mdo", MDO_REGISTER)
        _write(root / "Documents" / "Приход" / "Приход.mdo", MDO_DOCUMENT)
        _write(root / "Subsystems" / "Учет" / "Учет.mdo", MDO_SUBSYSTEM_ROOT)
        _write(root / "Subsystems" / "Учет" / "Subsystems" / "Регистры" / "Регистры.mdo", MDO_SUBSYSTEM_CHILD)
        return root

    def test_form_mockup_reexports_shared_mdolib(self):
        self.assertIs(fm_metadata.Metadata, Metadata)

    def test_read_mdo_and_subsystem_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_sample_edt(Path(tmp))
            md = Metadata(src, edt=True)

            reg = md.by_full_name("AccumulationRegister.Остатки")
            self.assertIsNotNone(reg)
            self.assertEqual(reg.properties["registerType"], "Balance")
            self.assertTrue(reg.properties["enableTotalsSplitting"])
            self.assertIn("Товар", reg.dimensions)
            self.assertTrue(reg.dimensions["Товар"].use_in_totals)
            self.assertIn("Количество", reg.resources)

            doc = md.by_full_name("Document.Приход")
            self.assertEqual(doc.properties["numberLength"], 11)
            self.assertEqual(doc.properties["realTimePosting"], "Deny")
            self.assertTrue(doc.properties["postInPrivilegedMode"])
            self.assertEqual(doc.register_records, ["AccumulationRegister.Остатки"])

            sub_info = read_subsystem(src / "Subsystems" / "Учет" / "Учет.mdo")
            self.assertEqual(sub_info["subsystems"], ["Регистры"])
            fqns = subsystem_objects(src, "Учет", recursive=True)
            self.assertEqual(fqns, ["DefinedType.Количество", "Document.Приход", "AccumulationRegister.Остатки"])

            draft = extract_subsystem(src, "Учет", status="new")
            self.assertEqual(self.validator.validate(draft), [])
            self.assertEqual(set(draft["objects"]), set(fqns))

    def test_check_with_src_resolves_existing_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_sample_edt(Path(tmp))
            md = Metadata(src, edt=True)
            block = {
                "version": 1,
                "block": "Расход по существующему регистру",
                "objects": {
                    "AccumulationRegister.Остатки": {"status": "existing"},
                    "Document.Расход": {
                        "status": "new",
                        "synonym": "Расход",
                        "purpose": "Списание остатков",
                        "numberType": "String",
                        "numberLength": 11,
                        "numberAllowedLength": "Variable",
                        "numberPeriodicity": "Year",
                        "checkUnique": True,
                        "autonumbering": True,
                        "posting": "Allow",
                        "realTimePosting": "Deny",
                        "registerRecordsDeletion": "AutoDeleteOnUnpost",
                        "postInPrivilegedMode": True,
                        "unpostInPrivilegedMode": True,
                        "attributes": [
                            {"name": "Комментарий", "type": "String", "length": 0, "fillChecking": "DontCheck"},
                        ],
                        "registerRecords": [
                            {
                                "register": "AccumulationRegister.Остатки",
                                # Пропущены recordType и измерение Товар - должны пойматься через .mdo!
                                "rows": "header",
                                "fields": {"Количество": "= 1"},
                            }
                        ],
                    },
                    # И тест конфликта new с существующим объектом в исходниках
                    "Document.Приход": {
                        "status": "new",
                        "synonym": "Приход",
                        "purpose": "Дубль",
                        "numberType": "String",
                        "numberLength": 11,
                        "numberAllowedLength": "Variable",
                        "numberPeriodicity": "Year",
                        "checkUnique": True,
                        "autonumbering": True,
                        "posting": "Deny",
                        "note": "Тест конфликта имени",
                        "attributes": [
                            {"name": "Комментарий", "type": "String", "length": 0, "fillChecking": "DontCheck"},
                        ],
                    },
                },
            }
            findings = check(block, self.validator, metadata=md)
            self.assertTrue(any(f.rule == "МИН-ДОК" and "recordType" in f.message for f in findings))
            self.assertTrue(any(f.rule == "ДОК-12" and "Товар" in f.message for f in findings))
            self.assertTrue(any(f.rule == "ГРАФ" and "уже существует" in f.message for f in findings))

    def test_nested_subsystem_fqn_validates_against_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_sample_edt(Path(tmp))
            draft = extract_subsystem(src, "Учет.Регистры", status="new")
            self.assertEqual(draft["subsystems"], ["Subsystem.Учет.Subsystem.Регистры"])
            self.assertEqual(self.validator.validate(draft), [])

    def test_designer_numeric_defined_type_normalized_for_rn_06(self):
        designer_dt = """<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:v8="http://v8.1c.ru/8.1/data/core">
  <DefinedType>
    <Properties>
      <Name>Количество</Name>
      <Type>
        <v8:Type>xs:decimal</v8:Type>
        <v8:NumberQualifiers>
          <v8:Digits>15</v8:Digits>
          <v8:FractionDigits>3</v8:FractionDigits>
          <v8:AllowedSign>Any</v8:AllowedSign>
        </v8:NumberQualifiers>
      </Type>
    </Properties>
  </DefinedType>
</MetaDataObject>
"""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            _write(src / "DefinedTypes" / "Количество.xml", designer_dt)
            md = Metadata(src, edt=False)
            block = {
                "version": 1,
                "block": "Выгрузка",
                "objects": {
                    "AccumulationRegister.Остатки": {
                        "status": "changed",
                        "registerType": "Balance",
                        "resources": [
                            {"name": "Количество", "status": "added", "type": "DefinedType.Количество", "unit": "шт.", "purpose": "Кол-во"}
                        ],
                    }
                },
            }
            findings = check(block, self.validator, metadata=md)
            self.assertFalse(any(f.rule == "РН-06" for f in findings), findings)

    def test_renamed_dimension_not_required_under_old_name_with_src(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_sample_edt(Path(tmp))
            md = Metadata(src, edt=True)
            block = {
                "version": 1,
                "block": "Переименование измерения",
                "objects": {
                    "AccumulationRegister.Остатки": {
                        "status": "changed",
                        "registerType": "Balance",
                        "dimensions": [
                            {"name": "Номенклатура", "renamedFrom": "Товар", "status": "changed", "type": "CatalogRef.Товары"}
                        ],
                    },
                    "Document.Расход": {
                        "status": "new",
                        "synonym": "Расход",
                        "purpose": "Списание",
                        "numberType": "String",
                        "numberLength": 11,
                        "numberAllowedLength": "Variable",
                        "numberPeriodicity": "Year",
                        "checkUnique": True,
                        "autonumbering": True,
                        "posting": "Allow",
                        "realTimePosting": "Deny",
                        "registerRecordsDeletion": "AutoDeleteOnUnpost",
                        "postInPrivilegedMode": True,
                        "unpostInPrivilegedMode": True,
                        "attributes": [
                            {"name": "Номенклатура", "type": "CatalogRef.Товары", "fillChecking": "ShowError"},
                            {"name": "Комментарий", "type": "String", "length": 0, "fillChecking": "DontCheck"},
                        ],
                        "registerRecords": [
                            {
                                "register": "AccumulationRegister.Остатки",
                                "recordType": "Expense",
                                "rows": "header",
                                "control": "balance",
                                "fields": {"Номенклатура": "Номенклатура", "Количество": "= 1"},
                            }
                        ],
                    },
                },
            }
            findings = check(block, self.validator, metadata=md)
            self.assertFalse(any(f.rule == "ДОК-12" and "Товар" in f.message for f in findings), findings)

    def test_changed_info_register_inherits_mdo_props_and_renamed_object(self):
        mdo_ir = """<?xml version="1.0" encoding="UTF-8"?>
<mdclass:InformationRegister xmlns:mdclass="http://g5.1c.ru/v8/dt/metadata/mdclass">
  <name>Связи</name>
  <synonym><key>ru</key><value>Связи</value></synonym>
</mdclass:InformationRegister>
"""
        with tempfile.TemporaryDirectory() as tmp:
            src = self._make_sample_edt(Path(tmp))
            _write(src / "InformationRegisters" / "Связи" / "Связи.mdo", mdo_ir)
            md = Metadata(src, edt=True)
            block = {
                "version": 1,
                "block": "Доработка РС и переименованного РН",
                "objects": {
                    # В .mdo РС непериодический и независимый: включение итогов среза и RecorderPosition -> ошибки
                    "InformationRegister.Связи": {
                        "status": "changed",
                        "enableTotalsSliceFirst": True,
                    },
                    "InformationRegister.СвязиНовые": {
                        "status": "changed",
                        "renamedFrom": "Связи",
                        "informationRegisterPeriodicity": "RecorderPosition",
                    },
                    # Переименованный регистр накопления + удаляемое измерение с renamedFrom
                    "AccumulationRegister.ОстаткиНовые": {
                        "status": "changed",
                        "renamedFrom": "Остатки",
                        "dimensions": [
                            {"name": "УдалитьТовар", "renamedFrom": "Товар", "status": "removed", "note": "Выведено"}
                        ],
                    },
                },
            }
            findings = check(block, self.validator, metadata=md)
            self.assertTrue(any(f.rule == "ГРАФ" and "Nonperiodical" in f.message for f in findings), findings)
            self.assertTrue(any(f.rule == "ГРАФ" and "RecorderSubordinate" in f.message for f in findings), findings)
            self.assertFalse(any(f.rule == "ГРАФ" and "не найден в исходниках" in f.message for f in findings), findings)
            # Проверяем, что для удалённого+переименованного измерения Товар больше не числится активным
            from mblib.rules import _effective_register_info
            info = _effective_register_info("AccumulationRegister.ОстаткиНовые", block["objects"], md)
            self.assertEqual(info["dimensions"], [])


if __name__ == "__main__":
    unittest.main()
