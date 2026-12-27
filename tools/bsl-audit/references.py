"""Сверка явных объявлений публичного API с индексом. Файлы не изменяются."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

IDENT = r"[^\W\d]\w*"
BEGIN = re.compile(rf"<!--\s*bsl-audit:begin\s+({IDENT})\s*-->")
END = "<!-- bsl-audit:end -->"
SIGNATURE = re.compile(
    rf"(?:(Асинх|Async)\s+)?(?:(Функция|Function|Процедура|Procedure)\s+)?"
    rf"({IDENT})\s*\((.*)\)\s*(Экспорт|Export)?", re.I)
PARAM = re.compile(rf"(?:(Знач|Val)\s+)?({IDENT})(?:\s*=\s*(.+))?", re.I)
NON_PUBLIC = {"служебныйпрограммныйинтерфейс", "служебныепроцедурыифункции",
              "устаревшиепроцедурыифункции"}
CONTEXT = {"server", "managed_client", "ordinary_client", "external_connection",
           "server_call", "global"}
KIND = {"функция": "function", "процедура": "procedure",
        "function": "function", "procedure": "procedure"}


def _validate(config):
    keys = {"source", "coverage", "modules", "files", "index", "exclude"}
    if not isinstance(config, dict) or set(config) - keys:
        raise ValueError("Неизвестная настройка справочника")
    if not isinstance(config.get("source"), str) or not config["source"].strip():
        raise ValueError("Требуется имя источника справочника")
    if config.get("coverage") not in ("full", "listed"):
        raise ValueError("Нужен охват full или listed")
    for key in ("files", "modules"):
        if key == "modules" and key not in config:
            continue
        values = config.get(key)
        if (not isinstance(values, list) or not values
                or not all(isinstance(s, str) and s.strip() for s in values)
                or len({s.casefold() for s in values}) != len(values)):
            raise ValueError(f"{key} должен быть непустым списком строк без повторов")
    if any(not re.fullmatch(IDENT, x) for x in config.get("modules", [])):
        raise ValueError("Ожидалось имя общего модуля")
    reasons = config.get("exclude", {})
    if not isinstance(reasons, dict) or not all(
        isinstance(k, str) and re.fullmatch(rf"{IDENT}\.{IDENT}", k)
        and isinstance(v, str) and v.strip() for k, v in reasons.items()
    ):
        raise ValueError("В exclude требуются Модуль.Метод и причина исключения")
    if reasons and config["coverage"] != "full":
        raise ValueError("exclude применяется только при полном охвате")


def _local(root, directory, name):
    if (not isinstance(name, str) or not name or Path(name).is_absolute()
            or "\0" in name or "\\" in name or ":" in name):
        raise ValueError("Ожидался относительный путь к справочнику")
    try:
        path = (directory / name).resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError("Не удалось разрешить путь к справочнику") from error
    if not path.is_relative_to(root) or path.suffix.casefold() != ".md":
        raise ValueError("Ожидался Markdown внутри проекта")
    return path


def _visible(text):
    """Сохраняем координаты. Примеры в ограждённых и отступных блоках пропускаем."""
    fence = None
    comment = False
    for line in text.splitlines():
        if fence:
            if re.fullmatch(fence, line):
                fence = None
        elif comment or (line.lstrip().startswith("<!--") and
                         not line.lstrip().startswith("<!-- bsl-audit:")):
            comment = "-->" not in line
        elif line.startswith(("    ", "\t")):
            pass
        elif match := re.match(r"^ {0,3}(`{3,}|~{3,})", line):
            marker = match[1]
            fence = rf" {{0,3}}{marker[0]}{{{len(marker)},}}\s*"
        else:
            yield line.strip()
            continue
        yield ""


def _anchors(lines):
    ids = set()
    for line in lines:
        if heading := re.match(r"^#{1,6}\s+(.+)", line):
            title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading[1])
            slug = re.sub(r"[^\w -]", "", title.casefold()).replace(" ", "-")
            suffix = 0
            name = slug
            while name in ids:
                suffix += 1
                name = f"{slug}-{suffix}"
            ids.add(name)
        ids.update(re.findall(r'<a\s+(?:id|name)="([^"]+)"', line))
    return ids


def _documents(root, cfg, add):
    files = [_local(root, root, s) for s in cfg["files"]]
    index = _local(root, root, cfg["index"]) if "index" in cfg else None
    if len(set(files)) != len(files):
        raise ValueError("Повтор одного файла в справочнике")
    linked, cache = set(), {}

    def read(path):
        if path not in cache:
            try:
                cache[path] = (list(_visible(path.read_text(encoding="utf-8-sig")))
                               if path.is_file() else None)
            except (OSError, UnicodeError):
                cache[path] = None
        return cache[path]

    for path in dict.fromkeys([*files, *([index] if index else [])]):
        lines = read(path)
        location = str(path.relative_to(root))
        if lines is None:
            add("unverified", f"Не удалось прочитать {location}", path=location)
            continue
        for line, text in enumerate(lines, 1):
            # Проверяем локальные ссылки Markdown, без сети и чтения вложений.
            text = re.sub(r"`[^`]*`", "", text)
            for url in re.findall(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)", text):
                target, _, anchor = url.partition("#")
                if re.match(r"^[A-Za-z][\w+.-]*:|^//", target):
                    continue
                target = unquote(target.split("?")[0])
                if target and not target.casefold().endswith(".md"):
                    continue
                try:
                    dest = _local(root, path.parent, target) if target else path
                except (ValueError, RuntimeError, OSError):
                    add("link", f"Недопустимый путь {url}", path=location, line=line)
                    continue
                if path == index:
                    linked.add(dest)
                contents = read(dest)
                if contents is None or (anchor and unquote(anchor) not in _anchors(contents)):
                    add("link", f"Не найдена цель ссылки {url}", path=location, line=line)
    if index and read(index) is not None:
        for missing in sorted(set(files) - linked - {index}):
            add("orphan", f"Нет ссылки на {missing.relative_to(root)} из индекса",
                path=str(index.relative_to(root)))
    return {str(p.relative_to(root)): read(p) for p in files}


LIST_CALL = re.compile(rf"`(?:({IDENT})\.)?({IDENT}\s*\([^`]*\))`")


def _declarations(lines, invalid, listed, skip):
    """В перечне БСП берём только группу сигнатур в начале пункта."""
    start = None
    table = None
    examples = None
    for number, text in enumerate(lines, 1):
        if text.startswith("<!-- bsl-audit:"):
            table = None
            if text == END and start:
                block = [s for s in lines[start:number-1] if s]
                if (len(block) == 2 and block[0].startswith("`") and block[0].endswith("`")
                        and block[1].startswith("Контекст:")):
                    yield start, module, block[0][1:-1], block[1].partition(":")[2].strip()
                else:
                    invalid(start, module)
                start = None
            elif match := BEGIN.fullmatch(text):
                if start:
                    invalid(start, module)
                start, module = number, match[1]
            else:
                invalid(number)
            continue
        if start:
            continue
        if heading := re.match(r"^(#{1,6})\s+(.+)", text):
            depth = len(heading[1])
            if examples is None or depth <= examples:
                examples = depth if re.match(r"Пример(?:ы)?\b|Антипаттерны\b", heading[2], re.I) else None
        if examples:
            table = None
            continue
        if not text.startswith("|"):
            table = None
            if listed and text.startswith(("- ", "* ", "+ ")):
                tail = text[2:].lstrip()
                while call := LIST_CALL.match(tail):
                    if call[1]:
                        yield number, call[1], call[2], None
                    else:
                        skip(number)
                    separator = re.match(r"\s*/\s*", tail[call.end():])
                    if not separator:
                        break
                    tail = tail[call.end()+separator.end():]
            continue
        columns = [s.strip() for s in text.strip("|").split("|")]
        if columns[0] == "Метод" and len(columns) == 2:
            table = columns[1]
        elif listed and table and table != "Модуль":
            if call := LIST_CALL.fullmatch(columns[0]):
                if call[1]:
                    yield number, call[1], call[2], None
                else:
                    skip(number)
        elif table == "Модуль" and not all(re.fullmatch(r":?-{3,}:?", c) for c in columns):
            if (len(columns) != 2 or not re.fullmatch(r"`[^`]+`", columns[0])
                    or not re.fullmatch(rf"`{IDENT}`(?:\s*,\s*`{IDENT}`)*", columns[1])):
                invalid(number)
                continue
            for name in re.findall(rf"`({IDENT})`", columns[1]):
                yield number, name, columns[0][1:-1], None
    if start:
        invalid(start, module)


def _signature(text, strict):
    match = SIGNATURE.fullmatch(text)
    if not match or (strict and (not match[2] or not match[5])):
        raise ValueError
    kind = KIND.get((match[2] or "").casefold())
    rest = match[4].strip()
    parts, params, pos, quoted = [], [], 0, False
    for i, char in enumerate(rest):
        if char == '"':
            quoted = not quoted
        if char == "," and not quoted:
            parts.append(rest[pos:i].strip())
            pos = i + 1
    if quoted:
        raise ValueError
    if rest:
        parts.append(rest[pos:].strip())
    short = bool(parts and parts[-1] in ("...", "…"))
    if short:
        parts.pop()
    for part in parts:
        param = PARAM.fullmatch(part)
        if not param:
            raise ValueError
        params.append(dict(name=param[2], by_value=bool(param[1]), default=param[3]))
    return match[3], kind, bool(match[1]), params, short


def _value(value):
    if value is None or value.startswith('"'):
        return value
    return value.casefold()


def _block(module, method):
    """Предложение для одного блока. Окружающий авторский текст остаётся в файле."""
    if not method["context"] or method.get("guards"):
        return None
    params = []
    for p in method["parameters"]:
        text = ("Знач " if p["by_value"] else "") + p["name"]
        if p["default"] is not None:
            text += " = " + p["default"]
        params.append(text)
    head = ("Асинх " if method["async"] else "") + (
        "Функция" if method["kind"] == "function" else "Процедура")
    signature = f"{head} {method['name']}({', '.join(params)}) Экспорт"
    if any(x in signature for x in ("\r", "\n", "`")):
        return None
    return (f"<!-- bsl-audit:begin {module} -->\n`{signature}`\n"
            f"Контекст: {', '.join(method['context'])}\n{END}")


def _compare(method, parsed, context, report):
    _, kind, is_async, params, short = parsed
    strict = context is not None
    if kind and kind != method["kind"]:
        report("kind", "Расходится вид метода (процедура или функция)")
    if (strict or is_async) and is_async != method["async"]:
        report("async", "Расходится признак Асинх")
    if strict:
        values = {s.strip() for s in context.split(",")}
        if not method["context"] or not values <= CONTEXT:
            report("unverified", "Неизвестный контекст исполнения")
        elif values != set(method["context"]):
            report("context", f"В исходнике контекст {', '.join(method['context'])}, в справочнике {context}")
    if short:
        report("unverified", "Сокращённая сигнатура, проверен только указанный префикс")
    expected = method["parameters"]
    if len(params) > len(expected) or (not short and len(expected) != len(params)):
        report("arity", f"В исходнике параметры {[x['name'] for x in expected]}, "
               f"в справочнике {[x['name'] for x in params]}")
    for i, (src, doc) in enumerate(zip(expected, params), 1):
        if src["name"].casefold() != doc["name"].casefold():
            report("parameter", f"Параметр {i} в исходнике {src['name']}, в справочнике {doc['name']}")
        if (strict or doc["by_value"]) and src["by_value"] != doc["by_value"]:
            report("by_value", f"У параметра {i} расходится признак Знач")
        if (src["default"] is None) != (doc["default"] is None):
            report("required", f"У параметра {i} расходится обязательность")
        elif _value(src["default"]) != _value(doc["default"]):
            report("default", f"Параметр {i} в исходнике по умолчанию {src['default']}, "
                   f"в справочнике {doc['default']}")


def is_public(method):
    regions = {s.casefold() for s in method["regions"]}
    return method["export"] and "программныйинтерфейс" in regions and not regions & NON_PUBLIC


def _api_view(m):
    """Области соседа повреждённого метода, восстановленные индексатором. Тело остаётся isolated."""
    if m["status"] == "isolated" and "api_regions" in m and not m["api_guards"]:
        return dict(m, regions=m["api_regions"], status="ok")
    return m


def host_api(module, m):
    view = _api_view(m)
    return ((module["status"] == "ok" or view is not m)
            and view["status"] == "ok" and is_public(view))


def _audit(root, cfg, modules, methods, coverage):
    results = []
    source = cfg["source"]
    full = cfg["coverage"] == "full"

    def add(kind, message, **extra):
        results.append(dict(kind=kind, source=source, message=message, **extra))

    docs = _documents(root, cfg, add)
    available = {m["name"].casefold(): m for m in modules
                 if m["kind"] == "CommonModule" and m["id"].startswith(source + ":")}
    if not available:
        add("unverified", f"Нет исходников общих модулей источника {source}")
    selected = {s.casefold() for s in cfg.get("modules", [])} or set(available)
    exclude = {key.casefold() for key in cfg.get("exclude", {})}
    if available:
        for key in sorted(selected - available.keys()):
            add("module", f"Общий модуль {key} отсутствует в источнике {source}")
    scope = {}
    for key in sorted(selected & available.keys()):
        module = available[key]
        scope[module["id"]] = key
        if full and module["status"] != "ok":
            add("unverified", f"Неполный разбор модуля {module['name']}", source_path=module["path"])
    by_name = defaultdict(list)
    for m in methods:
        if m["module"] in scope:
            by_name[scope[m["module"]] + "." + m["name"].casefold()].append(m)
    for name in cfg.get("exclude", {}):
        key = name.split(".")[0].casefold()
        if key not in selected or (key in available and available[key]["status"] == "ok"
                                   and name.casefold() not in by_name):
            add("stale_exclusion", f"Исключение {name} вне охвата или метод удалён")
    seen = set()
    unknown_modules = set()
    unreadable = []
    for path, lines in docs.items():
        checked = short = skipped = 0
        headings = {}
        section = (1, "Начало документа")
        for i, text in enumerate(lines or (), 1):
            if title := re.match(r"^#{1,6}\s+(.+)", text):
                section = (i, title[1])
            headings[i] = section
        sections = {}

        def skip(line):
            nonlocal skipped
            skipped += 1
            heading, title = headings[line]
            row = sections.setdefault(heading, dict(title=title, line=line, skipped=0))
            row["skipped"] += 1

        def invalid(line, module=None):
            nonlocal skipped
            skipped += 1
            if module:
                # У блока без корректной строки контекста часто ещё известно имя метода.
                title = lines[line].strip("`") if line < len(lines) else ""
                if lines[line-1].startswith("<!--") and (match := SIGNATURE.fullmatch(title)):
                    seen.add(f"{module}.{match[3]}".casefold())
                else:
                    unknown_modules.add(module.casefold())
            note = f" модуля {module}" if module else " без указания модуля"
            add("unverified", "Не удалось разобрать объявление API" + note, path=path, line=line)

        if lines is None:
            unreadable.append(path)
        for line, module_name, text, context in _declarations(lines or [], invalid, not full, skip):
            key = module_name.casefold()
            if "modules" in cfg and key not in selected:
                continue
            if not available:
                skipped += 1
                continue
            try:
                parsed = _signature(text, context is not None)
            except ValueError:
                invalid(line, module_name)
                continue
            label = module_name + "." + parsed[0]
            fq = label.casefold()
            position = dict(path=path, line=line)
            if key not in available:
                skipped += 1
                add("module", f"Нет модуля {module_name} в источнике {source}", **position)
                continue
            if fq in seen and context is not None:
                add("duplicate", f"{label} повторно объявлен в справочнике", **position)
            seen.add(fq)
            items = by_name.get(fq, [])
            view = _api_view(items[0]) if len(items) == 1 else None
            if view is not None and view is not items[0]:
                items = [view]
            elif available[key]["status"] != "ok":
                skipped += 1
                if not full:
                    add("unverified", f"Неполный разбор модуля {module_name}", **position)
                continue
            if not items:
                skipped += 1
                add("unknown_method", f"{label} отсутствует в индексе методов", **position)
                continue
            if len(items) != 1 or items[0]["status"] != "ok" or items[0].get("guards"):
                skipped += 1
                add("unverified", f"{label} имеет условное или неоднозначное объявление", **position)
                continue
            method = items[0]
            position.update(method=method["id"], source_path=method["path"], source_line=method["line"])
            if not is_public(method):
                skipped += 1
                add("not_public", f"{label} не входит в публичный API", **position)
                continue

            def report(kind, message):
                add(kind, f"{label}. {message}", **position,
                    suggestion=_block(available[key]["name"], method))

            checked += 1
            short += int(parsed[-1])
            _compare(method, parsed, context, report)
        if available:
            for sec in sections.values():
                add("unverified", f"Раздел «{sec['title']}». Без явного модуля пропущено "
                    f"{sec['skipped']} записей", path=path, line=sec["line"])
        if coverage is not None:
            note = (f"{path} ({source}). Сверено {checked}, из них сокращённых {short}, "
                    f"пропущено {skipped}" if lines is not None else f"{path} ({source}). Файл недоступен")
            coverage.append(dict(message=note, source=source, path=path, checked=checked,
                                 short=short, skipped=skipped, sections=list(sections.values())))
    if not full and not seen and not results:
        add("unverified", "В выбранной области справочника не найдено объявлений API")
    if full:
        uncertain = set()
        for fq, items in by_name.items():
            if fq in seen or fq in exclude:
                continue
            method = items[0]
            module = available[scope[method["module"]]]
            if scope[method["module"]] in unknown_modules:
                continue
            if module["status"] != "ok":
                view = _api_view(method)
                if len(items) != 1 or view is method:
                    continue
                method, items = view, [view]
            if all(item["status"] == "ok" and not is_public(item) for item in items):
                continue
            if len(items) != 1 or method["status"] != "ok" or method.get("guards"):
                add("unverified", f"Неоднозначный охват {fq}", source_path=method["path"],
                    source_line=method["line"])
            elif unreadable:
                uncertain.add(module["name"])
            elif is_public(method):
                add("missing", f"В справочнике нет {module['name']}.{method['name']}",
                    method=method["id"], source_path=method["path"], source_line=method["line"],
                    suggestion=_block(module["name"], method))
        if uncertain:
            for issue in results:
                if issue.get("path") in unreadable:
                    issue["message"] += ". Не подтверждена полнота по модулям " + ", ".join(sorted(uncertain))
    return results


def check(root: Path, configs: list[dict], modules: list[dict], methods: list[dict],
          coverage: list[dict] | None = None) -> list[dict]:
    """Проверяет все справочники. Пути настроек отсчитываются от корня проекта."""
    if not isinstance(configs, list):
        raise ValueError("Ожидался список справочников")
    results = []
    for cfg in configs:
        _validate(cfg)
        results.extend(_audit(root.resolve(), cfg, modules, methods, coverage))
    return results
