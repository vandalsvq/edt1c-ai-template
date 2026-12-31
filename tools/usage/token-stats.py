#!/usr/bin/env python3
"""Разовый локальный замер Codex и Antigravity. Формат журналов и примеры - README.md."""
import argparse
import collections
import csv
import datetime
import glob
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys

ВИДЫ_CODEX = {"user": "основной", "guardian_review": "авто-ревью разрешений", "voice_chat": "голос"}


def открыть_zst(путь):
    try:
        from compression import zstd
        return zstd.open(путь, "rt", encoding="utf-8", errors="replace")
    except ImportError:
        pass
    try:
        import zstandard
        поток = zstandard.ZstdDecompressor().stream_reader(open(путь, "rb"), read_across_frames=True)
        return io.TextIOWrapper(поток, encoding="utf-8", errors="replace")
    except ImportError:
        pass
    программа = shutil.which("zstd")
    if not программа:
        sys.exit("Журналы Codex сжаты zstd: нужен Python 3.14+, пакет zstandard (pip install zstandard) "
                 "или программа zstd в PATH")
    вывод = subprocess.run([программа, "-dc", путь], capture_output=True, check=True).stdout
    return io.StringIO(вывод.decode("utf-8", errors="replace"))


def записи(путь):
    файл = открыть_zst(путь) if путь.endswith(".zst") else open(путь, encoding="utf-8", errors="replace")
    with файл:
        for строка in файл:
            try:
                запись = json.loads(строка)
                if isinstance(запись, dict):
                    yield запись
            except ValueError:
                continue


def время(метка):
    if not метка:
        return None
    return datetime.datetime.fromisoformat(метка.replace("Z", "+00:00")).astimezone(datetime.timezone.utc)


def свежие(шаблоны, начало):
    """Файлы, изменённые не раньше начала окна: более старые записей окна не содержат."""
    граница = начало.timestamp()
    найденные = set()
    for шаблон in шаблоны:
        найденные.update(glob.glob(шаблон, recursive=True))
    return sorted(путь for путь in найденные if os.path.getmtime(путь) >= граница)


def в_проекте(каталог, фильтр):
    if not фильтр:
        return True
    def путь(строка):
        значение = строка.replace("\\", "/").rstrip("/")
        return значение.casefold() if re.match(r"^[A-Za-z]:/", значение) else значение
    каталог, фильтр = путь(каталог), путь(фильтр)
    return каталог == фильтр or каталог.startswith(фильтр + "/")


def новый_поток(инструмент, ид, вид, каталог):
    return {"инструмент": инструмент, "ид": ид, "вид": вид, "каталог": каталог or "", "вызовы": []}


def вызов(когда, модель, вход, чтение, запись, вывод):
    return {"когда": когда, "модель": модель, "вход": вход, "чтение": чтение, "запись": запись,
            "вывод": вывод, "без кэша": вход - чтение - запись}


def разобрать_codex(путь, увиденные_ответы):
    """Поток Codex из одного журнала.

    Субагент, запущенный ответвлением (`forked_from_id`), несёт в начале журнала копию истории
    родителя: она записана пачкой в момент создания потока, со временем копирования. Записи этой
    пачки (в пределах секунды от `session_meta`) пропускаются, иначе расход родителя посчитался бы
    дважды.
    """
    мета = None
    копия_до = None
    модель_хода = {}
    последняя_модель = "?"
    поток = None
    вызовы = {}
    запасные = []
    for запись in записи(путь):
        тип = запись.get("type")
        данные = запись.get("payload") or {}
        if not isinstance(данные, dict):
            continue
        if тип == "session_meta" and мета is None:
            мета = данные
            создан = время(запись.get("timestamp"))
            if данные.get("forked_from_id") and создан:
                копия_до = создан + datetime.timedelta(seconds=1)
            источник = данные.get("thread_source") or "user"
            вид = ВИДЫ_CODEX.get(источник, источник)
            источник_роли = данные.get("source")
            суб = источник_роли.get("subagent") if isinstance(источник_роли, dict) else None
            if источник == "subagent" or суб or данные.get("agent_role"):
                порождение = (суб.get("thread_spawn") or {}) if isinstance(суб, dict) else {}
                роль = порождение.get("agent_role") or данные.get("agent_role")
                вид = "субагент " + (роль or "без роли")
            поток = новый_поток("Codex", данные.get("id", os.path.basename(путь)), вид, данные.get("cwd"))
            continue
        когда = время(запись.get("timestamp"))
        if копия_до and когда and когда <= копия_до:
            continue
        if тип == "turn_context":
            последняя_модель = данные.get("model") or последняя_модель
            модель_хода[данные.get("turn_id")] = последняя_модель
        elif тип == "token_usage_record":
            ид = данные.get("response_id")
            if ид and данные.get("usage") and ид not in увиденные_ответы:
                увиденные_ответы.add(ид)
                вызовы[ид] = (когда, модель_хода.get(данные.get("turn_id"), последняя_модель), данные.get("usage") or {})
        elif тип == "event_msg" and данные.get("type") == "token_count":
            сведения = данные.get("info") or {}
            if сведения.get("last_token_usage"):
                запасные.append((когда, последняя_модель, сведения.get("total_token_usage"), сведения["last_token_usage"]))
    if поток is None:
        return None
    if not вызовы:
        # Старые журналы без token_usage_record: расход ответа - last_token_usage, повторы по итогу потока отбрасываются
        прежний = None
        for когда, модель, итог, последний in запасные:
            ключ = json.dumps(итог, sort_keys=True) if итог else str(когда)
            if ключ != прежний:
                вызовы[ключ] = (когда, модель, последний)
            прежний = ключ
    for когда, модель, расход in вызовы.values():
        вход = расход.get("input_tokens", 0)
        чтение = расход.get("cached_input_tokens", 0)
        вывод = расход.get("output_tokens", 0)
        запись = расход.get("cache_write_input_tokens", 0)
        поток["вызовы"].append(вызов(когда, модель, вход, чтение, запись, вывод))
    return поток


