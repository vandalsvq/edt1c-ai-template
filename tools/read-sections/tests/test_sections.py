"""Автотесты утилиты выборочного чтения Markdown-разделов tools/read-sections/read-sections.py."""

from __future__ import annotations

import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "tools" / "read-sections" / "read-sections.py"
SPEC = importlib.util.spec_from_file_location("read_sections", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
sys.modules["read_sections"] = MOD
SPEC.loader.exec_module(MOD)


SAMPLE_MD = """# Заголовок документа

Вводный абзац перед первым разделом.

## 1. Общие правила

Текст первого раздела.

```bsl
// # Не заголовок внутри блока кода
## 4. И это тоже не заголовок
```

## 4. Находки и поводы остановки

Правило остановки А.

### 4.1. Подраздел находок

Детали подраздела 4.1.

~~~~markdown
## 5. Фальшивый раздел в тильдах
~~~~

## 5. Отчёты

Формат отчёта роли.

## 6. Как гонять тесты

Вводка к разделу 6.

### 6.2. В рабочей базе через EDT-MCP - основной путь

Шаги штатного прогона.

### 6.2.1. macOS

Особенности macOS, не входящие в 6.2.

### 6.2.2. Скрипт `tools/yaxunit/yaxunit.py`

Запуск одной командой.

## 40. Сороковой раздел

Проверка, что номер 4 не цепляет 40.
"""


class ReadSectionsUnitTests(unittest.TestCase):
    def test_ignores_headings_inside_fenced_code_blocks(self) -> None:
        sections = MOD.parse_markdown_sections(SAMPLE_MD.splitlines())
        titles = [s.raw_title for s in sections]
        self.assertNotIn("Не заголовок внутри блока кода", " ".join(titles))
        self.assertNotIn("4. И это тоже не заголовок", titles)
        self.assertNotIn("5. Фальшивый раздел в тильдах", titles)

    def test_numeric_extraction_includes_nested_and_excludes_sibling(self) -> None:
        out = MOD.extract_markdown_sections(SAMPLE_MD, ["4", "6.2", "6.2.2"])
        self.assertIn("## 4. Находки и поводы остановки", out)
        self.assertIn("### 4.1. Подраздел находок", out)
        self.assertIn("### 6.2. В рабочей базе через EDT-MCP - основной путь", out)
        self.assertIn("### 6.2.2. Скрипт `tools/yaxunit/yaxunit.py`", out)
        self.assertNotIn("### 6.2.1. macOS", out)
        self.assertNotIn("## 40. Сороковой раздел", out)
        self.assertNotIn("## 1. Общие правила", out)

    def test_cyrillic_title_and_backticks_matching(self) -> None:
        out = MOD.extract_markdown_sections(
            SAMPLE_MD,
            ["Отчёты", "Скрипт tools/yaxunit/yaxunit.py"],
        )
        self.assertIn("## 5. Отчёты", out)
        self.assertIn("Формат отчёта роли.", out)
        self.assertIn("### 6.2.2. Скрипт `tools/yaxunit/yaxunit.py`", out)

    def test_overlap_deduplication_preserves_document_order(self) -> None:
        out_a = MOD.extract_markdown_sections(SAMPLE_MD, ["4", "4.1"])
        out_b = MOD.extract_markdown_sections(SAMPLE_MD, ["4.1", "4"])
        self.assertEqual(out_a, out_b)
        self.assertEqual(out_a.count("### 4.1. Подраздел находок"), 1)

    def test_preamble_inclusion(self) -> None:
        out = MOD.extract_markdown_sections(SAMPLE_MD, ["5"], include_preamble=True)
        self.assertTrue(out.startswith("# Заголовок документа\n"))
        self.assertIn("Вводный абзац перед первым разделом.", out)
        self.assertIn("## 5. Отчёты", out)
        self.assertNotIn("## 1. Общие правила", out)

    def test_missing_or_ambiguous_section_raises_error(self) -> None:
        with self.assertRaises(ValueError):
            MOD.extract_markdown_sections(SAMPLE_MD, ["99"])

        dup_md = "## Раздел А\nТекст 1\n## Раздел Б\nТекст 2\n"
        with self.assertRaises(ValueError):
            MOD.extract_markdown_sections(dup_md, ["Раздел"])

    def test_cli_exit_codes_and_toc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_file = Path(tmp) / "doc.md"
            md_file.write_text(SAMPLE_MD, encoding="utf-8")

            buf_out = io.StringIO()
            with mock.patch("sys.stdout", buf_out):
                rc = MOD.main([str(md_file), "--toc"])
            self.assertEqual(rc, 0)
            self.assertIn("## 5. Отчёты", buf_out.getvalue())

            buf_err = io.StringIO()
            with mock.patch("sys.stderr", buf_err):
                rc_missing = MOD.main([str(md_file), "--sections", "несуществующий"])
            self.assertEqual(rc_missing, 2)
            self.assertIn("целиком", buf_err.getvalue())

    def test_all_profiles_and_entry_points(self):
        config = MOD.load_profiles()
        expected = {"base", "docs", "analysis", "bsl", "tests", "edit", "edt", "spec", "stage", "board"}
        self.assertTrue(expected <= config["tasks"].keys())
        self.assertTrue({"stage-tester", "stage-executor", "stage-form-designer", "stage-reviewer"}
                        <= config["roles"].keys())
        for name in (*config["tasks"], *config["roles"]):
            with self.subTest(profile=name):
                output = MOD.read_profiles(config, [name], [])
                self.assertIn("## Проект\n", output)
                if name in config["roles"]:
                    self.assertIn("## 5. Отчёты", output)
                    for path in (f".codex/agents/{name}.toml", f".agents/plugins/edt1c-stage/agents/{name}.md"):
                        self.assertIn(f"--profile {name}", (REPO_ROOT / path).read_text(encoding="utf-8"))
        self.assertIn("## 7. Тесты этапа", MOD.read_profiles(config, ["stage-reviewer"], []))

    def test_incremental_nested(self):
        config = MOD.load_profiles()
        first = MOD.read_profiles(config, ["analysis"], [])
        extra = MOD.read_profiles(config, ["bsl", "edit", "edt"], ["analysis"])
        self.assertIn("### Ключевое, что нужно держать в голове", first)
        self.assertNotIn("### Ключевое, что нужно держать в голове", extra)
        self.assertIn("## Стандарты кода BSL", extra)
        self.assertIn("## Инструменты", extra)
        self.assertEqual(MOD.read_profiles(config, ["base"], ["docs"]), "")

    def test_no_partial_output_on_failure(self):
        for argv in (["--profile", "unknown"], ["--check"]):
            config = MOD.load_profiles()
            config["roles"]["stage-tester"] = ["Соглашения по ко"]
            with mock.patch.object(MOD, "load_profiles", return_value=config), \
                    mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(MOD.main(argv), 2)
                self.assertEqual(out.getvalue(), "")

    def test_cli_range(self):
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(MOD.main(["--profile", "base", "--lines", "2", "6"]), 0)
        expected = MOD.read_profiles(MOD.load_profiles(), ["base"], [])
        self.assertEqual(out.getvalue(), "".join(expected.splitlines(True)[1:6]))


if __name__ == "__main__":
    unittest.main()
