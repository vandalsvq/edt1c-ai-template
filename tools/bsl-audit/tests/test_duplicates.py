"""Регрессии на искусственных отпечатках и реестрах без БД и EDT."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duplicates import analyze


def метод(имя, тело="образец", норма=None, цепочка="", строк=8, статус="ok", **хеши):
    return {"id": имя, "status": статус, "line": 1, "body_lines": строк,
            "statements": [[i, i, s] for i, s in enumerate(цепочка, 2)],
            "hashes": {} if статус == "unsafe" else
            {"body": тело, "norm": норма or тело, "signature": "с", "context": "к", "doc": "д", **хеши}}


def решение(вид, номер="D-1", **поля):
    return {"kind": вид, "id": номер, "reason": "Автономность", "basis": "Документ", **поля}


def синхронизация(**поля):
    return решение("synchronized", members=["А", "Б"], **поля)


def вывод(методы, *решения, сегодня="2027-01-01", **настройки):
    return analyze(методы, list(решения), сегодня, **настройки)


def основание(методы, **настройки):
    кандидат, = вывод(методы, **настройки)["candidates"]
    return кандидат["evidence"]


class Совпадения(unittest.TestCase):
    def setUp(self):
        self.пара = [метод("А"), метод("Б")]

    def test_приоритет_тела_и_переименования(self):
        м = [метод("А", "а", "н", "1234"), метод("Б", "а", "н", "1234")]
        self.assertEqual(["exact"], [x["kind"] for x in вывод(м)["candidates"]])
        м[1]["hashes"]["body"] = "б"
        self.assertEqual(["normalized"], [x["kind"] for x in вывод(м)["candidates"]])
        м[1]["hashes"]["norm"] = "н2"
        self.assertEqual(["fragment"], [x["kind"] for x in вывод(м)["candidates"]])

    def test_масштаб_одна_группа(self):
        м = [метод(str(i), цепочка="123456") for i in range(1500)]
        кандидат, = вывод(м)["candidates"]
        self.assertEqual(len(кандидат["evidence"]["members"]), 1500)
        принято = решение("independent", **кандидат["evidence"])
        self.assertFalse(вывод(м, принято)["candidates"])

    def test_перенос_строк_и_третья_копия(self):
        принято = решение("independent", **основание(self.пара))
        self.пара[0]["line"] = 412
        self.assertFalse(вывод(self.пара, принято)["candidates"])
        кандидат, = вывод(self.пара + [метод("В")], принято)["candidates"]
        self.assertEqual(["В"], кандидат["new_members"])
        self.assertEqual({"D-1": ["А", "Б"]}, кандидат["covered"])

    def test_решения_не_транзитивны(self):
        вся = self.пара + [метод("В")]
        аб = решение("independent", "Аб", **основание(вся[:2]))
        бв = решение("independent", "Бв", **основание(вся[1:]))
        осталось, = вывод(вся, аб, бв)["candidates"]
        self.assertEqual(["А", "В"], осталось["members"])
        ав = решение("independent", "Ав", **осталось["evidence"])
        self.assertFalse(вывод(вся, аб, ав, бв)["candidates"])

    def test_изменение_контракта_контекста_или_тела(self):
        принято = решение("false-positive", **основание(self.пара))
        for поле in ("context", "signature", "body"):
            with self.subTest(поле=поле):
                результат = вывод([метод(m, **{поле: "новый"}) for m in "АБ"], принято)
                self.assertTrue(результат["alerts"])
                self.assertTrue(результат["candidates"])

    def test_переименование_лишь_подсказка(self):
        принято = решение("independent", **основание(self.пара))
        итог = вывод([метод("А"), метод("В")], принято)
        self.assertEqual({"Б": ["В"]}, итог["alerts"][0]["possible_renames"])
        self.assertTrue(итог["candidates"])
        self.assertFalse(итог["known"])

    def test_синхронизация_ниже_порога(self):
        короткие = [метод(m, строк=2) for m in "АБ"]
        правило = синхронизация()
        self.assertTrue(вывод(короткие, правило)["known"])
        обе = [метод(m, "исправлено", строк=2) for m in "АБ"]
        self.assertTrue(вывод(обе, правило)["known"])
        итог = вывод(обе[:1] + короткие[1:], правило)
        self.assertEqual(["body"], итог["alerts"][0]["differences"])
        кандидат, = вывод(обе + [метод("В", "исправлено", строк=2)], правило)["candidates"]
        self.assertEqual(["В"], кандидат["new_members"])

    def test_третья_короткая_копия_с_переименованием(self):
        методы = [метод(m, "исходное", "общее", строк=2) for m in "АБ"]
        правило = синхронизация()
        self.assertFalse(вывод(методы, правило)["candidates"])
        методы += [метод("В", "переименовано", "общее", строк=2)]
        методы += [метод(m, "другое", строк=2) for m in "ГД"]
        кандидат, = вывод(методы, правило)["candidates"]
        self.assertEqual("normalized", кандидат["kind"])
        self.assertEqual(["А", "Б", "В"], кандидат["members"])
        self.assertEqual(["В"], кандидат["new_members"])
        self.assertEqual({"D-1": ["А", "Б"]}, кандидат["covered"])

    def test_третья_копия_части_согласованного_фрагмента(self):
        методы = [метод(m, m, цепочка=m + "1234567" + m) for m in "АБ"]
        принято = решение("false-positive", **основание(методы))
        методы.append(метод("В", "в", цепочка="В2345В"))
        кандидат, = вывод(методы, принято)["candidates"]
        self.assertEqual("fragment", кандидат["kind"])
        self.assertEqual(list("2345"), кандидат["evidence"]["statements"])
        self.assertEqual({"D-1": ["А", "Б"]}, кандидат["covered"])
        self.assertEqual(["В"], кандидат["new_members"])
        принято2 = решение("independent", "D-2", **кандидат["evidence"])
        self.assertFalse(вывод(методы, принято, принято2)["candidates"])

    def test_синхронизация_неполный_индекс(self):
        for методы in (self.пара[:1], self.пара + [метод("Б")],
                       [метод("А"), метод("Б", статус="unsafe")]):
            итог = вывод(методы, синхронизация())
            self.assertTrue(итог["alerts"])
            self.assertFalse(итог["known"])

    def test_изолированный_разбор_и_контракт(self):
        м = [метод("А", статус="isolated"), метод("Б", signature="другая")]
        self.assertTrue(вывод(м, синхронизация())["alerts"])
        self.assertTrue(вывод(м, синхронизация(compare=["body"]))["known"])
        self.assertTrue(вывод(м, решение("independent", **основание(м)))["alerts"])

    def test_срок_и_задача(self):
        доказательство = основание(self.пара)
        срок = решение("deferred", review_after="2027-04-01", **доказательство)
        self.assertFalse(вывод(self.пара, срок, сегодня="2027-03-31")["candidates"])
        self.assertTrue(вывод(self.пара, срок, сегодня="2027-04-01")["candidates"])
        задача = решение("planned", issue="EX-31", **доказательство)
        self.assertIn("EX-31", вывод(self.пара, задача)["known"][0]["message"])

    def test_фрагмент_эквивалентен_только_в_своих_границах(self):
        м = [метод("А", "а", цепочка="X123456X"), метод("Б", "б", цепочка="Y123456Y")]
        кандидат, = вывод(м)["candidates"]
        self.assertEqual({"А": [[3, 8]], "Б": [[3, 8]]}, кандидат["locations"])
        решение1 = решение("false-positive", **кандидат["evidence"])
        self.assertFalse(вывод(м, решение1)["candidates"])
        с_другим = [метод("А", "а1", цепочка="XX123456X9876"), метод("Б", "б1", цепочка="123456Y9876")]
        другой, = вывод(с_другим, решение1)["candidates"]
        self.assertEqual(list("9876"), другой["evidence"]["statements"])
        третий, = вывод(м + [метод("В", "в", цепочка="123456")], решение1)["candidates"]
        self.assertEqual(["В"], третий["new_members"])
        повтор = вывод([метод("А", "а2", цепочка="123456X123456"), м[1]], решение1)
        self.assertTrue(повтор["alerts"])
        self.assertTrue(повтор["candidates"])

    def test_устаревшее_решение_по_семейству(self):
        старое = решение("false-positive", scope="family", family="Поиск", members=[])
        итог = вывод(self.пара, старое)
        self.assertIn("семейству", итог["alerts"][0]["message"])
        self.assertEqual(["exact"], [x["kind"] for x in итог["candidates"]])

    def test_ошибки_схемы(self):
        д = основание(self.пара)
        for запись in (решение("unknown", **д), решение("planned", **д),
                       решение("deferred", review_after_cycle=4, **д),
                       решение("deferred", review_after="весной", **д),
                       решение("false-positive", **д, typo=True),
                       решение("synchronized", members=["А", "А"]),
                       синхронизация(compare=["signature"]), решение("independent")):
            with self.subTest(запись=запись), self.assertRaises(ValueError):
                вывод(self.пара, запись)
        with self.assertRaises(ValueError):
            вывод(self.пара, синхронизация(), синхронизация())