def потоки_codex(начало, конец, фильтр):
    корень = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    журналы = свежие([os.path.join(корень, "sessions", "**", "*.jsonl*"),
                      os.path.join(корень, "archived_sessions", "*.jsonl*")], начало)
    увиденные = set()
    потоки = []
    for путь in журналы:
        if not путь.endswith((".jsonl", ".jsonl.zst")):
            continue
        поток = разобрать_codex(путь, увиденные)
        if поток and в_проекте(поток["каталог"], фильтр):
            поток["вызовы"] = [в for в in поток["вызовы"]
                               if в["когда"] and в["когда"] >= начало and not (конец and в["когда"] > конец)]
            потоки.append(поток)
    return [п for п in потоки if п["вызовы"]]


UUID_ШАБЛОН = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def распаковать_аргумент(значение):
    if isinstance(значение, str) and len(значение) >= 2 and значение[0] == '"' and значение[-1] == '"':
        try:
            return json.loads(значение)
        except ValueError:
            return значение.strip('"')
    return значение


def потоки_antigravity(начало, конец, фильтр):
    корень = os.environ.get("ANTIGRAVITY_BRAIN_DIR") or os.path.expanduser("~/.gemini/antigravity/brain")
    if not os.path.isdir(корень):
        return []
    журналы = sorted(glob.glob(os.path.join(корень, "*", ".system_generated", "logs", "transcript.jsonl")))
    сырые = {}
    родители = {}
    for путь in журналы:
        ид = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(путь))))
        поток = новый_поток("Antigravity", ид, "основной", "")
        ожидающие = []
        запасной_путь = ""
        for запись in записи(путь):
            тип = запись.get("type")
            if тип == "USER_INPUT":
                ожидающие.clear()
            elif тип == "PLANNER_RESPONSE":
                ожидающие = []
                for инструмент in запись.get("tool_calls") or []:
                    арг = инструмент.get("args") or {}
                    if not isinstance(арг, dict):
                        арг = {}
                    имя = инструмент.get("name")
                    # Путь проекта определяем по структурированным аргументам, без поиска по переписке.
                    if not поток["каталог"] and арг.get("Cwd"):
                        поток["каталог"] = распаковать_аргумент(арг["Cwd"])
                    if not запасной_путь and арг.get("Path"):
                        запасной_путь = распаковать_аргумент(арг["Path"])
                    ожидающие.append((имя, распаковать_аргумент(арг.get("TypeName") or "")))
                когда = время(запись.get("created_at"))
                if когда is None or когда < начало or (конец and когда > конец):
                    continue
                свежий = int(запись.get("input_tokens") or 0)
                чтение = int(запись.get("cache_read_tokens") or 0)
                вывод = int(запись.get("output_tokens") or 0)
                контекст = свежий + чтение
                модель = запись.get("model") or "?"
                if контекст or вывод:
                    поток["вызовы"].append(вызов(когда, модель, контекст, чтение, 0, вывод))
            elif тип == "GENERIC" and ожидающие:
                имя, роль = ожидающие.pop(0)
                if имя == "invoke_subagent":
                    совпадение = UUID_ШАБЛОН.search(str(запись.get("content") or ""))
                    if совпадение:
                        родители[совпадение.group()] = (ид, роль)
        поток["каталог"] = поток["каталог"] or запасной_путь
        сырые[ид] = поток

    for ид, поток in сырые.items():
        if ид in родители:
            поток["вид"] = "субагент " + (родители[ид][1] or "без роли")
        посещены = set()
        while not поток["каталог"] and ид in родители and ид not in посещены:
            посещены.add(ид)
            ид = родители[ид][0]
            поток["каталог"] = сырые.get(ид, {}).get("каталог", "")
    return [п for п in сырые.values() if п["вызовы"] and в_проекте(п["каталог"], фильтр)]


