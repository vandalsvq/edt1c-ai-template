"""Индекс BSL. Дерево и исходный текст живут только до разбора модуля."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree

from grammar import make_parser


_DEFINITIONS = {"procedure_definition": "procedure", "function_definition": "function"}
# Независимый контроль состава дерева. На строках продолжения литерала стоит |.
_DECL = re.compile(
    r"^[ \t]*(?:(Асинх|Async)[ \t]+)?(Процедура|Функция|Procedure|Function)[ \t]+(\w+)",
    re.I,
)
_END = re.compile(r"^[ \t]*(КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b", re.I)
_FLAGS = {
    "server": "server",
    "clientManagedApplication": "managed_client",
    "clientOrdinaryApplication": "ordinary_client",
    "externalConnection": "external_connection",
    "serverCall": "server_call",
    "global": "global",
}
_DIRECTIVES = {
    "наклиенте": ["managed_client"],
    "atclient": ["managed_client"],
    "насервере": ["server"],
    "atserver": ["server"],
    "насерверебезконтекста": ["server"],
    "atservernocontext": ["server"],
    "наклиентенасервере": ["server", "managed_client"],
    "atclientatserver": ["server", "managed_client"],
    "наклиентенасерверебезконтекста": ["server", "managed_client"],
    "atclientatservernocontext": ["server", "managed_client"],
}


def _hash(value):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def _text(node):
    return node.text.decode()


def _context(path, issues):
    try:
        if path.is_symlink():
            raise ValueError("символическая ссылка")
        data = path.read_bytes()
        if b"<!DOCTYPE" in data.upper() or b"\x00" in data:
            raise ValueError("неподдерживаемая кодировка или DTD")
        root = ElementTree.fromstring(data)
        if root.tag.split("}")[-1] != "CommonModule":
            raise ValueError("ожидался CommonModule")
        props = {child.tag.split("}")[-1]: (child.text or "").strip() for child in root}
        # macOS отдаёт имена каталогов в NFD, а в .mdo имя хранится в NFC.
        if unicodedata.normalize("NFC", props.get("name", path.stem)) != unicodedata.normalize("NFC", path.stem):
            raise ValueError("имя общего модуля расходится с каталогом")
        return [flag for key, flag in _FLAGS.items() if props.get(key) in ("true", "1")]
    except (OSError, ValueError, LookupError, ElementTree.ParseError) as error:
        issues.append(f"{path.name}: неизвестен контекст модуля ({error})")
        return []


def _module(path, root, source):
    rel = path.relative_to(root)
    common = len(rel.parts) == 3 and rel.parts[0] == "CommonModules" and rel.name == "Module.bsl"
    kind = "CommonModule" if common else path.stem
    issues = []
    name = path.parent.name if common else rel.with_suffix("").as_posix()
    name = unicodedata.normalize("NFC", name)
    identity = f"CommonModule.{name}" if common else name
    return {
        "id": f"{source}:{identity}", "path": rel.as_posix(), "kind": kind, "name": name,
        "status": "ok", "issues": issues,
        "context": _context(path.with_name(path.parent.name + ".mdo"), issues) if common else [],
    }


def _definitions(parent, regions=(), guards=()):
    """Области 0.1.7 вложены. В #Иначе сохраняем также все предыдущие условия."""
    annotations, comments = [], []
    last_line = -1
    nodes = iter(parent.named_children)
    branch = []
    for node in nodes:
        kind = node.type
        if node.start_point.row > last_line + 1:
            comments = []
        last_line = node.end_point.row
        if kind == "line_comment":
            if not node.prev_sibling or node.prev_sibling.end_point.row < node.start_point.row:
                comments.append(_text(node)[2:].strip())
            continue
        if kind in ("PREPROC_IF_KEYWORD", "PREPROC_ELSIF_KEYWORD"):
            parts = [_text(node)]
            for item in nodes:
                if item.type != "line_comment":
                    parts.append(_text(item))
                if item.type == "THEN_KEYWORD":
                    break
            branch.append(" ".join(parts))
        elif kind == "PREPROC_ELSE_KEYWORD":
            branch.append(_text(node))
        elif kind == "preprocessor":
            first = node.named_children[0].type
            if first == "annotation":
                annotations.append(_text(node))
                continue
            if first == "PREPROC_REGION_KEYWORD":
                name = _text(node.child_by_field_name("name"))
                yield from _definitions(node, regions + (name,), guards + tuple(branch))
            elif first == "PREPROC_IF_KEYWORD":
                yield from _definitions(node, regions, guards + tuple(branch))
        elif kind in _DEFINITIONS:
            yield node, list(regions), list(guards) + branch, annotations, "\n".join(comments)
        annotations, comments = [], []


