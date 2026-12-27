"""Сквозные сценарии на отдельном синтетическом дереве EDT."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
import audit

CODE = """#Область ПрограммныйИнтерфейс
// Удаляет пробелы по краям.
Функция ОчиститьКод(Знач Код, Регистр = Истина) Экспорт
    Код = СокрЛП(Код);
    Если Регистр Тогда
        Код = ВРег(Код);
    КонецЕсли;
    Возврат Код;
КонецФункции
#КонецОбласти
"""
DOC = """<!-- bsl-audit:begin Строки -->
`Функция ОчиститьКод(Знач Код, Регистр = Истина) Экспорт`
Контекст: server
<!-- bsl-audit:end -->
"""

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else audit.dump(value), encoding="utf-8")


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / audit.STATE
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("BSL_AUDIT_REFERENCE_", "GIT_"))}
        self.src = self.root / "Example/src"
        self.cfg = json.loads((TOOL / "config.example.json").read_text(encoding="utf-8"))
        self.cfg["references"] = [{"source": "project", "coverage": "full", "files": ["api.md"]}]
        write(self.state / "config.json", self.cfg)
        self.registry = json.loads((TOOL / "decisions.example.json").read_text(encoding="utf-8"))
        write(self.state / "decisions.json", self.registry)
        self.common = self.src / "CommonModules/Строки/Module.bsl"
        write(self.common, CODE)
        write(self.common.with_name("Строки.mdo"), "<CommonModule><server>true</server></CommonModule>")
        write(self.root / "api.md", DOC)
        self.other = self.src / "DataProcessors/Импорт/ObjectModule.bsl"
        write(self.other, CODE.replace("ОчиститьКод", "Подготовить"))

    def cli(self, *args, error=False, code=None):
        p = subprocess.run([sys.executable, "-B", str(TOOL / "bsl-audit.py"), "--root", str(self.root),
                            *args], text=True, capture_output=True, env=self.env)
        self.assertEqual(p.returncode, code if code is not None else 2 if error else 0, p.stderr)
        if error:
            self.assertNotIn("Traceback", p.stderr)
            return p.stderr
        return p.stdout.strip()

    def scan(self, *args):
        path = Path(self.cli(*args))
        self.assertTrue((path / "audit.json").is_file())
        self.addCleanup(shutil.rmtree, path)
        return path, json.loads((path / "audit.json").read_text(encoding="utf-8"))

    def test_decisions_and_sync(self):
        self.registry["decisions"].append({
            "id": "S-1", "kind": "synchronized", "reason": "Автономные поставки", "basis": "Архитектура",
            "members": ["project:CommonModule.Строки.ОчиститьКод",
                        "project:DataProcessors/Импорт/ObjectModule.Подготовить"]})
        write(self.state / "decisions.json", self.registry)
        _, r = self.scan()
        self.assertFalse(r["alerts"])
        self.assertEqual(len(r["known"]), 1)
        self.assertNotIn("exact", [c["kind"] for c in r["candidates"]])
        write(self.src / "DataProcessors/Обмен/ObjectModule.bsl", CODE.replace("Код", "Артикул"))
        path, r = self.scan("full")
        candidate, = [c for c in r["candidates"] if c["kind"] == "normalized"]
        self.assertEqual(candidate["new_members"], ["project:DataProcessors/Обмен/ObjectModule.ОчиститьАртикул"])
        self.assertIn("Обмен/ObjectModule.bsl:3", (path / "review.md").read_text(encoding="utf-8"))
        write(self.other, CODE.replace("ОчиститьКод", "Подготовить").replace("ВРег", "НРег"))
        _, r = self.scan()
        self.assertIn("body", r["alerts"][0]["differences"])

    def test_references(self):
        write(self.root / "api.md", DOC.replace("Знач Код, Регистр = Истина", "Знач Строка"))
        write(self.other, "Функция КодПоставки(Код)\nВозврат ВРег(СокрЛП(Код));\nКонецФункции")
        write(self.root / "Base/src/CommonModules/Помощь/Module.bsl", CODE)
        write(self.root / "Base/src/Объект/Module.bsl", CODE)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        path, r = self.scan()
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        self.assertEqual({x["kind"] for x in r["references"]}, {"arity", "parameter"})
        self.assertFalse(r["run"]["missing"])
        self.assertNotIn("family", [c["kind"] for c in r["candidates"]])
        self.assertEqual(len((path / "methods.jsonl").read_text(encoding="utf-8").splitlines()), 3)
        self.assertIn("api.md:1", (path / "review.md").read_text(encoding="utf-8"))

    def test_refs_fast_mode(self):
        write(self.root / "api.md", DOC.replace("Знач Код, Регистр = Истина", "Знач Строка"))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        out = self.cli("refs")
        self.assertIn("[arity]", out)
        self.assertIn("api.md:1", out)
        self.assertIn("Источник host недоступен", out)
        self.cli("refs", "--strict", code=1)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        write(self.root / "api.md", DOC)
        self.assertIn("замечаний 0", self.cli("refs", "--strict"))
        self.cfg["references"] = []
        write(self.state / "config.json", self.cfg)
        self.assertIn("references", self.cli("refs", error=True))

    def test_behavior_checks(self):
        self.cfg["sources"].append({"id": "tests", "role": "tests", "root": "Tests/src"})
        write(self.state / "config.json", self.cfg)
        write(self.root / "Tests/src/CommonModules/ТестСтроки/Module.bsl",
              "Процедура Очистка() Экспорт\nКонецПроцедуры\n")
        self.registry["behavior_checks"] = [{
            "id": "B-1", "reason": "Обработка поставляется автономно", "basis": "Решение владельца",
            "members": ["Строки.ОчиститьКод", "project:DataProcessors/Импорт/ObjectModule.Подготовить",
                        "tools/build/check.os ОчиститьКод"],
            "tests": ["ТестСтроки.Очистка"]}]
        write(self.state / "decisions.json", self.registry)
        path, r = self.scan()
        check, = r["behavior"]
        self.assertEqual(check["status"], "ok")
        self.assertEqual(check["manual"], ["tools/build/check.os ОчиститьКод"])
        self.assertNotIn("tests:", (path / "methods.jsonl").read_text(encoding="utf-8"))
        self.assertIn("B-1: адреса на месте", (path / "review.md").read_text(encoding="utf-8"))
        self.registry["behavior_checks"][0]["tests"].append("ТестСтроки.Пропал")
        write(self.state / "decisions.json", self.registry)
        _, r = self.scan()
        self.assertEqual(r["behavior"][0]["status"], "broken")
        self.assertIn("ТестСтроки.Пропал не найден", r["behavior"][0]["problems"][0])
        self.registry["behavior_checks"][0]["tests"] = []
        write(self.state / "decisions.json", self.registry)
        self.assertIn("behavior_checks", self.cli(error=True))

    def test_obsolete_settings(self):
        self.cfg.update(every=2, families={"Строки": ["строк"]})
        write(self.state / "config.json", self.cfg)
        path, r = self.scan()
        self.assertEqual(r["run"]["obsolete"], ["every", "families"])
        self.assertIn("Устаревшие параметры", (path / "review.md").read_text(encoding="utf-8"))
        self.assertIn("Устаревшие параметры", self.cli("refs"))

    def test_group_pages(self):
        self.cfg["min_lines"] = 3
        write(self.state / "config.json", self.cfg)
        path, r = self.scan()
        n = next(i for i, c in enumerate(r["candidates"], 1) if c["kind"] == "exact")
        page = json.loads(self.cli("show", path, str(n), "--offset", "1", "--limit", "1"))
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["methods"]), 1)
        self.assertNotIn("hashes", page["methods"][0])
        self.cli("show", path, "0", error=True)

    def test_history_and_finish(self):
        write(self.state / "history.json", {"schema": 1, "releases": ["R1"], "runs": []})
        path, r = self.scan("scan")
        self.assertEqual(r["run"]["missing"], ["host"])
        self.cli("finish", path, error=True)
        self.assertEqual(audit.load_history(self.state)["runs"], [])
        write(path / "report.md", "# Сверка\nПроверены две реализации. Хост недоступен.")
        result = Path(self.cli("finish", path))
        self.assertTrue(result.is_file())
        self.cli("finish", path, error=True)
        hist = audit.load_history(self.state)
        self.assertEqual(hist["releases"], ["R1"])
        self.assertEqual(len(hist["runs"]), 1)
        self.assertNotIn("sources", hist["runs"][0])
        self.cli("after-release", "R2", error=True)

    @unittest.skipUnless(shutil.which("git"), "Нужен локальный Git")
    def test_priority_and_dirty(self):
        # Только временный репозиторий с искусственным набором. Без удалённых адресов.
        def git(*args):
            subprocess.run(["git", "-c", "core.hooksPath=" + str(self.root / "nohooks"),
                            "-c", "commit.gpgsign=false", *args], cwd=self.root, check=True, env=self.env,
                           capture_output=True)
        self.cfg["min_lines"] = 3
        write(self.state / "config.json", self.cfg)
        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Пример")
        path, result = self.scan()
        self.assertFalse(result["run"]["dirty"])
        self.assertIsNone(result["run"]["baseline"])
        write(path / "report.md", "Сверили общие модули.")
        self.cli("finish", path)
        # Комментарий не входит в отпечаток тела: группа та же, модуль отмечен изменённым.
        write(self.other, CODE.replace("ОчиститьКод", "Подготовить").replace("// Удаляет", "// Чистит"))
        _, updated = self.scan()
        self.assertEqual(updated["run"]["baseline"], result["run"]["revision"])
        exact, = [c for c in updated["candidates"] if c["kind"] == "exact"]
        self.assertEqual(exact["changed"], ["project:DataProcessors/Импорт/ObjectModule.Подготовить"])
        _, full = self.scan("full")
        self.assertIsNone(full["run"]["baseline"])

    def test_host_scope(self):
        with tempfile.TemporaryDirectory() as external:
            path = Path(external).resolve()
            self.cfg["sources"][1]["root"] = str(path)
            write(self.state / "config.json", self.cfg)
            self.cli(error=True)
            self.env["BSL_AUDIT_REFERENCE_HOST"] = str(path)
            write(path / "CommonModules/Пример/Module.bsl", CODE)
            write(path / "CommonModules/Служебный/Module.bsl",
                  CODE.replace("ПрограммныйИнтерфейс", "СлужебныйПрограммныйИнтерфейс"))
            write(path / "CommonModules/Неполный/Module.bsl",
                  CODE.replace(" Экспорт", "") + "Процедура Тест()\nА = ;\nКонецПроцедуры")
            w, data = self.scan()
            items = [json.loads(row) for row in (w / "methods.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([m["module"] for m in items if m["source"] == "host"],
                             ["host:CommonModule.Пример"])
            self.assertTrue(any(m["status"] == "partial" for m in data["modules"]))

    def test_report_is_not_mechanical_output(self):
        directory, _ = self.scan()
        write(directory / "report.md", (directory / "review.md").read_text(encoding="utf-8") + "\n")
        self.cli("finish", directory, error=True)
        self.assertFalse((self.state / "history.json").exists())

    def test_incomplete_history_is_not_a_completed_release(self):
        write(self.state / "history.json", {"schema": 1, "runs": [{"release": "R2"}]})
        self.assertIn("завершённого аудита", self.cli("scan", error=True))

    def test_whitespace_and_nested_roots(self):
        self.cfg["sources"][1]["root"] = "Example/src/DataProcessors"
        for _ in range(2):
            write(self.state / "config.json", self.cfg)
            self.assertIn("пересекаются", self.cli(error=True))
            self.cfg["sources"].reverse()

    def test_reject_modified_archive(self):
        archive = self.root / "archive.tar.gz"
        archive.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            audit.grammar.build(archive)

    def test_refuse_wrong_schema(self):
        self.registry["normalization"] = 42
        write(self.state / "decisions.json", self.registry)
        self.assertIn("отпечатков", self.cli("scan", error=True))
        self.assertFalse((self.state / "history.json").exists())


if __name__ == "__main__":
    unittest.main()
