#!/usr/bin/env python3
"""Командный вход в локальный аудит BSL."""
import argparse
from pathlib import Path
import sys

import audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Корень рабочего дерева")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("scan", help="Ручная проверка")
    commands.add_parser("full", help="Без приоритизации по предыдущей ревизии")
    check = commands.add_parser("refs", help="Быстрая сверка справочников с кодом, без истории")
    check.add_argument("--strict", action="store_true", help="Код 1 при замечаниях, кроме непроверенных мест")
    commands.add_parser("finish", help="Сохранить экспертный отчёт и запись в истории").add_argument(
        "workspace", type=Path)
    show = commands.add_parser("show", help="Страница участников группы для экспертного разбора")
    show.add_argument("workspace", type=Path)
    show.add_argument("number", type=int, help="Номер из review.md, начиная с 1")
    show.add_argument("--offset", type=int, default=0)
    show.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    try:
        if args.command == "show":
            print(audit.dump(audit.show(args.root, args.workspace, args.number, args.offset, args.limit)))
        elif args.command == "finish":
            print(audit.finish(args.root, args.workspace))
        elif args.command == "refs":
            text, found = audit.refs(args.root)
            print(text)
            return 1 if found and args.strict else 0
        else:
            print(audit.run(args.root, full=args.command == "full"))
    except (OSError, ValueError, ImportError, KeyError, TypeError) as error:
        print(f"Аудит BSL не завершён: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
