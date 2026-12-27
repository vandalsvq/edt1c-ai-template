"""Автотесты CLI ag-chat из плагина chat-manager."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock
from urllib import error as urllib_error

PLUGIN_DIR = Path(__file__).resolve().parent.parent
SCRIPT_PATH = PLUGIN_DIR / "bin" / "ag-chat.py"
WRAPPER_PATH = PLUGIN_DIR / "bin" / "ag-chat"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("ag_chat_module", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ag_chat = _load_module()


class FakeRpc:
    """Мок ConversationService для модульных тестов CLI."""

    def __init__(self, responses: list[dict[str, Any]] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._responses = list(responses or [])

    def __call__(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((method, payload))
        if self._responses:
            return self._responses.pop(0)
        return {}


class AgChatTestBase(unittest.TestCase):
    def run_cli(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        rpc: FakeRpc | None = None,
        sleep_calls: list[float] | None = None,
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        sleeps = sleep_calls if sleep_calls is not None else []
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = ag_chat.main(
                argv,
                env={} if env is None else env,
                rpc=FakeRpc() if rpc is None else rpc,
                sleep_fn=sleeps.append,
            )
        return code, stdout.getvalue(), stderr.getvalue()


class NormalizeTitleTests(unittest.TestCase):
    def test_dashes_spaces_and_trailing_period(self) -> None:
        cases = [
            ("prj-123. Разбор\u2014теста\u2013два\u2212три.", "prj-123. Разбор-теста-два-три"),
            ("  Много   пробелов\tи\nпереносов . ", "Много пробелов и переносов"),
            ("Ожидание данных...", "Ожидание данных..."),
            ("Почти готово..", "Почти готово.."),
            ("Заголовок с тире - ок.", "Заголовок с тире - ок"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(ag_chat.normalize_title(raw), expected)


class NewCommandTests(AgChatTestBase):
    def test_prompt_and_prompt_file_order_and_tags_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prompt_file = Path(tmp) / "prompt.md"
            prompt_file.write_text("Текст из файла", encoding="utf-8-sig")
            rpc = FakeRpc([
                {
                    "conversation": {
                        "id": "conv-42",
                        "metadata": {"projectId": "proj-env"},
                        "annotations": {"title": "prj-123. Новый чат"},
                    }
                }
            ])
            code, out, err = self.run_cli(
                [
                    "new",
                    "--title",
                    "prj-123. Новый чат.",
                    "--prompt",
                    "Первый",
                    "--prompt-file",
                    str(prompt_file),
                    "--prompt",
                    "Третий",
                    "--model",
                    "flash",
                    "--tag",
                    "beta",
                    "--tag",
                    "alpha",
                    "--tag",
                    "beta",
                    "--tag",
                    "  ",
                ],
                env={"ANTIGRAVITY_PROJECT_ID": "proj-env"},
                rpc=rpc,
            )

        self.assertEqual(code, 0, err)
        self.assertEqual(len(rpc.calls), 1)
        method, payload = rpc.calls[0]
        self.assertEqual(method, "CreateConversation")
        self.assertEqual(payload["projectId"], "proj-env")
        self.assertEqual(payload["title"], "prj-123. Новый чат")
        self.assertEqual(payload["model"], "flash")
        self.assertEqual(payload["tags"], ["beta", "alpha"])
        self.assertEqual(
            payload["prompt"],
            [
                {"text": "Первый"},
                {"text": "Текст из файла"},
                {"text": "Третий"},
            ],
        )
        self.assertIn("conversation://conv-42", out)

    def test_no_project_overrides_env_project(self) -> None:
        code, out, err = self.run_cli(
            ["new", "--title", "Личный чат", "--no-project", "--dry-run"],
            env={"ANTIGRAVITY_PROJECT_ID": "proj-env"},
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertNotIn("projectId", data["payload"])
        self.assertIn("/product.v1.ConversationService/CreateConversation", data["url"])

    def test_project_and_no_project_conflict(self) -> None:
        for project_val in ("p1", ""):
            with self.subTest(project=project_val):
                code, _, err = self.run_cli(
                    ["new", "--project", project_val, "--no-project", "--dry-run"],
                )
                self.assertNotEqual(code, 0)
                self.assertIn("--project", err)
                self.assertIn("--no-project", err)

    def test_environment_requires_effective_project(self) -> None:
        code, _, err = self.run_cli(["new", "--environment", "env-1", "--dry-run"], env={})
        self.assertNotEqual(code, 0)
        self.assertIn("--environment", err)

        code2, out2, err2 = self.run_cli(
            ["new", "--project", "p1", "--environment", "env-1", "--dry-run"],
            env={},
        )
        self.assertEqual(code2, 0, err2)
        payload = json.loads(out2)["payload"]
        self.assertEqual(payload["projectId"], "p1")
        self.assertEqual(payload["environmentId"], "env-1")

    def test_prompt_file_missing_and_empty_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.md"
            code, _, err = self.run_cli(["new", "--prompt-file", str(missing), "--dry-run"])
            self.assertNotEqual(code, 0)
            self.assertIn("не найден", err)

            empty = Path(tmp) / "empty.md"
            empty.write_text("  \n\t", encoding="utf-8-sig")
            code2, _, err2 = self.run_cli(["new", "--prompt-file", str(empty), "--dry-run"])
            self.assertNotEqual(code2, 0)
            self.assertIn("пуст", err2)


class TitleCommandTests(AgChatTestBase):
    def test_skips_subagent_unless_explicit_id(self) -> None:
        rpc = FakeRpc([
            {
                "id": "child-1",
                "metadata": {"parentConversationId": "parent-1"},
                "annotations": {"title": "Субагент"},
            }
        ])
        code, out, err = self.run_cli(
            ["title", "Новый заголовок"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "child-1"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("skipped (subagent conversation)", out)
        self.assertEqual([c[0] for c in rpc.calls], ["GetConversation"])

        rpc_explicit = FakeRpc([
            {
                "id": "child-1",
                "metadata": {"parentConversationId": "parent-1"},
                "annotations": {"title": "Старый"},
            },
            {"id": "child-1", "annotations": {"title": "Явный"}},
        ])
        code2, out2, err2 = self.run_cli(
            ["title", "--conversation-id", "child-1", "Явный"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "child-1"},
            rpc=rpc_explicit,
        )
        self.assertEqual(code2, 0, err2)
        self.assertEqual([c[0] for c in rpc_explicit.calls], ["GetConversation", "UpdateConversation"])
        self.assertIn("'Старый' -> 'Явный'", out2)

    def test_waits_for_auto_title_and_stops_when_filled(self) -> None:
        rpc = FakeRpc([
            {"id": "c1", "metadata": {}, "annotations": {}},
            {"id": "c1", "metadata": {}, "annotations": {}},
            {"id": "c1", "metadata": {}, "annotations": {"title": "Автозаголовок"}},
            {"id": "c1", "annotations": {"title": "Мой заголовок"}},
        ])
        sleeps: list[float] = []
        code, out, err = self.run_cli(
            ["title", "Мой заголовок."],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c1"},
            rpc=rpc,
            sleep_calls=sleeps,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(sleeps, [0.4, 0.4])
        self.assertEqual(
            [c[0] for c in rpc.calls],
            ["GetConversation", "GetConversation", "GetConversation", "UpdateConversation"],
        )
        self.assertIn("'Автозаголовок' -> 'Мой заголовок'", out)

    def test_waits_max_attempts_when_title_stays_empty(self) -> None:
        rpc = FakeRpc([{"id": "c1", "metadata": {}, "annotations": {}}] * 7 + [{"id": "c1"}])
        sleeps: list[float] = []
        code, out, err = self.run_cli(
            ["title", "Мой заголовок"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c1"},
            rpc=rpc,
            sleep_calls=sleeps,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(sleeps), 6)
        self.assertEqual(rpc.calls[-1][0], "UpdateConversation")
        self.assertIn("'' -> 'Мой заголовок'", out)

    def test_unchanged_title_skips_update(self) -> None:
        rpc = FakeRpc([
            {"id": "c1", "metadata": {}, "annotations": {"title": "Тема чата"}},
        ])
        code, out, err = self.run_cli(
            ["title", "Тема чата."],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c1"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("unchanged", out)
        self.assertEqual([c[0] for c in rpc.calls], ["GetConversation"])

    def test_preserves_task_title_without_force_and_overwrites_with_force(self) -> None:
        rpc = FakeRpc([
            {"id": "c1", "metadata": {}, "annotations": {"title": "prj-123. Этап 1"}},
        ])
        code, out, err = self.run_cli(
            ["title", "Случайный заголовок"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c1"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertIn("preserved existing task title", out)
        self.assertEqual([c[0] for c in rpc.calls], ["GetConversation"])

        rpc_force = FakeRpc([
            {"id": "c1", "metadata": {}, "annotations": {"title": "prj-123. Этап 1"}},
            {"id": "c1", "annotations": {"title": "prj-123. Ревью"}},
        ])
        code2, out2, err2 = self.run_cli(
            ["title", "--force", "prj-123. Ревью"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c1"},
            rpc=rpc_force,
        )
        self.assertEqual(code2, 0, err2)
        self.assertEqual([c[0] for c in rpc_force.calls], ["GetConversation", "UpdateConversation"])
        self.assertIn("'prj-123. Этап 1' -> 'prj-123. Ревью'", out2)


class ArchiveCommandTests(AgChatTestBase):
    def test_archive_moves_current_conversation_last(self) -> None:
        rpc = FakeRpc([{}, {}, {}])
        code, out, err = self.run_cli(
            [
                "archive",
                "--conversation-id",
                "current-id",
                "--conversation-id",
                "other-1",
                "--conversation-id",
                "other-2",
                "--conversation-id",
                "other-1",
            ],
            env={"ANTIGRAVITY_CONVERSATION_ID": "current-id"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [c[1]["conversationId"] for c in rpc.calls],
            ["other-1", "other-2", "current-id"],
        )
        for method, payload in rpc.calls:
            self.assertEqual(method, "UpdateConversation")
            self.assertEqual(payload["annotations"], {"archived": True})
        self.assertIn("[current]", out)

    def test_unarchive_defaults_to_current(self) -> None:
        rpc = FakeRpc([{}])
        code, out, err = self.run_cli(
            ["unarchive"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "cur"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            rpc.calls,
            [("UpdateConversation", {"conversationId": "cur", "annotations": {"archived": False}})],
        )
        self.assertIn("Разархивирован: cur [current]", out)

    def test_archive_rejects_explicit_empty_id(self) -> None:
        rpc = FakeRpc([{}])
        code, _, err = self.run_cli(
            ["archive", "--conversation-id", "  "],
            env={"ANTIGRAVITY_CONVERSATION_ID": "cur"},
            rpc=rpc,
        )
        self.assertNotEqual(code, 0)
        self.assertIn("пустой --conversation-id", err)
        self.assertEqual(rpc.calls, [])


class ListCommandTests(AgChatTestBase):
    def test_prefix_filter_and_markers(self) -> None:
        rpc = FakeRpc([
            {
                "conversations": [
                    {
                        "id": "c-cur",
                        "annotations": {"title": "PRJ-123. Этап 1"},
                        "state": {"summary": "summary 1", "runState": "RUN_STATE_RUNNING"},
                    },
                    {
                        "id": "c-arch",
                        "annotations": {"archived": True},
                        "state": {"summary": "Работа по prj-123 ревью", "runState": "RUN_STATE_IDLE"},
                    },
                    {
                        "id": "c-other",
                        "annotations": {"title": "Общий вопрос"},
                        "state": {"summary": "другая тема", "runState": "RUN_STATE_IDLE"},
                    },
                ]
            }
        ])
        code, out, err = self.run_cli(
            ["list", "--prefix", "prj-123", "--include-archived", "--current-project", "--limit", "50", "--tag", "t1", "--tag", "t1"],
            env={"ANTIGRAVITY_CONVERSATION_ID": "c-cur", "ANTIGRAVITY_PROJECT_ID": "proj-1"},
            rpc=rpc,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            rpc.calls,
            [
                (
                    "ListConversations",
                    {
                        "pageSize": 50,
                        "includeArchived": True,
                        "projectId": "proj-1",
                        "tags": ["t1"],
                    },
                )
            ],
        )
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("c-cur [current] - PRJ-123. Этап 1 (RUN_STATE_RUNNING)", lines[0])
        self.assertIn("c-arch [archived] - Работа по prj-123 ревью (RUN_STATE_IDLE)", lines[1])

    def test_list_validation_errors(self) -> None:
        code, _, err = self.run_cli(["list", "--project", "p1", "--current-project"])
        self.assertNotEqual(code, 0)
        self.assertIn("--current-project", err)

        code2, _, err2 = self.run_cli(["list", "--limit", "101"])
        self.assertNotEqual(code2, 0)
        self.assertIn("1..100", err2)


class RpcAndSubprocessTests(unittest.TestCase):
    def test_call_rpc_http_and_url_errors(self) -> None:
        env = {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:1234", "ANTIGRAVITY_CSRF_TOKEN": "tok"}
        http_err = urllib_error.HTTPError(
            url="http://127.0.0.1:1234/test",
            code=403,
            msg="Forbidden",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"bad token"),
        )
        with mock.patch.object(ag_chat.urllib_request, "urlopen", side_effect=http_err):
            with self.assertRaises(ag_chat.ChatCliError) as ctx:
                ag_chat.call_rpc("ListConversations", {}, env)
        self.assertIn("HTTP 403", str(ctx.exception))
        self.assertIn("bad token", str(ctx.exception))

        url_err = urllib_error.URLError("connection refused")
        with mock.patch.object(ag_chat.urllib_request, "urlopen", side_effect=url_err):
            with self.assertRaises(ag_chat.ChatCliError) as ctx2:
                ag_chat.call_rpc("ListConversations", {}, env)
        self.assertIn("connection refused", str(ctx2.exception))

        with mock.patch.object(ag_chat.urllib_request, "urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(ag_chat.ChatCliError) as ctx3:
                ag_chat.call_rpc("ListConversations", {}, env)
        self.assertIn("timed out", str(ctx3.exception))

    def test_dry_run_via_cli_without_env(self) -> None:
        clean_env = {"PATH": os.environ.get("PATH", "")}
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "new", "--title", "Тест.", "--dry-run"],
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["payload"], {"title": "Тест"})
        self.assertIn("CreateConversation", data["url"])

        proc_sh = subprocess.run(
            ["sh", str(WRAPPER_PATH), "archive", "--conversation-id", "a1", "--dry-run"],
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_sh.returncode, 0, proc_sh.stderr)
        data_sh = json.loads(proc_sh.stdout)
        self.assertEqual(
            data_sh["payload"],
            {"conversationId": "a1", "annotations": {"archived": True}},
        )


if __name__ == "__main__":
    unittest.main()
