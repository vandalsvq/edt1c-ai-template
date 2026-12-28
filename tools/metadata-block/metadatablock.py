#!/usr/bin/env python3
"""Проверка описания учётного блока (`метаданные.json`) и генерация раздела ТЗ.

Использование:
    python3 tools/metadata-block/metadatablock.py check <метаданные.json> [--src <каталог-src>] [--designer] [--strict] [--json]
        проверка описания по схеме, минимуму решений, правилам ОБЩ/ДОК/РН и графу блока;
        код 0 - ошибок нет (с --strict - нет и предупреждений), 1 - есть ошибки, 2 - файл не прочесть
    python3 tools/metadata-block/metadatablock.py tz <метаданные.json> [-o <раздел.md>] [--no-mermaid] [--heading-level N]
        генерация человекочитаемого раздела ТЗ в Markdown + Mermaid-граф с переводами из dictionary-ru.json;
        код 0 - готово, 1 - нарушение схемы, 2 - файл не прочесть
    python3 tools/metadata-block/metadatablock.py ru <термин> [<термин> ...]
        перевод терминов метаданных по dictionary-ru.json в обе стороны с пометками x-platform;
        код 0 - всё найдено, 1 - хотя бы один термин не найден
    python3 tools/metadata-block/metadatablock.py inspect <каталог-src> --subsystem <Подсистема> [-o <черновик.json>] [--status new|existing|changed]
        извлечение черновика описания блока из исходников EDT (через общую читалку tools/mdolib)

Тесты: python3 -m unittest discover -s tools/metadata-block/tests
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT.parent
for entry in (str(ROOT), str(TOOLS_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from mblib import BlockLoadError, DICTIONARY_PATH, SCHEMA_PATH, load_block, write_text_lf  # noqa: E402
from mblib.dictionary import load_dictionary, translate  # noqa: E402
from mblib.extract import extract_block, extract_subsystem  # noqa: E402
from mblib.rules import check  # noqa: E402
from mblib.schema import SchemaError, SchemaValidator, format_path  # noqa: E402
from mblib.tz import build_tz  # noqa: E402
from mdolib import Metadata  # noqa: E402


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def command_check(args) -> int:
    try:
        block = load_block(Path(args.file))
        validator = SchemaValidator.from_file(SCHEMA_PATH)
    except (BlockLoadError, SchemaError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2

    metadata = None
    if args.src:
        src_path = Path(args.src)
        if not src_path.is_dir():
            print(f"Ошибка: каталог исходников не найден: {src_path}", file=sys.stderr)
            return 2
        metadata = Metadata(src_path, edt=not args.designer)

    findings = check(block, validator, metadata=metadata)
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings if f.severity == "warning"]

    if args.json:
        payload = {
            "file": str(args.file),
            "errors": len(errors),
            "warnings": len(warnings),
            "findings": [f.to_dict() for f in findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for item in findings:
            tag = "ОШИБКА" if item.severity == "error" else "ПРЕДУПРЕЖДЕНИЕ"
            print(f"[{tag}] {item.rule} | {format_path(item.path)}: {item.message}")
        if not findings:
            print("OK: замечаний нет.")
        else:
            print(f"Итого: ошибок - {len(errors)}, предупреждений - {len(warnings)}.")

    if errors or (args.strict and warnings):
        return 1
    return 0


def command_tz(args) -> int:
    try:
        block = load_block(Path(args.file))
        validator = SchemaValidator.from_file(SCHEMA_PATH)
        dictionary = load_dictionary(DICTIONARY_PATH)
    except (BlockLoadError, SchemaError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2

    schema_issues = validator.validate(block)
    if schema_issues:
        for item in schema_issues:
            print(f"[ОШИБКА] {item.rule} | {format_path(item.path)}: {item.message}", file=sys.stderr)
        print(f"Нарушений схемы: {len(schema_issues)}. Раздел ТЗ не сформирован.", file=sys.stderr)
        return 1

    source_ref = Path(args.file).name
    markdown = build_tz(
        block,
        dictionary,
        source_ref=source_ref,
        include_mermaid=not args.no_mermaid,
        heading_level=args.heading_level,
    )
    if args.output:
        write_text_lf(Path(args.output), markdown)
        print(f"Раздел ТЗ записан: {args.output}")
    else:
        sys.stdout.write(markdown)
    return 0


def command_ru(args) -> int:
    try:
        validator = SchemaValidator.from_file(SCHEMA_PATH)
        dictionary = load_dictionary(DICTIONARY_PATH)
    except (OSError, SchemaError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2

    missing = 0
    for term in args.terms:
        matches = translate(dictionary, term, validator=validator)
        if not matches:
            print(f"{term}: не найдено", file=sys.stderr)
            missing += 1
        else:
            for line in matches:
                print(line)
    return 1 if missing else 0


def command_inspect(args) -> int:
    src_path = Path(args.src)
    if not src_path.is_dir():
        print(f"Ошибка: каталог исходников не найден: {src_path}", file=sys.stderr)
        return 2

    if args.subsystem:
        if args.designer:
            print("Ошибка: чтение подсистем поддержано только для формата EDT (без --designer)", file=sys.stderr)
            return 2
        data = extract_subsystem(
            src_path,
            args.subsystem,
            edt=True,
            status=args.status,
            recursive=not args.no_recursive,
        )
    elif args.objects:
        data = extract_block(
            src_path,
            args.objects,
            block_name=args.block or "Блок конфигурации",
            edt=not args.designer,
            status=args.status,
        )
    else:
        print("Ошибка: укажите --subsystem или --objects", file=sys.stderr)
        return 2

    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        write_text_lf(Path(args.output), text)
        print(f"Черновик записан: {args.output} (объектов: {len(data['objects'])})")
    else:
        sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="metadatablock.py",
        description="Проверка описания учётного блока (метаданные.json) и генерация раздела ТЗ",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Проверить метаданные.json по схеме, минимуму и правилам")
    p_check.add_argument("file", help="Путь к файлу метаданные.json")
    p_check.add_argument("--src", help="Каталог исходников 1С (EDT src или выгрузка) для сверки существующих объектов")
    p_check.add_argument("--designer", action="store_true", help="Исходники в формате выгрузки конфигуратора (по умолчанию EDT)")
    p_check.add_argument("--strict", action="store_true", help="Считать предупреждения ошибкой (код возврата 1)")
    p_check.add_argument("--json", action="store_true", help="Вывести замечания в формате JSON")
    p_check.set_defaults(func=command_check)

    p_tz = sub.add_parser("tz", help="Сформировать человекочитаемый раздел ТЗ (Markdown + Mermaid)")
    p_tz.add_argument("file", help="Путь к файлу метаданные.json")
    p_tz.add_argument("-o", "--output", help="Путь к выходному файлу .md (по умолчанию stdout)")
    p_tz.add_argument("--no-mermaid", action="store_true", help="Не включать диаграмму Mermaid")
    p_tz.add_argument("--heading-level", type=int, default=2, choices=(1, 2, 3), help="Начальный уровень заголовка (по умолчанию 2)")
    p_tz.set_defaults(func=command_tz)

    p_ru = sub.add_parser("ru", help="Перевод терминов по dictionary-ru.json в обе стороны")
    p_ru.add_argument("terms", nargs="+", help="Термины для перевода (например, registerType Остатки control=balance)")
    p_ru.set_defaults(func=command_ru)

    p_inspect = sub.add_parser("inspect", help="Извлечь черновик метаданные.json из исходников конфигурации")
    p_inspect.add_argument("src", help="Каталог исходников 1С (EDT src или выгрузка)")
    p_inspect.add_argument("--subsystem", help="Путь подсистемы EDT (например, Склад или Склад.Отчеты)")
    p_inspect.add_argument("--objects", nargs="+", help="Список FQN объектов (например, Document.Заказ AccumulationRegister.Остатки)")
    p_inspect.add_argument("--block", help="Название блока (для --objects)")
    p_inspect.add_argument("--status", default="new", choices=("new", "existing", "changed"), help="Статус извлекаемых объектов (по умолчанию new)")
    p_inspect.add_argument("--no-recursive", action="store_true", help="Не обходить вложенные подсистемы")
    p_inspect.add_argument("--designer", action="store_true", help="Исходники в формате выгрузки конфигуратора")
    p_inspect.add_argument("-o", "--output", help="Путь к выходному JSON-файлу (по умолчанию stdout)")
    p_inspect.set_defaults(func=command_inspect)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
