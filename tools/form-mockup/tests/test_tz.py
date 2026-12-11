"""Пакет ТЗ на форму: раздел Markdown (`fmlib.tz`) и команда `tz`.

Сборка раздела и ответы команды без снимков - без Chrome; прогоны со снимками пропускаются, если Chrome
не найден (`fmlib.render.find_chrome`).
"""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fmlib import DICTIONARY_PATH, render, tz  # noqa: E402
from fmlib.diff import compare  # noqa: E402
from fmlib.dictionary import load_dictionary  # noqa: E402
from fmlib.model import load_model  # noqa: E402
from fmlib.render import Shot  # noqa: E402
from fmlib.tables import changes_table, elements_table  # noqa: E402
from support import temp_dir  # noqa: E402

EXAMPLES = ROOT / "examples"
ORDER = EXAMPLES / "zakaz-pokupatelya.json"
PURCHASE = EXAMPLES / "scenarios" / "1-po-opisaniyu" / "zayavka-na-zakupku.json"
REWORK = EXAMPLES / "scenarios" / "3-dorabotka"
VITRINA = ROOT / "tests" / "fixtures" / "vitrina.json"
CLI = ROOT / "formmockup.py"
CHROME, _ = render.find_chrome()
LINK = re.compile(r"\]\(<?([^)<>]+)>?\)")


def run(*arguments, env=None):
    return subprocess.run([sys.executable, str(CLI), "tz", *map(str, arguments)], capture_output=True, text=True,
                          encoding="utf-8", env=env)


def links(text: str) -> list:
    return LINK.findall(text)


