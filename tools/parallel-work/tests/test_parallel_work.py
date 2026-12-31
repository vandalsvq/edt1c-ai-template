#!/usr/bin/env python3
"""Регрессионные тесты инструмента tools/parallel-work/parallel-work.py."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "parallel-work.py"
_SPEC = importlib.util.spec_from_file_location("parallel_work_mod", SCRIPT)
assert _SPEC and _SPEC.loader
PW_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(PW_MOD)


def run_cmd(cmd: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def run_pw(cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return run_cmd([sys.executable, str(SCRIPT), *args], cwd=cwd, check=check)


class ParallelWorkTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.origin = self.root / "origin.git"
        self.repo = self.root / "repo"

        run_cmd(["git", "init", "--bare", str(self.origin)], cwd=self.root)
        run_cmd(["git", "init", str(self.repo)], cwd=self.root)
        run_cmd(["git", "config", "user.name", "Test User"], cwd=self.repo)
        run_cmd(["git", "config", "user.email", "test@example.com"], cwd=self.repo)
        run_cmd(["git", "remote", "add", "origin", str(self.origin)], cwd=self.repo)
        run_cmd(["git", "checkout", "-b", "develop"], cwd=self.repo)

        (self.repo / "Proj/src/Configuration").mkdir(parents=True)
        (self.repo / "Proj/src/CommonModules/prj_A").mkdir(parents=True)
        (self.repo / "Proj/src/CommonModules/prj_B").mkdir(parents=True)
        (self.repo / "Proj/src/CommonModules/prj_C").mkdir(parents=True)
        (self.repo / "Proj/src/Subsystems/prj_Sub").mkdir(parents=True)
        (self.repo / ".claude/skills/stage").mkdir(parents=True)

        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        (self.repo / ".claude/skills/stage/SKILL.md").write_text("# stage\n", encoding="utf-8")
        (self.repo / "Proj/src/Configuration/Configuration.mdo").write_text(
            "<version>1.0.0.0</version>\n", encoding="utf-8"
        )
        (self.repo / "Proj/src/CommonModules/prj_A/Module.bsl").write_text(
            "// Модуль A\n", encoding="utf-8"
        )
        (self.repo / "Proj/src/CommonModules/prj_B/Module.bsl").write_text(
            "// Модуль B\n", encoding="utf-8"
        )
        (self.repo / "Proj/src/CommonModules/prj_C/Module.bsl").write_text(
            "// Модуль C\n", encoding="utf-8"
        )
        (self.repo / "Proj/src/Subsystems/prj_Sub/prj_Sub.mdo").write_text(
            "<Subsystem/>\n", encoding="utf-8"
        )
        run_cmd(["git", "add", "."], cwd=self.repo)
        run_cmd(["git", "commit", "-m", "initial"], cwd=self.repo)
        run_cmd(["git", "push", "-u", "origin", "develop"], cwd=self.repo)

        # Основная ветка feature/prj-100 с коммитом в prj_A
        run_cmd(["git", "checkout", "-b", "feature/prj-100"], cwd=self.repo)
        (self.repo / "Proj/src/CommonModules/prj_A/Module.bsl").write_text(
            "// Модуль A изменен в prj-100\n", encoding="utf-8"
        )
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_A/Module.bsl"], cwd=self.repo)
        run_cmd(["git", "commit", "-m", "prj-100 правка A"], cwd=self.repo)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_init_conflicts_missing_base_and_existing_branch_divergence(self) -> None:
        # Несуществующая базовая ветка при check должна давать ошибку (код 2), а не ложный 0
        bad_base = run_pw(self.repo, "check", "prj-200", "Proj/src/CommonModules/prj_B/Module.bsl", "--base", "no-such-branch")
        self.assertEqual(bad_base.returncode, 2)

        res = run_pw(self.repo, "init", "prj-200", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-200"
        self.assertTrue(wt.is_dir())
        self.assertIn("wt-prj-200", res.stdout)

        # 1. Коммит основной ветки
        chk_a = run_pw(self.repo, "check", "prj-200", "Proj/src/CommonModules/prj_A/Module.bsl")
        self.assertEqual(chk_a.returncode, 1)
        self.assertIn("коммитами основной ветки", chk_a.stdout)

        # 2. Общие метаданные (включая разный регистр)
        for shared_path in (
            "Proj/src/Configuration/Configuration.mdo",
            "Proj/src/Configuration/configuration.mdo",
            "Proj/src/Subsystems/prj_Sub/prj_Sub.mdo",
        ):
            chk_s = run_pw(self.repo, "check", "prj-200", shared_path)
            self.assertEqual(chk_s.returncode, 1, shared_path)
            self.assertIn("Общие файлы метаданных", chk_s.stdout)

        # 3. Незакоммиченная правка
        dirty_file = self.repo / "docs/note.md"
        dirty_file.parent.mkdir(parents=True, exist_ok=True)
        dirty_file.write_text("draft\n", encoding="utf-8")
        chk_dirty = run_pw(self.repo, "check", "prj-200", "docs/note.md")
        self.assertEqual(chk_dirty.returncode, 1)

        # 4. Чистый файл + пересечение по чужому манифесту
        run_pw(self.repo, "track", "prj-200", "Proj/src/CommonModules/prj_B/Module.bsl", check=True)
        run_pw(self.repo, "init", "prj-300", "--base", "develop", "--mode", "edt", check=True)
        chk_other = run_pw(self.repo, "check", "prj-300", "Proj/src/CommonModules/prj_B/Module.bsl")
        self.assertEqual(chk_other.returncode, 1)
        self.assertIn("prj-200", chk_other.stdout)

        # Переиспользование существующей ветки показывает расхождение ahead/behind
        run_cmd(["git", "branch", "feature/prj-existing", "feature/prj-100"], cwd=self.repo)
        res_ex = run_pw(self.repo, "init", "prj-existing", "--base", "develop", "--mode", "isolated", check=True)
        self.assertIn("ahead 1, behind 0", res_ex.stdout)

    def test_hidden_paths_case_parent_escape_and_symlinks(self) -> None:
        run_pw(self.repo, "init", "prj-210", "--base", "develop", "--mode", "edt", check=True)

        # Незакоммиченная правка в скрытом каталоге .claude/ и в README.md
        (self.repo / ".claude/skills/stage/SKILL.md").write_text("# changed\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# changed\n", encoding="utf-8")

        # Ведущая точка .claude не должна обрезаться
        chk_hidden = run_pw(self.repo, "check", "prj-210", ".claude/skills/stage/SKILL.md")
        self.assertEqual(chk_hidden.returncode, 1)
        self.assertIn(".claude/skills/stage/SKILL.md", chk_hidden.stdout)

        # Регистр readme.md должен ловить конфликт с README.md
        chk_case = run_pw(self.repo, "check", "prj-210", "readme.md")
        self.assertEqual(chk_case.returncode, 1)
        self.assertIn("README.md", chk_case.stdout)

        # Выход за пределы репозитория ../README.md должен давать ошибку (код 2)
        chk_escape = run_pw(self.repo, "check", "prj-210", "../README.md")
        self.assertEqual(chk_escape.returncode, 2)

        # Симлинк наружу должен блокироваться
        outside = self.root / "secret.txt"
        outside.write_text("secret\n", encoding="utf-8")
        link_path = self.repo / "Proj/src/CommonModules/prj_B/link.bsl"
        try:
            os.symlink(outside, link_path)
        except OSError:
            self.skipTest("Симлинки недоступны в этой среде")
        chk_link = run_pw(self.repo, "track", "prj-210", "Proj/src/CommonModules/prj_B/link.bsl")
        self.assertEqual(chk_link.returncode, 2)

    def test_rename_conflict_detected_on_both_old_and_new_names(self) -> None:
        # Основная ветка переименовывает prj_C -> prj_C_renamed
        (self.repo / "Proj/src/CommonModules/prj_C_renamed").mkdir(parents=True)
        run_cmd(
            [
                "git", "mv",
                "Proj/src/CommonModules/prj_C/Module.bsl",
                "Proj/src/CommonModules/prj_C_renamed/Module.bsl",
            ],
            cwd=self.repo,
        )
        run_cmd(["git", "commit", "-m", "prj-100 rename C"], cwd=self.repo)

        run_pw(self.repo, "init", "prj-211", "--base", "develop", "--mode", "edt", check=True)
        chk_old = run_pw(self.repo, "check", "prj-211", "Proj/src/CommonModules/prj_C/Module.bsl")
        chk_new = run_pw(self.repo, "check", "prj-211", "Proj/src/CommonModules/prj_C_renamed/Module.bsl")
        self.assertEqual(chk_old.returncode, 1)
        self.assertEqual(chk_new.returncode, 1)

    def test_sync_protects_worktree_edits_stale_base_and_deletion(self) -> None:
        # Сдвигаем origin/develop вперёд по prj_C (основная ветка feature/prj-100 отстала!)
        wt_dev = self.root / "wt-dev-advance"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        (wt_dev / "Proj/src/CommonModules/prj_C/Module.bsl").write_text(
            "// Модуль C свежий из develop\n", encoding="utf-8"
        )
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_C/Module.bsl"], cwd=wt_dev)
        run_cmd(["git", "commit", "-m", "fresh develop change in C"], cwd=wt_dev)
        run_cmd(["git", "push", "origin", "develop"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

        run_pw(self.repo, "init", "prj-212", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-212"

        # 1. Защита от отставания основной ветки по prj_C: sync не должен затереть свежий develop!
        run_pw(self.repo, "track", "prj-212", "Proj/src/CommonModules/prj_C/Module.bsl", check=True)
        (self.repo / "Proj/src/CommonModules/prj_C/Module.bsl").write_text(
            "// Старая база + правка\n", encoding="utf-8"
        )
        syn_stale = run_pw(self.repo, "sync", "prj-212")
        self.assertEqual(syn_stale.returncode, 1)
        self.assertIn("отстала", syn_stale.stdout)
        self.assertEqual(
            (wt / "Proj/src/CommonModules/prj_C/Module.bsl").read_text(encoding="utf-8"),
            "// Модуль C свежий из develop\n",
        )

        # Восстановление после отставания (Б1): откатываем черновик в основном каталоге,
        # подтягиваем develop в основную ветку, вносим правку поверх свежей базы -> sync проходит!
        run_cmd(["git", "restore", "--worktree", "Proj/src/CommonModules/prj_C/Module.bsl"], cwd=self.repo)
        run_cmd(["git", "merge", "develop", "-m", "Sync develop into prj-100"], cwd=self.repo)
        (self.repo / "Proj/src/CommonModules/prj_C/Module.bsl").write_text(
            "// Модуль C свежий из develop + правка prj-212\n", encoding="utf-8"
        )
        run_pw(self.repo, "sync", "prj-212", check=True)
        self.assertEqual(
            (wt / "Proj/src/CommonModules/prj_C/Module.bsl").read_text(encoding="utf-8"),
            "// Модуль C свежий из develop + правка prj-212\n",
        )
        # Повторный sync после круга правок работает без конфликтов
        (self.repo / "Proj/src/CommonModules/prj_C/Module.bsl").write_text(
            "// Модуль C после круга правок\n", encoding="utf-8"
        )
        run_pw(self.repo, "sync", "prj-212", check=True)
        self.assertEqual(
            (wt / "Proj/src/CommonModules/prj_C/Module.bsl").read_text(encoding="utf-8"),
            "// Модуль C после круга правок\n",
        )
        run_pw(self.repo, "untrack", "prj-212", "Proj/src/CommonModules/prj_C/Module.bsl", check=True)

        # 2. Защита от независимой правки в worktree (рабочее дерево и индекс)
        run_pw(self.repo, "track", "prj-212", "Proj/src/CommonModules/prj_B/Module.bsl", check=True)
        (self.repo / "Proj/src/CommonModules/prj_B/Module.bsl").write_text("// Версия 1\n", encoding="utf-8")
        run_pw(self.repo, "sync", "prj-212", check=True)

        # Кто-то поправил файл напрямую в worktree
        (wt / "Proj/src/CommonModules/prj_B/Module.bsl").write_text("// Ручная правка в worktree\n", encoding="utf-8")
        (self.repo / "Proj/src/CommonModules/prj_B/Module.bsl").write_text("// Версия 2\n", encoding="utf-8")
        syn_overwrite = run_pw(self.repo, "sync", "prj-212")
        self.assertEqual(syn_overwrite.returncode, 1)
        self.assertIn("изменён независимо", syn_overwrite.stdout)
        self.assertEqual(
            (wt / "Proj/src/CommonModules/prj_B/Module.bsl").read_text(encoding="utf-8"),
            "// Ручная правка в worktree\n",
        )

        # Если правку в worktree откатили к last_synced и удалили файл в main_repo -> sync удалит в worktree
        (wt / "Proj/src/CommonModules/prj_B/Module.bsl").write_text("// Версия 1\n", encoding="utf-8")
        (self.repo / "Proj/src/CommonModules/prj_B/Module.bsl").unlink()
        run_pw(self.repo, "sync", "prj-212", check=True)
        self.assertFalse((wt / "Proj/src/CommonModules/prj_B/Module.bsl").exists())

    def test_concurrent_track_is_atomic(self) -> None:
        run_pw(self.repo, "init", "prj-c1", "--base", "develop", "--mode", "edt", check=True)
        run_pw(self.repo, "init", "prj-c2", "--base", "develop", "--mode", "edt", check=True)

        def call_track(task_id: str) -> int:
            return run_pw(
                self.repo,
                "track",
                task_id,
                "Proj/src/CommonModules/prj_B/Module.bsl",
            ).returncode

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(call_track, ["prj-c1", "prj-c2"]))

        self.assertEqual(codes, [0, 1])
        st = json.loads(run_pw(self.repo, "status", "--json", check=True).stdout)
        owners = [t["task"] for t in st["tasks"] if t["files_count"] == 1]
        self.assertEqual(len(owners), 1)

    def test_full_cycle_index_protection_commit_proof_and_idempotent_rollback(self) -> None:
        run_pw(self.repo, "init", "prj-200", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-200"

        # Незакоммиченная правка основной задачи prj-100 должна сохраниться
        a_file = self.repo / "Proj/src/CommonModules/prj_A/Module.bsl"
        a_file.write_text("// Модуль A правка в работе\n", encoding="utf-8")

        b_file = self.repo / "Proj/src/CommonModules/prj_B/Module.bsl"
        new_file = self.repo / "Proj/src/CommonModules/prj_B/Extra.bsl"
        run_pw(
            self.repo,
            "track",
            "prj-200",
            "Proj/src/CommonModules/prj_B/Module.bsl",
            "Proj/src/CommonModules/prj_B/Extra.bsl",
            check=True,
        )
        b_file.write_text("// Модуль B из prj-200\n", encoding="utf-8")
        new_file.write_text("// Новый файл prj-200\n", encoding="utf-8")

        run_pw(self.repo, "sync", "prj-200", check=True)
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_B/Module.bsl", "Proj/src/CommonModules/prj_B/Extra.bsl"], cwd=wt)
        run_cmd(["git", "commit", "-m", "prj-200 изменения B"], cwd=wt)
        feature_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=wt).stdout.strip()

        # Откат до слияния заблокирован (в том числе попытка подсунуть --commit с SHA develop!)
        develop_sha = run_cmd(["git", "rev-parse", "develop"], cwd=self.repo).stdout.strip()
        self.assertEqual(run_pw(self.repo, "rollback", "prj-200", "--target", "develop").returncode, 1)
        self.assertEqual(
            run_pw(self.repo, "rollback", "prj-200", "--target", "develop", "--commit", develop_sha).returncode,
            1,
        )

        # Зафиксируем финальный SHA перед мержем (record-commit) для теста восстановления после удаления ветки
        run_pw(self.repo, "record-commit", "prj-200", check=True)

        # Мерж feature/prj-200 в develop во временном worktree
        wt_dev = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-200", "-m", "Merge feature/prj-200"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

        # Защита индекса основного каталога: если файл манифеста в git add, rollback должен остановиться
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_B/Module.bsl"], cwd=self.repo)
        rb_staged = run_pw(self.repo, "rollback", "prj-200", "--target", "develop")
        self.assertEqual(rb_staged.returncode, 1)
        self.assertIn("индексе", rb_staged.stdout)
        run_cmd(["git", "restore", "--staged", "Proj/src/CommonModules/prj_B/Module.bsl"], cwd=self.repo)

        # Имитируем удаление ветки до отката: поддельный --commit develop_sha отклонён, а верный feature_sha проходит
        run_cmd(["git", "worktree", "remove", str(wt)], cwd=self.repo)
        run_cmd(["git", "branch", "-D", "feature/prj-200"], cwd=self.repo)
        self.assertEqual(
            run_pw(self.repo, "rollback", "prj-200", "--target", "develop", "--commit", develop_sha).returncode,
            1,
        )

        # Успешный rollback с сохранённым final_commit и проверкой --commit
        run_pw(self.repo, "rollback", "prj-200", "--target", "develop", "--commit", feature_sha, check=True)
        self.assertEqual(b_file.read_text(encoding="utf-8"), "// Модуль B\n")
        self.assertFalse(new_file.exists())
        self.assertEqual(a_file.read_text(encoding="utf-8"), "// Модуль A правка в работе\n")

        # Подтягиваем develop в feature/prj-100
        run_cmd(["git", "merge", "develop", "-m", "Merge develop into prj-100"], cwd=self.repo)
        self.assertTrue(new_file.exists())
        self.assertEqual(b_file.read_text(encoding="utf-8"), "// Модуль B из prj-200\n")

        # Повторный rollback (идемпотентность): не удаляет Extra.bsl, который уже в HEAD!
        rb_again = run_pw(self.repo, "rollback", "prj-200", "--target", "develop", "--commit", feature_sha)
        self.assertEqual(rb_again.returncode, 0)
        self.assertIn("уже выполнен", rb_again.stdout)
        self.assertTrue(new_file.exists())
        self.assertEqual(b_file.read_text(encoding="utf-8"), "// Модуль B из prj-200\n")

        run_pw(self.repo, "cleanup", "prj-200", check=True)

    def test_crlf_autocrlf_sync_and_rollback(self) -> None:
        run_cmd(["git", "config", "core.autocrlf", "true"], cwd=self.repo)
        run_pw(self.repo, "init", "prj-crlf", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-crlf"
        run_cmd(["git", "config", "core.autocrlf", "true"], cwd=wt)

        b_file = self.repo / "Proj/src/CommonModules/prj_B/Module.bsl"
        run_pw(self.repo, "track", "prj-crlf", "Proj/src/CommonModules/prj_B/Module.bsl", check=True)
        b_file.write_bytes(b"// Line 1\r\n// Line 2\r\n")

        run_pw(self.repo, "sync", "prj-crlf", check=True)
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_B/Module.bsl"], cwd=wt)
        run_cmd(["git", "commit", "-m", "prj-crlf change"], cwd=wt)

        wt_dev = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-crlf", "-m", "Merge prj-crlf"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

        # Несмотря на CRLF на диске и LF в Git blob, rollback должен пройти чисто
        run_pw(self.repo, "rollback", "prj-crlf", "--target", "develop", check=True)
        run_pw(self.repo, "cleanup", "prj-crlf", "--remove-worktree", check=True)

    def test_main_closes_before_parallel_then_parallel_merges_on_develop(self) -> None:
        run_pw(self.repo, "init", "prj-250", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-250"

        b_file = self.repo / "Proj/src/CommonModules/prj_B/Module.bsl"
        run_pw(self.repo, "track", "prj-250", "Proj/src/CommonModules/prj_B/Module.bsl", check=True)
        b_file.write_text("// Правка B\n", encoding="utf-8")

        # Основная задача A (feature/prj-100) закрывается раньше: мерж во временном worktree,
        # затем основной каталог переключается на develop (незакоммиченный B не пересекается с A)
        wt_dev = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-100", "-m", "Merge A"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)
        run_cmd(["git", "switch", "develop"], cwd=self.repo)
        run_cmd(["git", "branch", "-d", "feature/prj-100"], cwd=self.repo)

        # Теперь закрывается B: sync + commit в wt-prj-250
        run_pw(self.repo, "sync", "prj-250", check=True)
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_B/Module.bsl"], cwd=wt)
        run_cmd(["git", "commit", "-m", "prj-250 finish"], cwd=wt)

        # Так как основной каталог уже на develop: rollback --target feature/prj-250,
        # затем merge feature/prj-250 прямо в develop, затем cleanup и удаление ветки
        run_pw(self.repo, "rollback", "prj-250", "--target", "feature/prj-250", check=True)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-250", "-m", "Merge B"], cwd=self.repo)
        self.assertEqual(b_file.read_text(encoding="utf-8"), "// Правка B\n")

        run_pw(self.repo, "cleanup", "prj-250", "--remove-worktree", check=True)
        run_cmd(["git", "branch", "-d", "feature/prj-250"], cwd=self.repo)

    def test_ib_lock_token_ownership(self) -> None:
        self.assertEqual(run_pw(self.repo, "lock", "status").returncode, 0)

        acq = run_pw(self.repo, "lock", "acquire", "--task", "prj-200", "--operation", "yaxunit", "--json")
        self.assertEqual(acq.returncode, 0)
        token = json.loads(acq.stdout)["token"]
        self.assertTrue(len(token) >= 16)

        # Повторный захват отклонён и НЕ раскрывает секретный токен в JSON (Б7)
        acq_fail = run_pw(self.repo, "lock", "acquire", "--task", "prj-100", "--json")
        self.assertEqual(acq_fail.returncode, 1)
        self.assertNotIn("token", json.loads(acq_fail.stdout).get("owner", {}))

        st_lock = run_pw(self.repo, "lock", "status", "--json")
        self.assertEqual(st_lock.returncode, 1)
        self.assertNotIn("token", json.loads(st_lock.stdout).get("owner", {}))

        st_all = run_pw(self.repo, "status", "--json", check=True)
        self.assertNotIn("token", json.loads(st_all.stdout).get("ib_lock", {}))

        # Снятие без токена отклонено (даже без --task!)
        self.assertEqual(run_pw(self.repo, "lock", "release").returncode, 1)
        self.assertEqual(run_pw(self.repo, "lock", "release", "--task", "prj-200").returncode, 1)

        # Снятие с неверным токеном или чужой задачей отклонено
        self.assertEqual(run_pw(self.repo, "lock", "release", "--token", "wrong").returncode, 1)
        self.assertEqual(run_pw(self.repo, "lock", "release", "--task", "prj-100", "--token", token).returncode, 1)

        # Снятие с верным токеном успешно
        self.assertEqual(run_pw(self.repo, "lock", "release", "--task", "prj-200", "--token", token).returncode, 0)
        self.assertEqual(run_pw(self.repo, "lock", "status").returncode, 0)

        # --force снимает осиротевшую блокировку
        run_pw(self.repo, "lock", "acquire", "--task", "prj-orphan", check=True)
        self.assertEqual(run_pw(self.repo, "lock", "release", "--force").returncode, 0)

    def test_corrupted_manifest_and_isolated_mode(self) -> None:
        run_pw(self.repo, "init", "prj-iso", "--base", "develop", "--mode", "isolated", check=True)
        self.assertEqual(run_pw(self.repo, "track", "prj-iso", "Proj/src/CommonModules/prj_B/Module.bsl").returncode, 2)
        self.assertEqual(run_pw(self.repo, "sync", "prj-iso").returncode, 2)
        run_pw(self.repo, "cleanup", "prj-iso", "--remove-worktree", check=True)

        # Невалидный манифест должен возвращать код 2 без traceback
        bad_file = self.repo / ".git/parallel-work/broken.json"
        bad_file.parent.mkdir(parents=True, exist_ok=True)
        bad_file.write_text('{"version": 2, "task": "broken"}\n', encoding="utf-8")
        res = run_pw(self.repo, "status")
        self.assertEqual(res.returncode, 2)
        self.assertNotIn("Traceback", res.stderr)
        bad_file.unlink()

        # Небезопасные и неканонические пути в манифесте + несовпадение task с именем файла (Б4, Б5)
        bad_paths = (
            ".git/config",
            "a/.git/config",
            "./README.md",
            "docs//a.md",
            "C:/outside/file",
            "docs/D:/outside",
        )
        for idx, bp in enumerate(bad_paths):
            mfile = self.repo / f".git/parallel-work/bad-{idx}.json"
            mfile.write_text(
                json.dumps({
                    "version": 2,
                    "task": f"bad-{idx}",
                    "mode": "edt",
                    "branch": f"feature/bad-{idx}",
                    "base_branch": "develop",
                    "main_repo": str(self.repo),
                    "worktree": str(self.root / f"wt-bad-{idx}"),
                    "files": [{"path": bp, "originally_in_head": True, "base_head_blob": None, "last_synced_blob": None}],
                }),
                encoding="utf-8",
            )
            self.assertEqual(run_pw(self.repo, "status").returncode, 2, bp)
            mfile.unlink()

        mismatch = self.repo / ".git/parallel-work/file-a.json"
        mismatch.write_text(
            json.dumps({
                "version": 2,
                "task": "file-b",
                "mode": "edt",
                "branch": "feature/file-b",
                "base_branch": "develop",
                "main_repo": str(self.repo),
                "worktree": str(self.root / "wt-file-b"),
                "files": [],
            }),
            encoding="utf-8",
        )
        self.assertEqual(run_pw(self.repo, "status").returncode, 2)
        mismatch.unlink()

    def test_cleanup_refuses_to_remove_foreign_worktree_and_sync_preserves_exec_mode(self) -> None:
        # Б4: cleanup не должен удалять worktree другой задачи, если путь в манифесте указывает на чужую ветку
        run_pw(self.repo, "init", "prj-a", "--base", "develop", "--mode", "isolated", check=True)
        run_pw(self.repo, "init", "prj-b", "--base", "develop", "--mode", "isolated", check=True)
        wt_a = self.root / "wt-prj-a"
        mb_path = self.repo / ".git/parallel-work/prj-b.json"
        mb = json.loads(mb_path.read_text(encoding="utf-8"))
        mb["worktree"] = str(wt_a)
        mb_path.write_text(json.dumps(mb), encoding="utf-8")

        res_clean = run_pw(self.repo, "cleanup", "prj-b", "--remove-worktree")
        self.assertEqual(res_clean.returncode, 2)
        self.assertTrue(wt_a.is_dir())

        # Б13 и Б14: sync сохраняет бит исполнения (0755) на POSIX, переносит смену прав
        # и блокирует независимый chmod в worktree
        if os.name != "nt":
            script_rel = "tools/run.sh"
            wt_dev = self.root / "wt-dev-exec"
            run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
            wt_script = wt_dev / script_rel
            wt_script.parent.mkdir(parents=True, exist_ok=True)
            wt_script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            os.chmod(wt_script, 0o755)
            run_cmd(["git", "add", script_rel], cwd=wt_dev)
            run_cmd(["git", "commit", "-m", "add script in develop"], cwd=wt_dev)
            run_cmd(["git", "push", "origin", "develop"], cwd=wt_dev)
            run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)
            run_cmd(["git", "merge", "develop", "-m", "merge script into prj-100"], cwd=self.repo)

            script_abs = self.repo / script_rel
            run_pw(self.repo, "init", "prj-exec", "--base", "develop", "--mode", "edt", check=True)
            wt_exec = self.root / "wt-prj-exec"
            run_pw(self.repo, "track", "prj-exec", script_rel, check=True)
            script_abs.write_text("#!/bin/sh\necho ok2\n", encoding="utf-8")
            os.chmod(script_abs, 0o755)
            run_pw(self.repo, "sync", "prj-exec", check=True)
            dst_mode = stat.S_IMODE((wt_exec / script_rel).stat().st_mode)
            self.assertTrue(dst_mode & stat.S_IXUSR, f"Ожидался бит исполнения, получено {oct(dst_mode)}")
            summary = run_cmd(["git", "diff", "--summary", script_rel], cwd=wt_exec).stdout
            self.assertNotIn("mode change", summary)

            # Н3: изменение только прав (0755 -> 0644) без смены содержимого должно переноситься
            os.chmod(script_abs, 0o644)
            res_chmod = run_pw(self.repo, "sync", "prj-exec", check=True)
            self.assertIn("Скопировано: 1", res_chmod.stdout)
            self.assertFalse(stat.S_IMODE((wt_exec / script_rel).stat().st_mode) & stat.S_IXUSR)

            # Б14: ручной chmod +x в worktree блокирует sync именно как независимую правку (без конфликта веток!)
            os.chmod(wt_exec / script_rel, 0o755)
            res_wt_chmod = run_pw(self.repo, "sync", "prj-exec")
            self.assertEqual(res_wt_chmod.returncode, 1)
            self.assertIn("изменён независимо", res_wt_chmod.stdout)
            self.assertTrue(stat.S_IMODE((wt_exec / script_rel).stat().st_mode) & stat.S_IXUSR)

    def test_empty_and_binary_owner_json_stay_locked_and_rollback_detects_chmod(self) -> None:
        # Б15: пустой {} и невалидный UTF-8 в owner.json всегда дают locked=True и код 1
        lock_dir = self.repo / ".git/parallel-work/ib.lock"
        lock_dir.mkdir(parents=True, exist_ok=True)
        for raw_bytes in (b"{}\n", b"\xff\xfe\x00broken"):
            (lock_dir / "owner.json").write_bytes(raw_bytes)
            st_json = run_pw(self.repo, "lock", "status", "--json")
            self.assertEqual(st_json.returncode, 1)
            parsed = json.loads(st_json.stdout)
            self.assertTrue(parsed["locked"])
            self.assertTrue(parsed["owner"].get("corrupted"))
            st_txt = run_pw(self.repo, "lock", "status")
            self.assertEqual(st_txt.returncode, 1)
            self.assertIn("занята", st_txt.stdout)
        run_pw(self.repo, "lock", "release", "--force", check=True)

        # Б14: rollback на POSIX замечает независимый chmod +x в основном каталоге
        if os.name != "nt":
            run_pw(self.repo, "init", "prj-rbm", "--base", "develop", "--mode", "edt", check=True)
            wt = self.root / "wt-prj-rbm"
            rel = "Proj/src/CommonModules/prj_B/Module.bsl"
            run_pw(self.repo, "track", "prj-rbm", rel, check=True)
            (self.repo / rel).write_text("// rbm\n", encoding="utf-8")
            run_pw(self.repo, "sync", "prj-rbm", check=True)
            run_cmd(["git", "add", rel], cwd=wt)
            run_cmd(["git", "commit", "-m", "rbm"], cwd=wt)
            wt_dev = self.root / "wt-develop"
            run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
            run_cmd(["git", "merge", "--no-ff", "feature/prj-rbm", "-m", "Merge rbm"], cwd=wt_dev)
            run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

            os.chmod(self.repo / rel, 0o755)
            rb_chmod = run_pw(self.repo, "rollback", "prj-rbm", "--target", "develop")
            self.assertEqual(rb_chmod.returncode, 1)
            os.chmod(self.repo / rel, 0o644)
            run_pw(self.repo, "rollback", "prj-rbm", "--target", "develop", check=True)
            run_pw(self.repo, "cleanup", "prj-rbm", "--remove-worktree", check=True)

    def test_partial_sync_and_partial_rollback_recover_cleanly(self) -> None:
        # Н5 и Н6: имитация прерывания на 2-м файле в sync и rollback -> повторный запуск проходит чисто
        run_pw(self.repo, "init", "prj-rec", "--base", "develop", "--mode", "edt", check=True)
        wt = self.root / "wt-prj-rec"
        f1 = "Proj/src/CommonModules/prj_B/Module.bsl"
        f2 = "Proj/src/CommonModules/prj_C/Module.bsl"
        run_pw(self.repo, "track", "prj-rec", f1, f2, check=True)
        (self.repo / f1).write_text("// rec1\n", encoding="utf-8")
        (self.repo / f2).write_text("// rec2\n", encoding="utf-8")

        orig_write = PW_MOD.atomic_write_bytes
        calls = {"n": 0}

        def fail_second_write(dst: Path, content: bytes, mode: int | None = None) -> None:
            calls["n"] += 1
            if dst.name == "Module.bsl" and "prj_C" in str(dst):
                raise PW_MOD.ParallelWorkError("simulated crash on second file", exit_code=1)
            orig_write(dst, content, mode=mode)

        try:
            PW_MOD.atomic_write_bytes = fail_second_write
            ns = PW_MOD.build_parser().parse_args(["sync", "prj-rec"])
            with self.assertRaises(PW_MOD.ParallelWorkError):
                PW_MOD.cmd_sync(ns, self.repo, self.repo / ".git")
        finally:
            PW_MOD.atomic_write_bytes = orig_write

        # Повторный штатный sync без --force продолжает с 2-го файла и проходит с кодом 0!
        run_pw(self.repo, "sync", "prj-rec", check=True)
        self.assertEqual((wt / f1).read_text(encoding="utf-8"), "// rec1\n")
        self.assertEqual((wt / f2).read_text(encoding="utf-8"), "// rec2\n")

        run_cmd(["git", "add", f1, f2], cwd=wt)
        run_cmd(["git", "commit", "-m", "rec both"], cwd=wt)
        wt_dev = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-rec", "-m", "Merge rec"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

        # Имитация сбоя на 2-м файле при rollback -> повторный rollback без --force чисто завершает 2-й файл!
        orig_git = PW_MOD.run_git

        def fail_second_restore(cwd: Path, *args: str, **kwargs: object):
            if "restore" in args and f2 in args:
                raise PW_MOD.ParallelWorkError("simulated restore failure", exit_code=1)
            return orig_git(cwd, *args, **kwargs)

        try:
            PW_MOD.run_git = fail_second_restore
            ns_rb = PW_MOD.build_parser().parse_args(["rollback", "prj-rec", "--target", "develop"])
            with self.assertRaises(PW_MOD.ParallelWorkError):
                PW_MOD.cmd_rollback(ns_rb, self.repo, self.repo / ".git")
        finally:
            PW_MOD.run_git = orig_git

        # 1-й файл уже восстановлен, повторный rollback восстанавливает 2-й без --force
        self.assertEqual((self.repo / f1).read_text(encoding="utf-8"), "// Модуль B\n")
        run_pw(self.repo, "rollback", "prj-rec", "--target", "develop", check=True)
        self.assertEqual((self.repo / f2).read_text(encoding="utf-8"), "// Модуль C\n")
        run_pw(self.repo, "cleanup", "prj-rec", "--remove-worktree", check=True)

    def test_corrupted_owner_json_never_leaks_token_and_case_ownership(self) -> None:
        # Б7: повреждённый owner.json не раскрывает сырой текст с токеном
        lock_dir = self.repo / ".git/parallel-work/ib.lock"
        lock_dir.mkdir(parents=True, exist_ok=True)
        secret_tok = "SUPER_SECRET_TOKEN_99999"
        (lock_dir / "owner.json").write_text(f'{{"token": "{secret_tok}", broken', encoding="utf-8")

        st_lock = run_pw(self.repo, "lock", "status", "--json")
        self.assertEqual(st_lock.returncode, 1)
        self.assertNotIn(secret_tok, st_lock.stdout)
        self.assertTrue(json.loads(st_lock.stdout)["owner"].get("corrupted"))

        st_all = run_pw(self.repo, "status", "--json", check=True)
        self.assertNotIn(secret_tok, st_all.stdout)
        run_pw(self.repo, "lock", "release", "--force", check=True)

        # Б3: владение Foo не должно скрывать чужую правку foo в collect_conflicts
        orig_status = PW_MOD.get_status_paths
        orig_branch = PW_MOD.get_branch_commit_paths
        orig_manifests = PW_MOD.load_all_manifests
        try:
            PW_MOD.get_status_paths = lambda _r: {"Foo": " M", "foo": " M"}
            PW_MOD.get_branch_commit_paths = lambda _r, _b: []
            PW_MOD.load_all_manifests = lambda _g, _m=None: []
            conflicts = PW_MOD.collect_conflicts(
                main_repo=self.repo,
                git_common_dir=self.repo / ".git",
                task="prj-x",
                base_branch="develop",
                target_paths=["foo"],
                own_exact={"Foo"},
            )
            self.assertEqual(len(conflicts["uncommitted_main"]), 1)
            self.assertEqual(conflicts["uncommitted_main"][0]["path"], "foo")
        finally:
            PW_MOD.get_status_paths = orig_status
            PW_MOD.get_branch_commit_paths = orig_branch
            PW_MOD.load_all_manifests = orig_manifests

    def test_base_refresh_updates_originally_in_head_and_isolated_close_route(self) -> None:
        # Б2: файл зарегистрирован до появления в HEAD, затем появился через merge develop ->
        # после sync originally_in_head должен стать True, и rollback корректно восстановит его!
        wt_dev = self.root / "wt-dev-newfile"
        run_cmd(["git", "worktree", "add", str(wt_dev), "develop"], cwd=self.repo)
        (wt_dev / "Proj/src/CommonModules/prj_B/NewFromDev.bsl").write_text("// From dev\n", encoding="utf-8")
        run_cmd(["git", "add", "Proj/src/CommonModules/prj_B/NewFromDev.bsl"], cwd=wt_dev)
        run_cmd(["git", "commit", "-m", "add NewFromDev in develop"], cwd=wt_dev)
        run_cmd(["git", "push", "origin", "develop"], cwd=wt_dev)
        run_cmd(["git", "worktree", "remove", str(wt_dev)], cwd=self.repo)

        run_pw(self.repo, "init", "prj-b2", "--base", "develop", "--mode", "edt", check=True)
        wt_b2 = self.root / "wt-prj-b2"
        rel = "Proj/src/CommonModules/prj_B/NewFromDev.bsl"
        # Регистрируем до подтягивания develop (originally_in_head == False)
        run_pw(self.repo, "track", "prj-b2", rel, check=True)
        # Подтягиваем develop в основную ветку -> файл появился в HEAD
        run_cmd(["git", "merge", "develop", "-m", "merge develop into A"], cwd=self.repo)
        (self.repo / rel).write_text("// From dev + prj-b2\n", encoding="utf-8")
        run_pw(self.repo, "sync", "prj-b2", check=True)

        # Проверяем, что originally_in_head обновился на True
        mdata = json.loads((self.repo / ".git/parallel-work/prj-b2.json").read_text(encoding="utf-8"))
        self.assertTrue(mdata["files"][0]["originally_in_head"])

        run_cmd(["git", "add", rel], cwd=wt_b2)
        run_cmd(["git", "commit", "-m", "prj-b2 edit"], cwd=wt_b2)
        wt_dev2 = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev2), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-b2", "-m", "Merge prj-b2"], cwd=wt_dev2)
        run_cmd(["git", "worktree", "remove", str(wt_dev2)], cwd=self.repo)

        # rollback должен восстановить файл к HEAD (// From dev), а не оставить изменённым!
        run_pw(self.repo, "rollback", "prj-b2", "--target", "develop", check=True)
        self.assertEqual((self.repo / rel).read_text(encoding="utf-8"), "// From dev\n")
        run_pw(self.repo, "cleanup", "prj-b2", "--remove-worktree", check=True)

        # Б9: полный маршрут закрытия isolated с удалением ветки из временного wt-develop
        run_pw(self.repo, "init", "prj-iso2", "--base", "develop", "--mode", "isolated", check=True)
        wt_iso = self.root / "wt-prj-iso2"
        (wt_iso / "docs_iso.md").write_text("# iso\n", encoding="utf-8")
        run_cmd(["git", "add", "docs_iso.md"], cwd=wt_iso)
        run_cmd(["git", "commit", "-m", "prj-iso2 doc"], cwd=wt_iso)

        wt_dev3 = self.root / "wt-develop"
        run_cmd(["git", "worktree", "add", str(wt_dev3), "develop"], cwd=self.repo)
        run_cmd(["git", "merge", "--no-ff", "feature/prj-iso2", "-m", "Merge iso2"], cwd=wt_dev3)
        run_pw(self.repo, "cleanup", "prj-iso2", "--remove-worktree", check=True)
        run_cmd(["git", "-C", str(wt_dev3), "branch", "-d", "feature/prj-iso2"], cwd=self.repo)
        run_cmd(["git", "worktree", "remove", str(wt_dev3)], cwd=self.repo)

    def test_resolve_canonical_path_prefers_exact_and_rejects_ambiguous_case(self) -> None:
        # Б3: на регистрозависимых ФС (Linux) точное совпадение имеет приоритет, а неоднозначность отклоняется
        cmap = {"foo": ["Foo", "foo"], "readme.md": ["README.md"]}
        self.assertEqual(PW_MOD.resolve_canonical_path("foo", cmap), "foo")
        self.assertEqual(PW_MOD.resolve_canonical_path("Foo", cmap), "Foo")
        self.assertEqual(PW_MOD.resolve_canonical_path("readme.md", cmap), "README.md")
        with self.assertRaises(PW_MOD.ParallelWorkError):
            PW_MOD.resolve_canonical_path("FOO", cmap)


if __name__ == "__main__":
    unittest.main()
