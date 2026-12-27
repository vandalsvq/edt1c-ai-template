"""Составные заголовки Если и ИначеЕсли в диффе BSL."""
import runpy
import unittest
from pathlib import Path


условия = runpy.run_path(str(Path(__file__).resolve().parents[1] / "diff-check.py"))["составные_условия"]


class ConditionsTest(unittest.TestCase):
    def test_threshold_and_named_result(self):
        текст = ('МестоИзменилось = (А И Б ИЛИ В);\nЕсли МестоИзменилось Тогда\n'
                 'ИначеЕсли А И Б Тогда\nИначеЕсли А И (Б ИЛИ В) Тогда')
        self.assertEqual(list(условия(текст, {1, 2, 3, 4})), [4])

    def test_edit_in_continuation_reports_header(self):
        текст = 'Если А ИЛИ Б\n  ИЛИ В\n Тогда\nКонецЕсли;'
        self.assertEqual(list(условия(текст, {2})), [1])
        self.assertEqual(list(условия(текст, {4})), [])

    def test_comments_strings_and_directives(self):
        текст = ('#Если Сервер И Клиент И ВнешнееСоединение Тогда\n'
                 'Если А = "И ""ИЛИ"" Тогда" И Б = "первая\n'
                 '|И ИЛИ // вторая" Тогда // И ИЛИ\n'
                 'ElsIf A AND (B OR C) Then')
        self.assertEqual(list(условия(текст, {1, 2, 3, 4})), [4])
