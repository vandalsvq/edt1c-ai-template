"""Номера задач в добавленных комментариях BSL."""
import runpy
import unittest
from pathlib import Path


задачи = runpy.run_path(str(Path(__file__).resolve().parents[1] / "diff-check.py"))["задачи_в_комментариях"]
МОДУЛЬ = "Project.Extension/src/CommonModules/prj_Пример/Module.bsl"
ТЕСТ = "Project.Tests/src/CommonModules/prj_ТестПример/Module.bsl"


class TaskCommentsTest(unittest.TestCase):
    def test_only_added_comments(self):
        текст = ('\ufeff// prj-242. Проверка\n'
                 '// prj-100 в старой строке\n'
                 'Результат = 1; // см. (PRJ-34), specs/prj-12/plan.md')
        self.assertEqual(list(задачи(МОДУЛЬ, текст, {1, 3})),
                         [(1, 'prj-242'), (3, 'PRJ-34'), (3, 'prj-12')])

    def test_ignore_literals_and_partial_names(self):
        текст = ('Адрес = "https://узел/prj-1/""// prj-2""";\n'
                 'Текст = "первая // prj-3\n'
                 '    |// prj-4 ""текст"""; // prj-5\n'
                 '// prj-build, myprj-6, prj-7a, prj-8_текст, версия 8.3.27')
        self.assertEqual(list(задачи(МОДУЛЬ, текст, {1, 2, 3, 4})), [(3, 'prj-5')])

    def test_header_only_in_test_module(self):
        текст = ('\ufeff// @strict-types\n\n  // prj-242 и prj-15\n'
                 '#Область ТестовыеМетоды\n\n// до prj-242.\nПроцедура Проверить() Экспорт')
        self.assertEqual(list(задачи(ТЕСТ, текст, {3, 6})), [(6, 'prj-242')])
        self.assertEqual(list(задачи(МОДУЛЬ, текст, {3})), [(3, 'prj-242'), (3, 'prj-15')])

    def test_code_ends_header_even_without_region(self):
        текст = '// prj-1\nПроцедура Проверить() // prj-2\n\t// prj-3'
        self.assertEqual(list(задачи(ТЕСТ, текст, {2, 3})), [(2, 'prj-2'), (3, 'prj-3')])
