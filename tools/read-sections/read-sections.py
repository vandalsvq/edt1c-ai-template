#!/usr/bin/env python3
"""Чтение Markdown по разделам или по профилям проекта. Файлы не изменяются."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Sequence


ROOT = Path(__file__).resolve().parents[2]
CONFIG = Path(__file__).with_name("profiles.json")

FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
TRAILING_HASH_RE = re.compile(r"\s+#+\s*$")
NUMBER_SELECTOR_RE = re.compile(r"^§?\s*(\d+(?:\.\d+)*)\.?$")
HEADING_NUMBER_RE = re.compile(r"^§?\s*(\d+(?:\.\d+)*)(?:[.)\s:\-]|$)")


@dataclass(frozen=True)
class HeadingSection:
    index: int
    level: int
    raw_title: str
    clean_title: str
    number: str | None
    start_line: int  # 0-based inclusive
    end_line: int    # 0-based exclusive


def normalize_title(text: str) -> str:
    """Нормализует текст заголовка для сопоставления по имени."""
    cleaned = TRAILING_HASH_RE.sub("", text.strip())
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def strip_leading_number(title: str) -> str:
    """Убирает ведущий номер раздела вида '4. ' или '6.2.2. ' из заголовка."""
    return re.sub(r"^§?\s*\d+(?:\.\d+)*[.)]?\s*", "", title).strip()


def parse_markdown_sections(lines: Sequence[str]) -> list[HeadingSection]:
    """Находит заголовки вне fenced-блоков кода и вычисляет границы разделов."""
    raw_headings: list[tuple[int, int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for idx, line in enumerate(lines):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            ch = marker[0]
            ln = len(marker)
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = ln
            elif ch == fence_char and ln >= fence_len and line.strip() == marker:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        if in_fence:
            continue

        heading_match = HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            raw_title = TRAILING_HASH_RE.sub("", heading_match.group(2).strip())
            raw_headings.append((idx, level, raw_title))

    sections: list[HeadingSection] = []
    total_lines = len(lines)
    for i, (start_line, level, raw_title) in enumerate(raw_headings):
        end_line = total_lines
        for next_line, next_level, _ in raw_headings[i + 1:]:
            if next_level <= level:
                end_line = next_line
                break
        clean = normalize_title(raw_title)
        num_match = HEADING_NUMBER_RE.match(clean)
        number = num_match.group(1) if num_match else None
        sections.append(
            HeadingSection(
                index=i,
                level=level,
                raw_title=raw_title,
                clean_title=clean,
                number=number,
                start_line=start_line,
                end_line=end_line,
            )
        )
    return sections


def resolve_selector(selector: str, sections: Sequence[HeadingSection]) -> HeadingSection:
    """Сопоставляет один селектор ровно одному разделу или выбрасывает ValueError."""
    query = selector.strip()
    if not query:
        raise ValueError("Пустой селектор раздела")

    num_sel = NUMBER_SELECTOR_RE.match(query)
    if num_sel:
        wanted_num = num_sel.group(1)
        matches = [s for s in sections if s.number == wanted_num]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            details = ", ".join(f"L{s.start_line + 1} '{s.raw_title}'" for s in matches)
            raise ValueError(f"Неоднозначный номер раздела '{selector}': {details}")
        raise ValueError(f"Раздел с номером '{selector}' не найден")

    norm_query = normalize_title(query).casefold()

    # 1. Точное совпадение полного заголовка или заголовка без номера
    exact = [
        s for s in sections
        if s.clean_title.casefold() == norm_query
        or strip_leading_number(s.clean_title).casefold() == norm_query
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        details = ", ".join(f"L{s.start_line + 1} '{s.raw_title}'" for s in exact)
        raise ValueError(f"Неоднозначный заголовок '{selector}': {details}")

    # Для ручного поиска допускаем однозначный префикс или часть заголовка.
    prefix = [
        s for s in sections
        if s.clean_title.casefold().startswith(norm_query)
        or strip_leading_number(s.clean_title).casefold().startswith(norm_query)
    ]
    if len(prefix) == 1:
        return prefix[0]
    if len(prefix) > 1:
        details = ", ".join(f"L{s.start_line + 1} '{s.raw_title}'" for s in prefix)
        raise ValueError(f"Неоднозначный префикс заголовка '{selector}': {details}")

    # 3. Вхождение подстроки
    substr = [s for s in sections if norm_query in s.clean_title.casefold()]
    if len(substr) == 1:
        return substr[0]
    if len(substr) > 1:
        details = ", ".join(f"L{s.start_line + 1} '{s.raw_title}'" for s in substr)
        raise ValueError(f"Неоднозначный селектор '{selector}': {details}")

    raise ValueError(f"Раздел '{selector}' не найден")


def merge_line_spans(spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Объединяет пересекающиеся и смежные диапазоны строк в порядке документа."""
    if not spans:
        return []
    sorted_spans = sorted(spans, key=lambda item: (item[0], item[1]))
    merged: list[tuple[int, int]] = [sorted_spans[0]]
    for start, end in sorted_spans[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def find_preamble_end(lines: Sequence[str], sections: Sequence[HeadingSection]) -> int:
    """Возвращает конец вводной части документа (до первого заголовка уровня >= 2)."""
    for sec in sections:
        if sec.level >= 2:
            return sec.start_line
    return len(lines)


def format_toc(lines: Sequence[str], sections: Sequence[HeadingSection]) -> str:
    """Формирует компактное оглавление с номерами строк и объёмом разделов."""
    out: list[str] = []
    for sec in sections:
        hashes = "#" * sec.level
        char_count = sum(len(lines[i]) + 1 for i in range(sec.start_line, sec.end_line))
        out.append(f"L{sec.start_line + 1:4d}: {hashes} {sec.raw_title} ({char_count} симв.)")
    return "\n".join(out)


def extract_markdown_sections(
    text: str,
    selectors: Sequence[str],
    include_preamble: bool = False,
) -> str:
    """Извлекает запрошенные разделы из текста Markdown дословно без дублей."""
    lines = text.splitlines()
    sections = parse_markdown_sections(lines)
    if not sections and selectors:
        raise ValueError("В документе не найдено ни одного заголовка Markdown")

    spans: list[tuple[int, int]] = []
    if include_preamble:
        preamble_end = find_preamble_end(lines, sections)
        if preamble_end > 0:
            spans.append((0, preamble_end))

    for sel in selectors:
        matched = resolve_selector(sel, sections)
        spans.append((matched.start_line, matched.end_line))

    return render_sections(lines, merge_line_spans(spans))


def render_sections(lines: Sequence[str], spans: Sequence[tuple[int, int]]) -> str:
    blocks: list[str] = []
    for start, end in spans:
        chunk = "\n".join(lines[start:end]).rstrip()
        if chunk:
            blocks.append(chunk)
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def load_profiles():
    config = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("Ожидается объект JSON в profiles.json")
    for key in ("tasks", "roles", "cycle"):
        if not isinstance(config.get(key), dict) or not config[key]:
            raise ValueError(f"Нет набора {key} в {CONFIG.name}")
    if not all(config["roles"].values()) or not all(config["cycle"].values()):
        raise ValueError("У каждой роли должен быть непустой набор разделов обоих документов")
    if config["roles"].keys() != config["cycle"].keys() or config["tasks"].keys() & config["roles"].keys():
        raise ValueError("Проверьте имена ролей в roles и cycle и их отличие от tasks")
    groups = [config.get("common"), config.get("main")]
    for key in ("tasks", "roles", "cycle"):
        groups.extend(config[key].values())
    if not all(isinstance(group, list) and all(isinstance(x, str) and x.strip() for x in group)
               for group in groups) or not config["common"] or not config["main"]:
        raise ValueError("Профили должны содержать списки заголовков, common и main обязательны")
    return config


def profile_selection(text, config, profiles, loaded=(), cycle=False):
    """Точное совпадение заголовков. Вычитаем уже прочитанные строки, включая вложенные."""
    lines = text.splitlines()
    sections = parse_markdown_sections(lines)

    def numbers(names):
        titles = set(config["common"]) if not cycle else set()
        for name in names:
            if name in config["tasks"]:
                if not cycle:
                    titles.update(config["main"])
                    titles.update(config["tasks"][name])
            elif name in config["roles"]:
                titles.update(config["cycle" if cycle else "roles"][name])
            else:
                raise ValueError(f"Неизвестный профиль {name}")
        selected = set()
        if titles:
            selected.update(range(find_preamble_end(lines, sections)))
        for title in sorted(titles):
            matches = [s for s in sections if s.clean_title == normalize_title(title)]
            if len(matches) != 1:
                raise ValueError(f"Для заголовка «{title}» найдено разделов: {len(matches)}")
            selected.update(range(matches[0].start_line, matches[0].end_line))
        return selected

    selected = numbers(profiles)
    if loaded:
        selected -= numbers(loaded)
    return render_sections(lines, merge_line_spans([(i, i + 1) for i in selected]))


def read_profiles(config, profiles, loaded):
    result = []
    for path, cycle in (("PROJECT.md", False), ("docs/stage-cycle.md", True)):
        if cycle and not any(name in config["roles"] for name in profiles):
            continue
        text = (ROOT / path).read_text(encoding="utf-8-sig")
        try:
            output = profile_selection(text, config, profiles, loaded, cycle)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if output:
            result.append(output)
    return "\n".join(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, help="Markdown для ручного выбора")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--profile", nargs="+", help="профили задач или роли из profiles.json")
    modes.add_argument("--check", action="store_true", help="сверить профили с документами проекта")
    modes.add_argument("--toc", action="store_true", help="показать оглавление")
    modes.add_argument("--sections", "-s", nargs="+", help="номера или заголовки разделов")
    parser.add_argument("--loaded", nargs="+", help="исключить уже прочитанные профили")
    parser.add_argument("--preamble", action="store_true", help="добавить введение к --sections")
    parser.add_argument("--lines", nargs=2, type=int, metavar=("ОТ", "ДО"), help="строки результата включительно")
    args = parser.parse_args(argv)
    if bool(args.path) != bool(args.toc or args.sections):
        parser.error("путь к документу нужен только для --toc и --sections")
    if args.loaded and not args.profile or args.preamble and not args.sections:
        parser.error("--loaded требует --profile, --preamble требует --sections")
    try:
        if args.check or args.profile:
            config = load_profiles()
            if args.check:
                profiles = [*config["tasks"], *config["roles"]]
                read_profiles(config, profiles, [])
                output = f"Проверено профилей: {len(profiles)}. Заголовки найдены.\n"
            else:
                output = read_profiles(config, args.profile, args.loaded or [])
        else:
            text = args.path.read_text(encoding="utf-8-sig")
            if args.toc:
                lines = text.splitlines()
                output = format_toc(lines, parse_markdown_sections(lines)) + "\n"
            else:
                output = extract_markdown_sections(text, args.sections, args.preamble)
        if args.lines:
            start, end = args.lines
            if start < 1 or end < start:
                parser.error("нумерация с 1, конец диапазона не раньше начала")
            output = "".join(output.splitlines(keepends=True)[start - 1:end])
        sys.stdout.write(output)
        return 0
    except (ValueError, OSError) as exc:
        print(f"Ошибка чтения: {exc}. Прочитайте разрешённый документ целиком.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
