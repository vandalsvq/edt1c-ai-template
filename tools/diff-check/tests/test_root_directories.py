"""Проверка новых корневых каталогов в рабочем дереве, индексе и диффе к базе."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
CHECKER = Path(__file__).resolve().parents[1] / "diff-check.py"
PERL_CHECKER = Path("tools/nested-calls/nested-calls.pl")
FINDING = "[новые корневые каталоги]"


class RootDirectoriesTest(unittest.TestCase):
    def setUp(self):
        repository = tempfile.TemporaryDirectory()
        self.addCleanup(repository.cleanup)
        self.repository = Path(repository.name)
        self.git("init", "--quiet", "--template=")
        self.git("config", "core.hooksPath", str(self.repository / "absent-hooks"))
        (self.repository / PERL_CHECKER).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / PERL_CHECKER, self.repository / PERL_CHECKER)
        self.write(".gitignore", "local-output/\n")
        self.write("docs/old.md", "Существующий документ\n")
        self.git("add", ".")
        self.commit("Base")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repository, check=True, capture_output=True)

    def commit(self, title):
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "-c", "commit.gpgsign=false", "commit", "-qm", title)

    def write(self, name, content="Документ\n"):
        path = self.repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))

    def run_checker(self, *args):
        return subprocess.run([sys.executable, str(CHECKER), *args], cwd=self.repository,
                              capture_output=True, encoding="utf-8")

    def test_existing_directory_root_file_and_ignored_output_pass(self):
        self.write("docs/новый раздел/материал.md")
        self.write("README.md")
        self.write("local-output/draft.md")
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_new_untracked_root_is_reported_once_and_skipped_in_index_mode(self):
        self.write("новая папка/first.md")
        self.write("новая папка/nested/second.md")
        result = self.run_checker()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{FINDING} 1", result.stdout)
        self.assertIn("новая папка/", result.stdout)
        staged = self.run_checker("--индекс")
        self.assertEqual(staged.returncode, 0, staged.stdout + staged.stderr)

        self.git("add", "новая папка")
        staged = self.run_checker("--индекс")
        self.assertEqual(staged.returncode, 1, staged.stdout + staged.stderr)
        self.assertIn(f"{FINDING} 1", staged.stdout)

    def test_rename_to_new_root_is_detected_in_index_and_against_explicit_base(self):
        (self.repository / "archive").mkdir()
        self.git("mv", "docs/old.md", "archive/old.md")
        staged = self.run_checker("--индекс")
        self.assertEqual(staged.returncode, 1, staged.stdout + staged.stderr)
        self.assertIn("archive/", staged.stdout)

        self.commit("Move document")
        against_base = self.run_checker("--база", "HEAD^")
        self.assertEqual(against_base.returncode, 1, against_base.stdout + against_base.stderr)
        self.assertIn("archive/", against_base.stdout)
        against_head = self.run_checker()
        self.assertEqual(against_head.returncode, 0, against_head.stdout + against_head.stderr)

    def test_copy_to_new_root_with_git_copy_detection(self):
        self.git("config", "diff.renames", "copies")
        original = (self.repository / "docs/old.md").read_text(encoding="utf-8")
        self.write("archive/old.md", original)
        self.write("docs/old.md", original + "Продолжение\n")
        self.git("add", "docs/old.md", "archive/old.md")
        result = self.run_checker("--индекс")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("archive/", result.stdout)
