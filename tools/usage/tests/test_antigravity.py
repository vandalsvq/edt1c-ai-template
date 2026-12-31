"""Автотесты разбора журналов Antigravity в tools/usage/token-stats.py."""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "token-stats.py"
SPEC = importlib.util.spec_from_file_location("token_stats", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
sys.modules["token_stats"] = MOD
SPEC.loader.exec_module(MOD)


MAIN_ID = "11111111-1111-4111-8111-111111111111"
SUB_ID = "22222222-2222-4222-8222-222222222222"


class AntigravityTokenStatsTests(unittest.TestCase):
    def test_parses_main_and_linked_subagent_with_project_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp)
            main_log = brain / MAIN_ID / ".system_generated" / "logs" / "transcript.jsonl"
            sub_log = brain / SUB_ID / ".system_generated" / "logs" / "transcript.jsonl"
            main_log.parent.mkdir(parents=True)
            sub_log.parent.mkdir(parents=True)

            main_records = [
                {
                    "type": "USER_INPUT",
                    "created_at": "2025-01-01T10:00:00Z",
                    "content": "<USER_REQUEST>\nпример задачи\n</USER_REQUEST>",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2025-01-01T10:00:05Z",
                    "model": "sample-model",
                    "input_tokens": 20000,
                    "cache_read_tokens": 0,
                    "output_tokens": 500,
                    "tool_calls": [
                        {
                            "name": "read_file",
                            "args": {"Path": json.dumps(r"D:\GIT\Example\PROJECT.md")},
                        },
                        {
                            "name": "invoke_subagent",
                            "args": {
                                "TypeName": '"stage-tester"',
                                "Role": '"Тестировщик этапа 3а"',
                            },
                        },
                    ],
                },
                {
                    "type": "GENERIC",
                    "created_at": "2025-01-01T10:00:06Z",
                    "content": "OK",
                },
                {
                    "type": "GENERIC",
                    "created_at": "2025-01-01T10:00:07Z",
                    "content": f"Subagent started: {SUB_ID}",
                },
            ]
            sub_records = [
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2025-01-01T10:01:00Z",
                    "model": "sample-model",
                    "input_tokens": 15000,
                    "cache_read_tokens": 45000,
                    "output_tokens": 1200,
                    "tool_calls": [],
                }
            ]
            main_log.write_text("\n".join(json.dumps(r) for r in main_records), encoding="utf-8")
            sub_log.write_text("\n".join(json.dumps(r) for r in sub_records), encoding="utf-8")

            start = datetime.datetime(2025, 1, 1, 9, 0, tzinfo=datetime.timezone.utc)
            with mock.patch.dict(os.environ, {"ANTIGRAVITY_BRAIN_DIR": str(brain)}):
                streams = MOD.потоки_antigravity(start, None, r"D:\GIT\Example")
                other = MOD.потоки_antigravity(start, None, r"D:\GIT\Exam")

            self.assertEqual(len(other), 0)
            self.assertEqual(len(streams), 2)
            by_id = {s["ид"]: s for s in streams}
            self.assertEqual(by_id[MAIN_ID]["вид"], "основной")
            self.assertEqual(by_id[SUB_ID]["вид"], "субагент stage-tester")
            self.assertNotIn("Тестировщик этапа 3а", repr(streams))
            # контекст вызова субагента = свежий вход (15k) + чтение кэша (45k) = 60k
            self.assertEqual(by_id[SUB_ID]["вызовы"][0]["вход"], 60000)
            self.assertEqual(by_id[SUB_ID]["вызовы"][0]["чтение"], 45000)


if __name__ == "__main__":
    unittest.main()