class BuildTest(unittest.TestCase):
    """Раздел ТЗ по модели и списку снимков - без Chrome."""

    @classmethod
    def setUpClass(cls):
        cls.dictionary = load_dictionary(DICTIONARY_PATH)
        cls.folder = Path("пакет")

    def build(self, model, shots, **options):
        return tz.build(model, self.dictionary, "форма", shots, "форма.html", "форма.json", **options)

    def test_new_form(self):
        model = load_model(ORDER)
        shots = [Shot(self.folder / "форма.png", "form"),
                 Shot(self.folder / "форма__ГруппаСтраницы_ГруппаДополнительно.png", "form", "ГруппаСтраницы",
                      "ГруппаДополнительно"),
                 Shot(self.folder / "форма__примечания.png", "notes")]
        text = self.build(model, shots)
        self.assertTrue(text.startswith("### Форма «Заказ покупателя»\n"))
        self.assertIn("Вид формы: Форма документа.", text)
        self.assertIn("![Форма «Заказ покупателя»](форма.png)", text)
        # Закладка - по заголовку из модели, панель не названа: она в форме одна
        self.assertIn("Закладка «Дополнительно»:\n\n![Форма «Заказ покупателя»: закладка «Дополнительно»]"
                      "(форма__ГруппаСтраницы_ГруппаДополнительно.png)", text)
        self.assertIn(elements_table(model, self.dictionary), text)
        self.assertIn("![Примечания](форма__примечания.png)", text)
        self.assertIn("1. «Подбор» (`ТоварыПодобрать`) - открывает форму подбора с остатками", text)
        self.assertNotIn("Предложено без задачи", text)
        self.assertNotIn("#### Правки", text)
        self.assertEqual(links(text), ["форма.json", "форма.html", "форма.png",
                                       "форма__ГруппаСтраницы_ГруппаДополнительно.png", "форма__примечания.png"])
        self.assertNotIn("\u2014", text)
        self.assertNotIn("\u2013", text)

    def test_sections_order(self):
        text = self.build(load_model(ORDER), [])
        positions = [text.index(heading) for heading in ("#### Макет", "#### Элементы формы", "#### Примечания")]
        self.assertEqual(positions, sorted(positions))

    def test_suggestion(self):
        text = self.build(load_model(PURCHASE), [])
        self.assertRegex(text, r"Предложено без задачи: «[^»]+» \(`\w+`\)")

    def test_without_notes(self):
        model = load_model(ORDER)
        drop_notes(model["form"])
        text = self.build(model, [Shot(self.folder / "форма.png", "form")])
        self.assertNotIn("#### Примечания", text)
        self.assertNotIn("| № |", text)

    def test_changes(self):
        before = load_model(REWORK / "dogovor-было.json")
        model = load_model(REWORK / "dogovor.json")
        diff = compare(before, model, self.dictionary)
        shots = [Shot(self.folder / "форма__правки.png", "diff"), Shot(self.folder / "форма__стало.png", "after")]
        text = self.build(model, shots, before=before, before_ref="форма__было.json", diff=diff)
        self.assertTrue(text.startswith("### Изменения формы «Договор»\n"))
        self.assertIn("было: [`форма__было.json`](форма__было.json)", text)
        self.assertIn("режимы «Было / Стало / Правки»", text)
        self.assertIn("#### Правки\n\nНомер правки на рисунке - как в таблице изменений.\n\n![Правки](форма__правки.png)",
                      text)
        self.assertIn(changes_table(diff, self.dictionary), text)
        self.assertIn("#### Стало\n\n![Стало](форма__стало.png)", text)
        # Полная таблица элементов «стало» - у пакета без --before
        self.assertNotIn("#### Элементы формы", text)

    def test_changed_page_from_before(self):
        """Закладка с правкой есть только в «было» (удалена) - подпись по ее заголовку там."""
        before = load_model(ORDER)
        model = load_model(ORDER)
        pages = next(item for item in model["form"]["items"] if item.get("name") == "ГруппаСтраницы")
        pages["items"] = [item for item in pages["items"] if item["name"] != "ГруппаДополнительно"]
        diff = compare(before, model, self.dictionary)
        shot = Shot(self.folder / "форма__правки__ГруппаСтраницы_ГруппаДополнительно.png", "diff", "ГруппаСтраницы",
                    "ГруппаДополнительно")
        text = self.build(model, [shot], before=before, before_ref="было.json", diff=diff)
        self.assertIn("Закладка «Дополнительно»:", text)

    def test_page_with_panel(self):
        """Панелей закладок несколько - в подписи и панель."""
        model = load_model(VITRINA)
        shot = Shot(self.folder / "форма__СтраницыСлева_СтраницаСлеваПрочее.png", "form", "СтраницыСлева",
                    "СтраницаСлеваПрочее")
        text = self.build(model, [shot])
        self.assertRegex(text, r"Закладка «[^»]+» панели «[^»]+»:")

    def test_without_chrome(self):
        text = self.build(load_model(ORDER), [], chrome=False)
        self.assertIn(tz.NO_PNG, text)
        self.assertNotIn("![", text)

    def test_link_target(self):
        self.assertEqual(tz.target("форма.png"), "форма.png")
        self.assertEqual(tz.target("форма (1).png"), "<форма (1).png>")
        self.assertEqual(tz.image("[а]", Path("а б.png")), "![\\[а\\]](<а б.png>)")


class StaleFilesTest(unittest.TestCase):
    def test_only_package_files(self):
        folder = temp_dir(prefix="formmockup-tz-")
        names = ["форма.md", "форма.html", "форма.png", "форма__правки.png", "форма__Стр_Закладка.png",
                 "форма.json", "форма__было.json", "другая.png", "формаX.png", "форма__заметки.txt"]
        for name in names:
            (folder / name).write_text("", encoding="utf-8")
        found = [path.name for path in tz.stale_files(folder, "форма")]
        self.assertEqual(sorted(found), sorted(["форма.md", "форма.html", "форма.png", "форма__правки.png",
                                                "форма__Стр_Закладка.png"]))