def стоимость(вызовы, цены):
    итог = 0
    for запись in вызовы:
        тариф = цены.get(запись["модель"])
        if not тариф:
            return ""
        итог += sum(запись[поле] * тариф[поле] for поле in ("без кэша", "чтение", "запись", "вывод"))
    return f"{итог / 1e6:.8f}".rstrip("0").rstrip(".")


def сводка(потоки, цены):
    все = [в for п in потоки for в in п["вызовы"]]
    первые = [min(п["вызовы"], key=lambda в: в["когда"])["вход"] for п in потоки]
    return {"клиент": потоки[0]["инструмент"], "роль": потоки[0]["вид"],
            "модели": ", ".join(sorted({в["модель"] for в in все})),
            "потоков": len(потоки), "вызовов": len(все),
            "контекст старта": statistics.median(первые), "контекст максимум": max(в["вход"] for в in все),
            "вход без кэша": sum(в["без кэша"] for в in все), "чтение кэша": sum(в["чтение"] for в in все),
            "запись кэша": sum(в["запись"] for в in все), "выход": sum(в["вывод"] for в in все),
            **({"оценка USD": стоимость(все, цены)} if цены else {})}


def тарифы(файл):
    if not файл:
        return {}
    цены = json.loads(файл.read_text(encoding="utf-8-sig"))
    if not isinstance(цены, dict) or not цены:
        raise ValueError("ожидается объект с тарифами моделей")
    for имя, тариф in цены.items():
        if not isinstance(тариф, dict) or set(тариф) != {"без кэша", "чтение", "запись", "вывод"} or not all(
                type(x) in (float, int) and math.isfinite(x) and x >= 0 for x in тариф.values()):
            raise ValueError(f"неверный тариф модели {имя}")
    return цены


def для_csv(значение):
    if isinstance(значение, str) and значение.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + значение
    return значение


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    клиент = parser.add_mutually_exclusive_group()
    клиент.add_argument("--codex", action="store_true", help="только Codex")
    клиент.add_argument("--antigravity", action="store_true", help="только Antigravity")
    parser.add_argument("--с", dest="начало", required=True, help="начало окна, ISO 8601")
    parser.add_argument("--по", dest="конец", help="конец окна, по умолчанию сейчас")
    parser.add_argument("--проект", type=Path, default=Path.cwd(), help="корень проекта, по умолчанию текущий каталог")
    parser.add_argument("--подробно", action="store_true", help="разбивка по потокам вместо группировки по ролям")
    parser.add_argument("--csv", type=Path, help="новый файл с разбивкой по потокам")
    parser.add_argument("--цены", type=Path, help="файл тарифов JSON для оценки стоимости")
    args = parser.parse_args()
    try:
        начало = время(args.начало)
        конец = время(args.конец) if args.конец else datetime.datetime.now(datetime.timezone.utc)
        if not начало or начало > конец:
            parser.error("проверьте границы окна")
        цены = тарифы(args.цены)
        проект = str(args.проект.resolve())
        потоки = []
        if not args.antigravity:
            потоки.extend(потоки_codex(начало, конец, проект))
        if not args.codex:
            потоки.extend(потоки_antigravity(начало, конец, проект))
        if not потоки:
            print("В выбранном проекте за это время нет данных для замера.", file=sys.stderr)
            return 1
        группы = collections.defaultdict(list)
        for поток in потоки:
            группы[поток["инструмент"], поток["вид"]].append(поток)
        строки = [dict(сводка([п], цены), поток=п["ид"]) for п in потоки]
        print(f"Проект {проект}, окно {начало.isoformat()} - {конец.isoformat()}")
        for строка in строки if args.подробно else [сводка(г, цены) for г in группы.values()]:
            print(" | ".join(f"{к}: {з if з != '' else 'нет тарифа'}" for к, з in строка.items()))
        if args.csv:
            with args.csv.open("x", encoding="utf-8-sig", newline="") as out:
                writer = csv.writer(out, delimiter=";")
                writer.writerow(строки[0])
                for строка in строки:
                    writer.writerow(map(для_csv, строка.values()))
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
