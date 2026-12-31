"""Обращение к результату вызова в добавленных строках BSL."""
import runpy
import unittest
from pathlib import Path


проверить = runpy.run_path(str(Path(__file__).resolve().parents[1] / "diff-check.py"))["точка_после_вызова"]


class ResultAccessTest(unittest.TestCase):
    def test_method_property_and_chain(self):
        текст = 'Кэш.Получить(Ключ).Имя;\nЗапрос.Выполнить().Выбрать().Следующий();\nGet((A + B)) . Size;'
        self.assertEqual(list(проверить(текст, {1, 2, 3})), [1, 2, 3])

    def test_continuation_and_diff_scope(self):
        текст = 'Ссылка = Найти(Код) // комментарий\n    .\n    Ссылка;\nИмя = Ссылка.Имя;'
        for номер in (1, 2, 3):
            self.assertEqual(list(проверить(текст, {номер})), [номер])
        self.assertEqual(list(проверить(текст, {4})), [])

    def test_grouping_and_ordinary_calls(self):
        текст = 'Результат = (Объект).Имя;\nВозврат (Ссылка).Код;\nОбъект.Товары.Количество();'
        self.assertEqual(list(проверить(текст, {1, 2, 3})), [])

    def test_comments_and_multiline_string(self):
        текст = ('// Найти().Имя\nТекст = "Текст ""Получить().Имя""\n'
                 '|Вызов().Код";\nОтвет = Получить(")").Код;')
        self.assertEqual(list(проверить(текст, {1, 2, 3, 4})), [4])

    def test_test_module_excluded(self):
        текст = 'ЮТест.ОжидаетЧто(Итог).Равно(1);'
        self.assertEqual(list(проверить(текст, {1}, "Example.Tests/src/CommonModules/Test/Module.bsl")), [])