def _parameter(node):
    default = node.child_by_field_name("def")
    return {
        "name": _text(node.child_by_field_name("name")),
        "by_value": node.child_by_field_name("val") is not None,
        "default": _text(default) if default else None,
    }


def _tokens(node, aliases, calls, constructors, keywords):
    """Имена свойств, типов и вызовов не подменяем даже при совпадении с параметром."""
    stack = [node]
    while stack:
        item = stack.pop()
        kind = item.type
        if kind == "line_comment":
            continue
        if kind == "var_statement":
            for ident in item.children_by_field_name("var_name"):
                aliases[_text(ident).casefold()] = f"$v{len(aliases)}"
        if kind == "new_expression" and (target := item.child_by_field_name("type")):
            constructors.append(_text(target))
        if kind == "method_call":
            calls.append(_text(item.child_by_field_name("name")))
        if kind != "string" and item.child_count:
            stack.extend(reversed(item.children))
            continue
        value = _text(item)
        if kind in ("identifier", "property", "operator") or kind.endswith("_KEYWORD"):
            value = value.casefold()
        if kind.endswith("_KEYWORD"):
            keywords.add(value)
        normalized = value
        if kind == "identifier" and item.parent.type not in ("method_call", "new_expression", "preprocessor"):
            normalized = aliases.get(value, value)
        yield value, normalized


def _record(module, source, lines, node, regions, guards, directives, doc, *, offset=0, status="ok"):
    name = _text(node.child_by_field_name("name"))
    params = node.child_by_field_name("parameters")
    parameters = [_parameter(p) for p in params.children_by_field_name("parameter")]
    kind = _DEFINITIONS[node.type]
    asynchronous = node.children[0].type == "ASYNC_KEYWORD"
    export = node.child_by_field_name("export")
    signature = [kind, asynchronous, bool(export), parameters]
    aliases = {p["name"].casefold(): f"$p{i}" for i, p in enumerate(parameters)}
    context = module["context"] if status == "ok" else []
    for directive in directives:
        context = _DIRECTIVES.get(directive[1:].casefold(), context)
    identity = module["id"] + "." + name
    if guards:
        identity += "@" + _hash([g.casefold() for g in guards])[:16]
    tokens, normalized, statements, calls, constructors = [], [], [], [], []
    keywords = set()
    occupied = set()
    for part in node.children[:-1]:
        if part.start_byte < (export or params).end_byte or part.type == "line_comment":
            continue
        start = offset + part.start_point.row
        stop = offset + part.end_point.row + 1
        occupied.update(range(start, stop))
        position = len(normalized)
        for value, alias in _tokens(part, aliases, calls, constructors, keywords):
            tokens.append(value)
            normalized.append(alias)
        # Условный блок включаем целиком. Иначе цепочка операторов по обе стороны
        # от #Если ложно совпадёт с последовательным выполнением без условия.
        if part.is_named:
            statements.append([start + 1, stop, _hash(normalized[position:])])
    count = sum(bool(t) and not t.startswith("//") for t in (lines[i].strip() for i in occupied))
    return {
        "id": identity, "module": module["id"], "source": source, "path": module["path"],
        "name": name, "kind": kind, "export": bool(export), "async": asynchronous,
        "parameters": parameters, "regions": regions, "directives": directives, "guards": guards,
        "context": context, "doc": doc, "line": offset + node.start_point.row + 1,
        "end": offset + node.end_point.row + 1, "body_lines": count, "calls": calls, "constructors": constructors,
        "keywords": sorted(keywords), "statements": statements, "status": status,
        "hashes": {
            "body": _hash(tokens), "norm": _hash(normalized), "signature": _hash(signature),
            "context": _hash([status, context, regions, guards, directives]), "doc": _hash(doc),
        },
    }


