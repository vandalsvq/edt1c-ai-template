"""Искусственные справочники и модель индекса. Запуск через unittest discover."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import references


def module(source="project", name="Строки"):
    return {"id": f"{source}:CommonModule.{name}", "name": name, "kind": "CommonModule",
            "path": f"CommonModules/{name}/Module.bsl", "status": "ok"}


def method(owner, name="Сжать", **changes):
    return {"name": name, "module": owner["id"], "id": owner["id"] + "." + name,
            "kind": "function", "async": False, "export": True, "status": "ok",
            "path": owner["path"], "line": 45, "guards": [], "context": ["server"],
            "regions": ["ПрограммныйИнтерфейс", "Коды"],
            "parameters": [{"name": "Код", "by_value": True, "default": None},
                           {"name": "Префикс", "by_value": False, "default": '"К,""а"""'}],
            **changes}


def block(signature='Функция Сжать(Знач Код, Префикс = "К,""а""") Экспорт', context="server"):
    return f"<!-- bsl-audit:begin Строки -->\n`{signature}`\nКонтекст: {context}\n<!-- bsl-audit:end -->"


class ReferencesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.docs = self.root / "docs"
        self.docs.mkdir()
        self.file = self.docs / "строки.md"
        self.cfg = {"source": "project", "coverage": "full", "files": ["docs/строки.md"]}
        self.m = module()
        self.mods = [self.m]
        self.methods = [method(self.m)]

    def run_check(self, text):
        self.file.write_text(text, encoding="utf-8-sig")
        return references.check(self.root, [self.cfg], self.mods, self.methods)

    def kinds(self, text):
        return [r["kind"] for r in self.run_check(text)]

    def test_short_async_checked(self):
        self.methods = [method(self.m, parameters=[])]
        self.cfg["coverage"] = "listed"
        text = "| Метод | Модуль |\n| --- | --- |\n| `Асинх Сжать()` | `Строки` |"
        self.assertEqual(self.kinds(text), ["async"])

    def test_examples_are_not_contracts(self):
        text = ("См. `Сжать()`, `Строки.НеСуществует(Код)`.\n"
                "~~~bsl\n" + block() + "\n~~~\n"
                "| Ошибка | Правильно |\n| --- | --- |\n| `Сжать()` | `Сжать(Код)` |")
        self.assertEqual(self.kinds(text), ["missing"])
        self.assertFalse(self.run_check(text + "\n" + block()))

    def test_missing_and_proposed_block(self):
        result, = self.run_check("Авторское пояснение")
        self.assertEqual(result["source_line"], 45)
        self.assertEqual(result["kind"], "missing")
        self.assertEqual(self.file.read_text(encoding="utf-8-sig"), "Авторское пояснение")
        self.assertEqual(result["suggestion"], block())
        self.assertFalse(self.run_check("Пояснение\n" + result["suggestion"]))

    def test_name_arity_and_location(self):
        results = self.run_check("## API\n" + block("Функция Сжать(Знач Строка) Экспорт"))
        self.assertEqual({i["kind"] for i in results}, {"arity", "parameter"})
        self.assertEqual({i["line"] for i in results}, {2})
        self.assertEqual({i["path"] for i in results}, {"docs/строки.md"})

    def test_order_and_value_semantics(self):
        self.assertEqual(self.kinds(block("Функция Сжать(Префикс, Код) Экспорт")).count("parameter"), 2)
        kinds = self.kinds(block("Асинх Процедура Сжать(Код, Префикс) Экспорт", "managed_client"))
        self.assertCountEqual(kinds, ["required", "by_value", "context", "async", "kind"])
        self.assertEqual(self.kinds(block().replace('"К,', '"к,')), ["default"])

    def test_obsolete_private_and_excluded(self):
        for name in ("СлужебныйПрограммныйИнтерфейс", "УстаревшиеПроцедурыИФункции"):
            self.methods.append(method(self.m, name, regions=["ПрограммныйИнтерфейс", name]))
        self.methods.extend([method(self.m, "Внутренний", export=False),
                             method(self.m, "Обертка")])
        self.cfg["exclude"] = {"Строки.Обертка": "Прокси описан в разделе клиентов"}
        self.assertFalse(self.run_check(block()))
        self.assertEqual(self.kinds(block()+"\n"+block("Функция Внутренний() Экспорт")),
                         ["not_public"])

    def test_rename_and_duplicate(self):
        self.assertCountEqual(self.kinds(block().replace("Сжать", "СтароеИмя")),
                              ["unknown_method", "missing"])
        self.assertEqual(self.kinds(block()+"\n"+block()), ["duplicate"])

    def test_expired_exclusion_and_guarded_private_method(self):
        self.cfg["exclude"] = {"Строки.Удалена": "Прокси"}
        self.methods.append(method(self.m, "Внутренний", export=False, guards=["#Если Сервер Тогда"]))
        self.assertEqual(self.kinds(block()), ["stale_exclusion"])

    def test_listed_only_reports_partial_modules_for_listed_methods(self):
        self.cfg["coverage"] = "listed"
        self.mods.append(module(name="Посторонний") | {"status": "partial"})
        self.assertFalse(self.run_check(block()))
        self.m["status"] = "partial"
        self.assertEqual(self.kinds(block()), ["unverified"])

    def test_directory_and_links(self):
        self.cfg["index"] = "docs/README.md"
        index = self.docs / "README.md"
        index.write_text("[X](потерян.md)\n\n```\n[Пример](строки.md)\n```", encoding="utf-8")
        self.assertCountEqual(self.kinds(block()), ["link", "orphan"])
        index.write_text("[X](строки.md#примеры-вызовов)", encoding="utf-8")
        self.assertEqual(self.kinds(block()), ["link"])
        self.assertFalse(self.run_check("## Примеры вызовов\n" + block() + "\n[Пример](https://example.org)"))

    def test_incomplete(self):
        self.assertEqual(self.kinds(block().replace("Контекст:", "???")), ["unverified"])
        self.assertEqual(self.kinds(block().split("<!-- bsl-audit:end")[0]), ["unverified"])
        self.assertEqual(self.kinds(block(context="wrong")), ["unverified"])
        self.cfg["files"].append("docs/lost.md")
        alert, = self.run_check("")
        self.assertEqual(alert["kind"], "unverified")
        self.assertIn("Строки", alert["message"])

    def test_bad_block_is_local(self):
        other = module(name="Даты")
        self.mods.append(other)
        self.methods.extend([method(other, "Получить"), method(self.m, "Дополнить")])
        broken = block().replace("Контекст:", "???")
        alerts = self.run_check(broken)
        self.assertEqual(alerts[0]["kind"], "unverified")
        self.assertEqual(alerts[0]["line"], 1)
        self.assertEqual({i["method"] for i in alerts if i["kind"] == "missing"},
                         {item["id"] for item in self.methods[1:]})
        alerts = self.run_check(block("повреждено"))
        self.assertEqual(alerts[1]["method"], self.methods[1]["id"])

    def test_unreliable_code(self):
        self.m["status"] = "partial"
        self.assertEqual(self.kinds(""), ["unverified"])
        self.m["status"] = "ok"
        self.methods[0]["status"] = "isolated"
        self.assertEqual(self.kinds(block()), ["unverified"])
        self.methods[0]["status"] = "ok"
        self.methods[0]["guards"] = ["#Если Клиент Тогда"]
        self.assertEqual(self.kinds(block()), ["unverified"])
        self.methods += [method(self.m)]
        self.assertEqual(self.kinds(block()), ["unverified"])

    def test_bsp_table(self):
        table = ("| Метод | Модуль |\n| --- | --- |\n"
                 "| `Сжать(...)` | `Строки`, `СтрокиКлиент` |\n"
                 "| `Обработать(Код, Отказ = Ложь)` | `Строки` |")
        self.cfg.update(source="host", coverage="listed")
        self.assertEqual(self.kinds(table), ["unverified"])
        server, client = module("host"), module("host", "СтрокиКлиент")
        self.mods.extend((server, client))
        self.methods.extend((method(server), method(client), method(server, "Иное"),
                             method(server, "Обработать", parameters=[
                                 {"name": "Код", "by_value": True, "default": None},
                                 {"name": "Отказ", "by_value": False, "default": "ЛОЖЬ"}])))
        self.assertEqual(self.kinds(table), ["unverified", "unverified"])
        self.assertIn("default", self.kinds(table.replace("Ложь", "Истина")))
        self.assertIn("parameter", self.kinds(table.replace("...", "Ошибка, ...")))
        self.assertIn("unknown_method", self.kinds(table.replace("Сжать", "Неизвестный")))

    def test_modules_scope(self):
        self.cfg["modules"] = ["Строки"]
        other = module("project", "СтрокиКлиент")
        self.mods.append(other)
        self.methods.append(method(other))
        self.assertFalse(self.run_check(block()))
        self.cfg["modules"] = ["Отсутствует"]
        self.assertEqual(self.kinds(block()), ["module"])

    def test_bsp_lists_and_coverage(self):
        self.cfg["coverage"] = "listed"
        self.file.write_text(
            "## Примеры вызовов\n- `Строки.Неверный(Код)`\n"
            "## Удаление пробелов\n- `Строки.Сжать(Код, ...)` / `Строки.Сжать(…)` - см. `Чужое.Имя()`\n"
            "- `Сжать(...)`\n- `Другая(...)`\n"
            "### Справка\n| Метод | Назначение |\n| --- | --- |\n| `Сжать(Код)` | Пример |\n"
            "- `Строки.Удалена()`\n", encoding="utf-8")
        coverage = []
        alerts = references.check(self.root, [self.cfg], self.mods, self.methods, coverage)
        summary, = coverage
        self.assertEqual((summary["checked"], summary["short"], summary["skipped"]), (2, 2, 4))
        self.assertEqual([x["line"] for x in summary["sections"]], [5, 10])
        self.assertEqual(sorted(x["line"] for x in alerts), [4, 4, 5, 10, 11])
        self.assertEqual([x["line"] for x in alerts if x["kind"] == "unknown_method"], [11])
        coverage.clear()
        alerts = references.check(self.root, [self.cfg], [], [], coverage)
        self.assertEqual(coverage[0]["checked"], 0)
        self.assertEqual(coverage[0]["skipped"], 6)
        self.assertEqual([x["kind"] for x in alerts], ["unverified"])

    def test_clean_summary_separate_from_findings(self):
        self.file.write_text(block(), encoding="utf-8")
        coverage = []
        self.assertFalse(references.check(self.root, [self.cfg], self.mods, self.methods, coverage))
        self.assertEqual((coverage[0]["checked"], coverage[0]["skipped"]), (1, 0))

    def test_invalid_config(self):
        for extra in ({"source": None}, {"coverage": "all"}, {"modules": "Строки"},
                      {"extra": 1}, {"exclude": {"Строки.Сжать": ""}},
                      {"files": ["../code.md"]}, {"files": ["/tmp/test.md"]},
                      {"index": "config.json"}, {"index": None}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                references.check(self.root, [self.cfg | extra], self.mods, self.methods)

    def test_link_escape(self):
        self.assertEqual(self.kinds(block()+"\n[Обход](../../private.md)"), ["link"])
        try:
            (self.docs / "external.md").symlink_to(self.root.parent / "private.md")
        except OSError:
            self.skipTest("Символьные ссылки недоступны на этом стенде")
        self.assertEqual(self.kinds(block()+"\n[Обход](external.md)"), ["link"])


class DamagedModuleTest(unittest.TestCase):
    """Соседи повреждённого метода остаются в API, тело повреждённого не используется."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def scan(self, name, extra):
        import indexer
        path = self.root / "CommonModules" / name / "Module.bsl"
        path.parent.mkdir(parents=True)
        path.write_text("#Область ПрограммныйИнтерфейс\n"
                        "Асинх Функция Скачать(Адрес, Имя = \"\") Экспорт\nКонецФункции\n"
                        "Процедура Закрыть() Экспорт\nКонецПроцедуры\n#КонецОбласти\n" + extra,
                        encoding="utf-8")
        (found,) = indexer.scan(self.root, "project")
        return found

    def test_recover_only_adjacent_api(self):
        module_, items = self.scan("А", "Процедура Сломана()\nА = ;\nКонецПроцедуры")
        self.assertEqual(module_["status"], "partial")
        self.assertEqual([m["status"] for m in items], ["isolated", "isolated", "unsafe"])
        self.assertEqual([references.host_api(module_, m) for m in items], [True, True, False])

    def test_no_recovery_across_directive(self):
        module_, items = self.scan("А", "Процедура Сломана()\n#Если Сервер Тогда\nА = ;\nКонецПроцедуры")
        self.assertFalse(any(references.host_api(module_, m) for m in items))

    def test_nfd_directory_name(self):
        module_, items = self.scan("Фаи\u0306л", "")
        self.assertEqual(module_["name"], "Файл")
        self.assertEqual(items[0]["id"], "project:CommonModule.Файл.Скачать")

