"""Автономные тесты разбора и верификации report.xml в tools/yaxunit/yaxunit.py без запуска 1С."""

from __future__ import annotations

import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "yaxunit.py"
SPEC = importlib.util.spec_from_file_location("yaxunit", SCRIPT_PATH)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)
MOD.ПРОЕКТ = "Example"
MOD.ПРОЕКТ_ТЕСТОВ = "Tests"
MOD.РАСШИРЕНИЕ = "Example"
MOD.РАСШИРЕНИЕ_ТЕСТОВ = "Tests"


def make_fake_tree(root: Path, version: str = "1.0.0.1") -> Path:
    cfg = root / MOD.ПРОЕКТ / "src" / "Configuration"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "Configuration.mdo").write_text(
        f"<mdclass:Configuration><version>{version}</version></mdclass:Configuration>\n",
        encoding="utf-8",
    )
    for mod in ("prj_ТестОдин", "prj_ТестДва"):
        mdir = root / MOD.ПРОЕКТ_ТЕСТОВ / "src" / "CommonModules" / mod
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / "Module.bsl").write_text("Процедура ИсполняемыеСценарии() Экспорт\nКонецПроцедуры\n", encoding="utf-8")
    return root


def write_log(directory: Path, version: str = "1.0.0.1") -> None:
    (directory / "yax.log").write_text(
        f"- Имя: Example\n- Версия: {version}\n"
        "- Имя: Tests\n- БезопасныйРежим: Нет\n"
        "- Имя: YAXUNIT\n- БезопасныйРежим: Нет\n",
        encoding="utf-8",
    )


class YaxunitReportCheckTests(unittest.TestCase):
    def test_green_report_with_all_requested_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp) / "repo")
            out_dir = Path(tmp) / "run"
            out_dir.mkdir()
            report = out_dir / "report.xml"
            time.sleep(0.02)
            report.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="prj_ТестОдин">
    <testcase classname="prj_ТестОдин.Набор" name="Проверка1"/>
    <testcase classname="prj_ТестОдин.Набор" name="Проверка2"/>
  </testsuite>
  <testsuite name="prj_ТестДва">
    <testcase classname="prj_ТестДва.Набор" name="ПроверкаА"/>
  </testsuite>
</testsuites>
""",
                encoding="utf-8",
            )
            write_log(report.parent)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = MOD.проверить_готовый_отчет(
                    report,
                    исходники=root,
                    ожидаемые_модули=["prj_ТестОдин", "prj_ТестДва"],
                )
            self.assertEqual(rc, MOD.КОД_ЗЕЛЕНЫЙ)
            self.assertIn("ВЕРДИКТ: зеленый", buf.getvalue())
            self.assertIn("prj_ТестОдин 2/2", buf.getvalue())

    def test_unverified_report_cannot_pass_review(self) -> None:
        cases = {
            "no_log": "yax.log",
            "wrong_version": "версия",
            "no_configuration": "Configuration.mdo",
            "no_tests": "исходники Tests",
        }
        for case, reason in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                root = make_fake_tree(Path(tmp) / "repo")
                report = Path(tmp) / "report.xml"
                if case == "no_configuration":
                    (root / MOD.ПРОЕКТ).rename(root / "other_project")
                if case == "no_tests":
                    (root / MOD.ПРОЕКТ_ТЕСТОВ).rename(root / "other_tests")
                if case != "no_log":
                    write_log(report.parent, "1.0.0.0" if case == "wrong_version" else "1.0.0.1")
                report.write_text(
                    '<testsuite name="prj_ТестОдин"><testcase classname="prj_ТестОдин.Набор" name="Успех"/></testsuite>',
                    encoding="utf-8",
                )
                with mock.patch("sys.stdout", new_callable=io.StringIO) as buf:
                    rc = MOD.проверить_готовый_отчет(report, root, ["prj_ТестОдин"])
                self.assertEqual(rc, MOD.КОД_СТЕНД)
                self.assertIn(reason, buf.getvalue())
                self.assertNotIn("ВЕРДИКТ: зеленый", buf.getvalue())

    def test_only_skipped_tests_cannot_produce_false_green(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp) / "repo")
            report = Path(tmp) / "report.xml"
            time.sleep(0.02)
            report.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="prj_ТестОдин">
    <testcase classname="prj_ТестОдин.Набор" name="Пропущенный">
      <skipped message="отключен"/>
    </testcase>
  </testsuite>
</testsuites>
""",
                encoding="utf-8",
            )
            write_log(report.parent)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = MOD.проверить_готовый_отчет(
                    report,
                    исходники=root,
                    ожидаемые_модули=["prj_ТестОдин"],
                )
            self.assertEqual(rc, MOD.КОД_СТЕНД)
            self.assertIn("ПРОПУЩЕН", buf.getvalue())
            self.assertNotIn("ВЕРДИКТ: зеленый", buf.getvalue())

    def test_missing_requested_module_returns_stand_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp) / "repo")
            report = Path(tmp) / "report.xml"
            time.sleep(0.02)
            report.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="prj_ТестОдин">
    <testcase classname="prj_ТестОдин.Набор" name="Проверка1"/>
  </testsuite>