def _recover(parser, module, source, lines, declarations):
    """Метод без окружения пригоден для сравнения тел, но не для сверки API."""
    for i, (start, header) in enumerate(declarations):
        stop = declarations[i + 1][0] if i + 1 < len(declarations) else len(lines)
        ends = [j for j in range(start, stop) if _END.match(lines[j])]
        name = header[3]
        if len(ends) == 1:
            end = ends[0]
            text = "\n".join(lines[start:end] + [lines[end][:_END.match(lines[end]).end()]])
            root = parser.parse(text.encode()).root_node
            if not root.has_error and root.named_child_count == 1:
                node = root.named_children[0]
                if (node.type in _DEFINITIONS and _text(node.child_by_field_name("name")) == name
                        and node.end_byte == root.end_byte):
                    yield _record(module, source, lines, node, [], [], [], "", offset=start, status="isolated")
                    continue
        module["issues"].append(f"Строка {start + 1}: не удалось надёжно разобрать {name}")
        yield {
            "id": module["id"] + "." + name, "module": module["id"], "source": source,
            "path": module["path"], "name": name, "line": start + 1, "end": stop,
            "kind": "function" if header[2].casefold() in ("функция", "function") else "procedure",
            "export": False, "async": bool(header[1]), "parameters": [], "regions": [],
            "directives": [], "guards": [], "context": [], "doc": "", "body_lines": 0,
            "calls": [], "constructors": [], "keywords": [], "statements": [], "status": "unsafe", "hashes": {},
        }


def _read(parser, path, module, source):
    try:
        if path.is_symlink():
            raise ValueError("символическая ссылка")
        text = path.read_text(encoding="utf-8-sig")
        if "\x00" in text:
            raise ValueError("нулевой байт")
    except (OSError, ValueError) as error:
        module["issues"].append(f"Ошибка чтения BSL: {error}")
        module["status"] = "unreadable"
        return []
    lines = text.split("\n")
    declarations = [(i, m) for i, line in enumerate(lines) if (m := _DECL.match(line))]
    root = parser.parse(text.encode()).root_node
    if not root.has_error:
        items = [_record(module, source, lines, *parts) for parts in _definitions(root)]
        if Counter(m["name"] for m in items) == Counter(h[3] for _, h in declarations):
            return items
        module["issues"].append("Состав дерева отличается от списка объявлений")
    else:
        module["issues"].append("Ошибка дерева BSL, выполнен отдельный разбор методов")
    module["status"] = "partial"
    items = list(_recover(parser, module, source, lines, declarations))
    if module["kind"] == "CommonModule":
        _recover_api(parser, lines, items)
    return items


def _recover_api(parser, lines, items):
    """Области соседей повреждённого метода для сверки API. Доверие к телам не меняем."""
    damaged = [m for m in items if m["status"] == "unsafe"]
    if not damaged:
        return
    masked = lines.copy()
    for m in damaged:
        start = m["line"] - 1
        ends = [i for i in range(start, m["end"]) if _END.match(lines[i])]
        if len(ends) != 1 or any(s.lstrip().startswith("#") for s in lines[start:ends[0]]):
            return
        for i in range(start + 1, ends[0]):
            masked[i] = ""
    root = parser.parse("\n".join(masked).encode()).root_node
    if root.has_error:
        return
    parts = list(_definitions(root))
    if [(n.start_point.row + 1, _text(n.child_by_field_name("name"))) for n, *_ in parts] != [
            (m["line"], m["name"]) for m in items]:
        return
    for m, (node, regions, guards, directives, _) in zip(items, parts):
        if m["status"] == "isolated" and node.end_point.row + 1 == m["end"]:
            m["api_regions"] = regions
            m["api_guards"] = guards + directives


def scan(root: Path, source: str, *, common_only=False):
    """Перебирает *.bsl из src в воспроизводимом порядке без перехода по ссылкам."""
    if not root.is_dir():
        raise NotADirectoryError(root)
    start = root / "CommonModules" if common_only else root
    if common_only and not start.exists():
        return
    if start.is_symlink() or not start.is_dir():
        raise NotADirectoryError(start)
    parser = make_parser()

    def fail(error):
        raise error

    for directory, dirs, filenames in os.walk(start, onerror=fail):
        dirs.sort()
        for filename in sorted(filenames):
            if not filename.lower().endswith(".bsl"):
                continue
            path = Path(directory) / filename
            module = _module(path, root, source)
            items = _read(parser, path, module, source)
            ids = Counter(m["id"].casefold() for m in items)
            for item in items:
                if ids[item["id"].casefold()] > 1:
                    module["status"] = "partial"
                    module["issues"].append(f"Неоднозначный адрес метода {item['id']}")
                    item["status"] = "unsafe"
                    item["hashes"] = {}
            yield module, items
