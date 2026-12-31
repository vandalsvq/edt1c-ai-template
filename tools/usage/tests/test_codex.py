"""Замер ролей Codex без доступа к журналам пользователя."""

import csv
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "token-stats.py"
SPEC = importlib.util.spec_from_file_location("token_stats", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class CodexStatsTests(unittest.TestCase):
    def test_role_stats_and_codex_only(self):
        records = [
            ("session_meta", {"thread_source": "subagent", "agent_role": "stage-reviewer",
                              "id": "test", "cwd": str(Path.cwd() / "Example")}),
            ("turn_context", {"turn_id": "t", "model": "sample-model"}),
            ("token_usage_record", {"turn_id": "t", "response_id": "a",
                                    "usage": {"input_tokens": 20000, "output_tokens": 500}}),
            ("token_usage_record", {"turn_id": "t", "response_id": "b",
                                    "usage": {"input_tokens": 40000, "cached_input_tokens": 18000,
                                              "cache_write_input_tokens": 2000, "output_tokens": 500}}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "sessions"
            directory.mkdir()
            lines = [json.dumps({"timestamp": f"2025-01-01T10:00:0{i}Z", "type": kind, "payload": data})
                     for i, (kind, data) in enumerate(records)]
            (directory / "sample.jsonl").write_text("\n".join(lines), encoding="utf-8")
            output = Path(tmp) / "stats.csv"
            argv = [str(SCRIPT), "--codex", "--с", "2025-01-01T09:00:00Z", "--по", "2025-01-01T11:00:00Z",
                    "--проект", "Example", "--подробно", "--csv", str(output)]
            with mock.patch.dict("os.environ", {"CODEX_HOME": tmp}), mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(MOD, "потоки_antigravity", side_effect=AssertionError), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
                MOD.main()
            self.assertIn("субагент stage-reviewer", stdout.getvalue())
            with output.open(encoding="utf-8-sig") as file:
                row, = csv.DictReader(file, delimiter=";")
            self.assertEqual(row["контекст старта"], "20000")
            self.assertEqual(row["контекст максимум"], "40000")
            self.assertEqual(row["чтение кэша"], "18000")
            self.assertEqual(row["вход без кэша"], "40000")
            self.assertEqual(row["вызовов"], "2")
            self.assertNotIn("оценка USD", row)
            self.assertEqual(row["запись кэша"], "2000")
            self.assertEqual(row["выход"], "1000")


class WindowTests(unittest.TestCase):
    def test_old_log_and_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "sessions"
            directory.mkdir()
            rows = [{"type": "session_meta", "payload": {"cwd": tmp, "id": "test", "source": "cli"}}]
            for i, total in enumerate([20, 20, 40]):
                rows.append({"timestamp": f"2025-01-01T10:00:0{i}Z", "type": "event_msg",
                             "payload": {"type": "token_count", "info": {
                                 "total_token_usage": {"input_tokens": total},
                                 "last_token_usage": {"input_tokens": 20}}}})
            (directory / "a.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            with mock.patch.dict("os.environ", {"CODEX_HOME": tmp}):
                start = MOD.время("2025-01-01T10:00:00Z")
                streams = MOD.потоки_codex(start, start, tmp)
                self.assertEqual(len(streams[0]["вызовы"]), 1)
                streams = MOD.потоки_codex(start, None, tmp)
                self.assertEqual(len(streams[0]["вызовы"]), 2)
                self.assertFalse(MOD.потоки_codex(start, None, tmp + "-other"))

    def test_price_needs_every_model(self):
        rates = {"a": {"без кэша": 1, "чтение": 0.1, "запись": 2, "вывод": 4}}
        calls = [MOD.вызов(None, "a", 100, 50, 20, 10)]
        self.assertAlmostEqual(float(MOD.стоимость(calls, rates)), 115 / 1e6)
        self.assertEqual(MOD.стоимость(calls + [MOD.вызов(None, "b", 10, 0, 0, 5)], rates), "")

    def test_fork_and_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            rows = [{"type": "session_meta", "timestamp": "2025-01-01T10:00:00Z",
                     "payload": {"id": "sub", "forked_from_id": "parent", "cwd": tmp}}]
            for i, resp in enumerate(["copy", "copy", "real", "real"]):
                rows.append({"type": "token_usage_record", "timestamp": f"2025-01-01T10:00:0{i}Z",
                             "payload": {"response_id": resp, "usage": {"input_tokens": 42}}})
            path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            seen = set()
            self.assertEqual(len(MOD.разобрать_codex(str(path), seen)["вызовы"]), 1)
            self.assertEqual(seen, {"real"})


if __name__ == "__main__":
    unittest.main()