class CommandTest(unittest.TestCase):
    """Ответы `tz` без снимков: модель не рисуется, Chrome нет."""

    def test_blocked_model_keeps_package(self):
        folder = temp_dir(prefix="formmockup-tz-")
        model = folder / "плохая.json"
        model.write_text(json.dumps({"version": 1, "form": {"items": [{"type": "Нет", "name": "Х"}]}}),
                         encoding="utf-8")
        package = folder / "пакет"
        package.mkdir()
        (package / "плохая.md").write_text("прежний", encoding="utf-8")
        result = run(model, "-o", package)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        # Модель не нарисована - прежний пакет не тронут
        self.assertEqual((package / "плохая.md").read_text(encoding="utf-8"), "прежний")
        self.assertFalse((package / "плохая.json").exists())

    def test_no_chrome(self):
        folder = temp_dir(prefix="formmockup-tz-")
        env = dict(os.environ, FORMMOCKUP_CHROME=str(folder / "нет-chrome"))
        result = run(ORDER, "-o", folder, env=env)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        text = (folder / "zakaz-pokupatelya.md").read_text(encoding="utf-8")
        self.assertIn(tz.NO_PNG, text)
        self.assertTrue((folder / "zakaz-pokupatelya.html").is_file())
        self.assertTrue((folder / "zakaz-pokupatelya.json").is_file())


@unittest.skipIf(CHROME is None, "Chrome не найден")
class PackageTest(unittest.TestCase):
    """`tz` со снимками: ссылки раздела ведут на файлы пакета, копии моделей, повторный прогон."""

    def assert_links(self, folder: Path, text: str):
        for link in links(text):
            with self.subTest(link=link):
                self.assertTrue((folder / link).is_file(), link)

    def test_new_form_and_rerun(self):
        folder = temp_dir(prefix="formmockup-tz-")
        result = run(ORDER, "-o", folder)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = (folder / "zakaz-pokupatelya.md").read_text(encoding="utf-8")
        self.assert_links(folder, text)
        self.assertIn("zakaz-pokupatelya__примечания.png", text)
        self.assertEqual((folder / "zakaz-pokupatelya.json").read_bytes(), ORDER.read_bytes())
        # Повторный прогон: снимок исчезнувшей закладки удален, чужие файлы и копия модели - на месте
        (folder / "zakaz-pokupatelya__ГруппаСтраницы_Старая.png").write_bytes(b"")
        (folder / "другая.png").write_bytes(b"")
        result = run(ORDER, "-o", folder)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((folder / "zakaz-pokupatelya__ГруппаСтраницы_Старая.png").exists())
        self.assertTrue((folder / "другая.png").exists())
        self.assertEqual((folder / "zakaz-pokupatelya.md").read_text(encoding="utf-8"), text)

    def test_model_folder(self):
        """Пакет в каталоге модели - модель не копируется, ссылка на нее как есть."""
        folder = temp_dir(prefix="formmockup-tz-")
        model = folder / "форма.json"
        shutil.copyfile(ORDER, model)
        result = run(model, "-o", folder)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(path.name for path in folder.glob("*.json")), ["форма.json"])
        text = (folder / "форма.md").read_text(encoding="utf-8")
        self.assertIn("Модель: [`форма.json`](форма.json)", text)
        self.assert_links(folder, text)

    def test_changes(self):
        folder = temp_dir(prefix="formmockup-tz-")
        # Устаревшая копия модели в пакете - перезаписывается
        (folder / "dogovor.json").write_text("{}", encoding="utf-8")
        result = run(REWORK / "dogovor.json", "--before", REWORK / "dogovor-было.json", "-o", folder)
        # Код 1: в модели доработки нарочно новый реквизит без `attributes` - замечание [data-path]
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("[data-path]", result.stdout)
        text = (folder / "dogovor.md").read_text(encoding="utf-8")
        self.assert_links(folder, text)
        self.assertIn("![Правки](dogovor__правки.png)", text)
        self.assertIn("![Стало](dogovor__стало.png)", text)
        self.assertEqual((folder / "dogovor.json").read_bytes(), (REWORK / "dogovor.json").read_bytes())
        self.assertEqual((folder / "dogovor__было.json").read_bytes(), (REWORK / "dogovor-было.json").read_bytes())


def drop_notes(node: dict):
    node.pop("note", None)
    for key in ("commandBar",):
        if isinstance(node.get(key), dict):
            drop_notes(node[key])
    for item in node.get("items") or []:
        drop_notes(item)


if __name__ == "__main__":
    unittest.main()
