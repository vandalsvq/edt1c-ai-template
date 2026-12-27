"""Длина кода в строке BSL для diff-check."""
import runpy
import unittest
from pathlib import Path


модуль = runpy.run_path(str(Path(__file__).resolve().parents[1] / "diff-check.py"))
длина = модуль["длина_кода"]
предел = модуль["предел_длины_строки"]
перенос_первого = модуль["перенос_перед_первым_параметром"]


class LineLengthTest(unittest.TestCase):
    def test_comment_after_code(self):
        for размер in (120, 121):
            код = '\t' + 'Я' * (размер - 2) + ';'
            for комментарий in ('', ' // см. Модуль.Тип', '\t// ' + 'пояснение ' * 30):
                with self.subTest(размер=размер, комментарий=комментарий):
                    self.assertEqual(длина(код + комментарий), размер)

    def test_literal_and_continuation(self):
        for код in ('\tПуть = "https://узел/""//""";', '\t|// ""цитата"" //";', 'Значение = "первая //'):
            with self.subTest(код=код):
                self.assertEqual(длина(код), len(код))
        self.assertEqual(длина('\t|//"; // пояснение'), len('\t|//";'))
        self.assertEqual(длина('\t// самостоятельный комментарий'), 0)
        for начало in ('Значение = "', '\t|'):
            строка = начало.ljust(120, 'я') + ' \t'
            self.assertEqual(длина(строка), 122)

    def test_method_header_length_limit(self):
        заголовок = 'Процедура Тест(знач ' + 'А' * 140 + ') Экспорт'
        self.assertLessEqual(длина(заголовок), 170)
        self.assertEqual(предел(заголовок), 170)
        self.assertEqual(предел('Асинх ' + заголовок + ' // комментарий'), 170)
        многострочный = 'Функция Тест(знач Суффикс = ")", знач ' + 'А' * 90 + ','
        self.assertEqual(предел(многострочный), 120)
        self.assertEqual(предел('\tРезультат = Тест(А, Б);'), 120)

    def test_method_header_wrap_before_first_param(self):
        for строка in (
            'Процедура Тест(',
            'Функция Тест(   ',
            'Асинх Процедура Тест( // комментарий',
        ):
            with self.subTest(строка=строка):
                self.assertTrue(перенос_первого(строка))
        for строка in (
            'Процедура Тест(знач А,',
            'Функция Тест() Экспорт',
            'Процедура Тест(знач А, знач Б) Экспорт',
            '\tВызов(',
        ):
            with self.subTest(строка=строка):
                self.assertFalse(перенос_первого(строка))