</testsuites>
""",
                encoding="utf-8",
            )
            write_log(report.parent)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = MOD.проверить_готовый_отчет(
                    report,
                    исходники=root,
                    ожидаемые_модули=["prj_ТестОдин", "prj_ТестДва"],
                )
            self.assertEqual(rc, MOD.КОД_СТЕНД)
            self.assertIn("отсутствуют запрошенные модули: prj_ТестДва", buf.getvalue())

    def test_stale_report_older_than_source_returns_stand_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp) / "repo")
            report = Path(tmp) / "report.xml"
            report.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="prj_ТестОдин">
    <testcase classname="prj_ТестОдин.Набор" name="Проверка1"/>
  </testsuite>
</testsuites>
""",
                encoding="utf-8",
            )
            old_ts = time.time() - 120
            os.utime(report, (old_ts, old_ts))

            write_log(report.parent)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = MOD.проверить_готовый_отчет(
                    report,
                    исходники=root,
                    ожидаемые_модули=["prj_ТестОдин"],
                )
            self.assertEqual(rc, MOD.КОД_СТЕНД)
            self.assertIn("отчет устарел", buf.getvalue())

    def test_failed_test_returns_red_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp) / "repo")
            report = Path(tmp) / "report.xml"
            time.sleep(0.02)
            report.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="prj_ТестОдин">
    <testcase classname="prj_ТестОдин.Набор" name="ПадающийТест">
      <failure message="Ожидалось 1, получено 2"/>
    </testcase>
  </testsuite>
</testsuites>
""",
                encoding="utf-8",
            )
            write_log(report.parent)
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = MOD.проверить_готовый_отчет(
                    report,
                    исходники=root,
                    ожидаемые_модули=["prj_ТестОдин"],
                )
            self.assertEqual(rc, MOD.КОД_КРАСНЫЙ)
            self.assertIn("КРАСНЫЙ", buf.getvalue())
            self.assertIn("ВЕРДИКТ: красный", buf.getvalue())

    def test_cli_checks_local_tree_without_stand(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp))
            report = root / "report.xml"
            write_log(root)
            report.write_text('<testsuite name="Tests.prj_ТестОдин"><testcase name="Один"/>'
                              '<testcase name="Два"><skipped message="причина"/></testcase></testsuite>',
                              encoding="utf-8")
            args = ["yaxunit.py", "--проверить-отчёт", str(report), "--модули", "prj_ТестОдин"]
            with mock.patch.object(MOD, "КОРЕНЬ", root), mock.patch.object(sys, "argv", args), \
                    mock.patch.object(MOD, "прочитать_конфиг", side_effect=AssertionError), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(MOD.главная(), MOD.КОД_ЗЕЛЕНЫЙ)
                self.assertIn("причина", out.getvalue())
                args.append("--без-свежести")
                with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as error:
                    MOD.главная()
                self.assertEqual(error.exception.code, 2)

    def test_skipped_module_with_green_neighbor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp))
            report = root / "report.xml"
            write_log(root)
            report.write_text('<testsuites><testsuite><testcase classname="Tests.prj_ТестОдин.А"/>'
                              '<testcase classname="prj_ТестДва.Б"><skipped/></testcase></testsuite></testsuites>',
                              encoding="utf-8")
            for own_run in (True, False):
                with self.subTest(own_run=own_run), mock.patch("sys.stdout", io.StringIO()) as out:
                    rc = MOD.проверить_готовый_отчет(report, root, ["prj_ТестОдин", "prj_ТестДва"],
                                                    после_запуска=own_run)
                    self.assertEqual(rc, MOD.КОД_СТЕНД)
                    self.assertIn("все тесты модуля пропущены: prj_ТестДва", out.getvalue())

    def test_empty_skipped_and_broken_reports_without_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_fake_tree(Path(tmp))
            report = root / "report.xml"
            write_log(root)
            for xml in ("<testsuite/>", "<testcase><skipped/></testcase>", "<testsuite>"):
                with self.subTest(xml=xml), mock.patch("sys.stdout", io.StringIO()):
                    report.write_text(xml, encoding="utf-8")
                    self.assertEqual(MOD.проверить_готовый_отчет(report, root, None), MOD.КОД_СТЕНД)


if __name__ == "__main__":
    unittest.main()
