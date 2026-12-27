"""Синтетические проверки контракта индекса BSL на настоящей грамматике."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from indexer import scan


def function(body, args="Знач Код", name="Обработать"):
    return f"Функция {name}({args}) Экспорт\n{body}\nКонецФункции"


def procedure(body=""):
    return f"Процедура Проверить()\n{body}\nКонецПроцедуры"


class IndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.module = self.root / "CommonModules" / "Строки" / "Module.bsl"
        self.module.parent.mkdir(parents=True)
        self.mdo = self.module.with_name("Строки.mdo")
        self.mdo.write_text(
            '<mdclass:CommonModule xmlns:mdclass="urn:demo"><name>Строки</name>'
            '<server>true</server><externalConnection>true</externalConnection>'
            '<serverCall>true</serverCall><clientOrdinaryApplication>false</clientOrdinaryApplication>'
            '</mdclass:CommonModule>', encoding="utf-8"
        )

    def read(self, text):
        self.module.write_bytes(text.encode())
        (result,) = scan(self.root, "project")
        return result

    def one(self, text):
        module, (method,) = self.read(text)
        self.assertEqual(module["status"], "ok", module["issues"])
        self.assertEqual(method["status"], "ok")
        return method

    def test_contract(self):
        text = function("Возврат Код;", 'Знач Код,\n Флаг = Истина, Отбор = Неопределено, СтрокаИмени = "Я, Б"')
        method = self.one("#Область ПрограммныйИнтерфейс\n#Область Коды\n// Обработка кода\n"
                          + text + "\n#КонецОбласти\n#КонецОбласти")
        self.assertEqual(method["id"], "project:CommonModule.Строки.Обработать")
        self.assertEqual(method["parameters"], [
            {"name": "Код", "by_value": True, "default": None},
            {"name": "Флаг", "by_value": False, "default": "Истина"},
            {"name": "Отбор", "by_value": False, "default": "Неопределено"},
            {"name": "СтрокаИмени", "by_value": False, "default": '"Я, Б"'},
        ])
        self.assertEqual(method["regions"], ["ПрограммныйИнтерфейс", "Коды"])
        self.assertEqual(method["doc"], "Обработка кода")
        self.assertTrue(method["export"])
        self.assertEqual(method["line"], 4)
        self.assertEqual(method["end"], 7)
        self.assertEqual(method["context"], ["server", "external_connection", "server_call"])

    def test_mdo(self):
        src = procedure()
        before = self.one(src)
        self.mdo.write_text("<CommonModule><clientManagedApplication>true</clientManagedApplication>"
                            "<global>true</global></CommonModule>", encoding="utf-8")
        after = self.one(src)
        self.assertEqual(after["context"], ["managed_client", "global"])
        self.assertNotEqual(before["hashes"]["context"], after["hashes"]["context"])
        self.mdo.write_text("<!DOCTYPE mdo><CommonModule/>", encoding="utf-8")
        module, (item,) = self.read(src)
        self.assertTrue(module["issues"])
        self.assertFalse(item["context"])

    def test_branches(self):
        text = ("#Если Сервер Тогда\n" + procedure() + "\n#ИначеЕсли Клиент Тогда\n" + procedure()
                + "\n#Иначе\n" + procedure() + "\n#КонецЕсли")
        module, methods = self.read(text)
        self.assertEqual(module["status"], "ok")
        self.assertEqual([len(m["guards"]) for m in methods], [1, 2, 3])
        ids = [m["id"] for m in methods]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(ids, [m["id"] for m in self.read("// сдвиг\n" + text)[1]])

    def test_annotations(self):
        text = ('// Описание\n&НаКлиенте\n&После("Действие")\n' + procedure() +
                "\n&НаСервереБезКонтекста\n" + function("Возврат Код;"))
        _, (client, server) = self.read(text)
        self.assertEqual(client["directives"], ["&НаКлиенте", '&После("Действие")'])
        self.assertEqual(client["doc"], "Описание")
        self.assertEqual(client["context"], ["managed_client"])
        self.assertEqual(server["context"], ["server"])
        self.assertFalse(server["doc"])

    def test_async(self):
        m = self.one("Async Function Work(Val Data, A = '20240101') Export\nReturn Data;\nEndFunction")
        self.assertEqual(m["parameters"][1]["default"], "'20240101'")
        self.assertTrue(m["async"])

    def test_normalization(self):
        body = "Перем Л;\nЛ = СокрЛП(Код);\nВозврат ВРег(Л);"
        a = self.one(function(body))
        b = self.one(function("Перем Т;\nТ = СокрЛП(Данные);\nВозврат ВРег(Т);", "Знач Данные"))
        self.assertNotEqual(a["hashes"]["body"], b["hashes"]["body"])
        self.assertEqual(a["hashes"]["norm"], b["hashes"]["norm"])
        self.assertEqual(a["statements"], b["statements"])
        self.assertEqual(a["body_lines"], 3)
        changed = self.one(function(body.replace("ВРег", "НРег")))
        self.assertNotEqual(a["hashes"]["norm"], changed["hashes"]["norm"])
        self.assertNotEqual(self.one(function("Возврат Код.Код;"))["hashes"]["norm"],
                            self.one(function("Возврат Поле.Поле;", "Знач Поле"))["hashes"]["norm"])

    def test_hash_stability(self):
        body = "Возврат Код;"
        a = self.one(function(body))
        b = self.one("\ufeff\r\n" + function(" // тест\n ВОЗВРАТ  код; // тест").replace("\n", "\r\n"))
        self.assertEqual(a["hashes"], b["hashes"])
        self.assertEqual(a["id"], b["id"])
        c = self.one(function(body, "Знач Код = 10"))
        self.assertEqual(a["hashes"]["body"], c["hashes"]["body"])
        self.assertNotEqual(a["hashes"]["signature"], c["hashes"]["signature"])

    def test_query_and_literal(self):
        text = procedure('Текст = "ВЫБРАТЬ\n| ""// КонецФункции""\n| // Функция Ф()";')
        a = self.one(text)
        self.assertFalse(a["calls"])
        self.assertNotEqual(a["hashes"]["body"], self.one(text.replace("Ф()", "Р()"))["hashes"]["body"])
        self.assertNotEqual(self.one(procedure('А = "1";'))["hashes"]["body"],
                            self.one(procedure("А = 1;"))["hashes"]["body"])

    def test_calls(self):
        body = "Модуль.Обновить(СокрЛП(Код),,,1);"
        self.assertEqual(self.one(procedure(body))["calls"], ["Обновить", "СокрЛП"])
        self.assertEqual(self.one(procedure())["body_lines"], 0)

    def test_fragment_does_not_skip_preprocessor(self):
        body = "Начать();\n#Если Сервер Тогда\nЗаписать();\n#КонецЕсли\nЗавершить();"
        method = self.one(procedure(body))
        self.assertEqual(method["calls"], ["Начать", "Записать", "Завершить"])
        self.assertEqual([s[:2] for s in method["statements"]], [[2, 2], [3, 5], [6, 6]])

    def test_bad_method_does_not_hide_neighbour(self):
        for bad in [procedure("А = ;"), "Процедура Проверить()\nА = 1;",
                    procedure("А = ? (Истина, 1, 2);"),
                    procedure("Попытка\nПуск();\nИсключение\nЕсли Флаг Тогда\n"
                              "ВызватьИсключение;\nКонецЕсли;\nКонецПопытки;"),
                    function("Возврат Код;", "Код = -1", "ЧислоПоУмолчанию")]:
            with self.subTest(bad=bad):
                module, (broken, valid) = self.read(bad + "\n" + function("Возврат Код;"))
                self.assertEqual(module["status"], "partial")
                self.assertTrue(module["issues"])
                self.assertEqual(broken["status"], "unsafe")
                self.assertFalse(broken["hashes"])
                self.assertEqual(valid["status"], "isolated")
                self.assertFalse(valid["context"])
                self.assertEqual(valid["line"], bad.count("\n") + 2)

    def test_bad_preprocessor(self):
        module, (method,) = self.read("# Если Сервер Тогда\n" + procedure() + "\n#КонецЕсли")
        self.assertEqual(module["status"], "partial")
        self.assertEqual(method["status"], "isolated")
        self.assertFalse(method["guards"])

    def test_collision(self):
        module, methods = self.read(procedure() + "\n" + procedure().replace("Проверить", "проверить"))
        self.assertEqual(module["status"], "partial")
        self.assertTrue(all(m["status"] == "unsafe" for m in methods))

    def test_sources(self):
        for path in ["DataProcessors/А/ObjectModule.bsl", "DataProcessors/А/Forms/Б/Module.bsl"]:
            mod = self.root / path
            mod.parent.mkdir(parents=True, exist_ok=True)
            mod.write_text(procedure(), encoding="utf-8")
        self.module.write_bytes(b"\x00")
        (self.root / "Empty.bsl").write_bytes(b"")
        result = list(scan(self.root, "project"))
        self.assertEqual(len(result), 4)
        self.assertEqual(sum(m["status"] == "unreadable" for m, _ in result), 1)
        self.assertEqual(len({m["id"] for _, methods in result for m in methods}), 2)

    def test_common_only(self):
        self.module.write_text(procedure(), encoding="utf-8")
        (self.root / "Other.bsl").write_text(procedure(), encoding="utf-8")
        (module, (method,)), = scan(self.root, "host", common_only=True)
        self.assertEqual(module["path"], "CommonModules/Строки/Module.bsl")
        self.assertEqual(method["id"], "host:CommonModule.Строки.Проверить")
        self.assertEqual(list(scan(self.module.parent, "host", common_only=True)), [])


if __name__ == "__main__":
    unittest.main()
