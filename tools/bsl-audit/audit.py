"""Локальный аудит рабочего дерева. В Git попадают только проектные решения и история."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

import duplicates
import grammar
import indexer
import references

STATE = Path("planning/bsl-audit")
NORMALIZATION = 1
ROLES = ("product", "reference", "tests")
# Параметры прежних версий: не ломаем запуск, но просим удалить.
OBSOLETE = ("every", "families")
CHECK_FIELDS = {"id", "reason", "basis", "members", "tests", "accepted_at"}


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def read(path, default=None):
    if path.is_symlink():
        raise ValueError(f"{path}: ожидался обычный файл")
    if default is not None and not path.exists():
        return default
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict) or type(value.get("schema")) is not int or value.get("schema") != 1:
        raise ValueError(f"{path}: неизвестная схема, автоматическая миграция отключена")
    return value


def settings(folder):
    cfg = read(folder / "config.json")
    if set(cfg) - {"schema", "sources", "references", "min_lines", "fragment_size", *OBSOLETE}:
        raise ValueError("Неизвестный параметр в config.json")
    cfg["obsolete"] = [key for key in OBSOLETE if cfg.pop(key, None) is not None]
    for key in ("min_lines", "fragment_size"):
        if type(cfg.get(key, 1)) is not int or cfg.get(key, 1) < 1:
            raise ValueError(f"{key} должен быть положительным целым")
    ids = set()
    if not isinstance(cfg.get("sources"), list):
        raise ValueError("Нужен список sources")
    for src in cfg["sources"]:
        if (not isinstance(src, dict) or set(src) != {"id", "root", "role"}
                or src["role"] not in ROLES
                or not isinstance(src["root"], str) or not src["root"].strip()
                or not isinstance(src["id"], str) or not re.fullmatch(r"[\w-]+", src["id"])
                or src["id"].casefold() in ids):
            raise ValueError("У источников нужны разные id, root и роль product, reference или tests")
        ids.add(src["id"].casefold())
    if not any(s["role"] == "product" for s in cfg["sources"]):
        raise ValueError("Нет источника product")
    if not isinstance(cfg.get("references", []), list):
        raise ValueError("references должен быть списком")
    return cfg


def git(root, *args):
    try:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    except FileNotFoundError:
        return None
    return p.stdout.decode("utf-8", "replace").rstrip("\n") if p.returncode == 0 else None


def baseline(root, history, full):
    if git(root, "rev-parse", "--show-prefix") != "":
        return dict(revision=None, dirty=True, baseline=None), None
    rev = git(root, "rev-parse", "--verify", "HEAD")
    prev = history["runs"][-1] if history["runs"] else {}
    base = prev.get("revision")
    changes = None
    if (not full and isinstance(base, str) and re.fullmatch("[a-f0-9]{40,64}", base)
            and not prev.get("dirty") and prev.get("normalization") == NORMALIZATION):
        changes = git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", base, "--")
    # Неотслеживаемые файлы тоже участвуют в анализе.
    extra = git(root, "ls-files", "-o", "--exclude-standard", "-z") if rev else None
    dirty = git(root, "status", "--porcelain", "--", ".", ":(exclude)planning/bsl-audit/history.json",
                ":(exclude)planning/bsl-audit/reports") if rev else None
    changed = None if changes is None else set((changes + "\0" + (extra or "")).split("\0"))
    return dict(revision=rev, dirty=bool(dirty) or dirty is None,
                baseline=base if changes is not None else None), changed


def source_path(root, src):
    if src["role"] == "reference" and (override := os.getenv("BSL_AUDIT_REFERENCE_" + src["id"].upper())):
        path = Path(override)
        if not path.is_absolute():
            raise ValueError("Для внешнего хоста нужен абсолютный путь к src")
        path = path.resolve()
        src["root"] = str(path)
        return path
    path = (root / src["root"]).resolve()
    if not path.is_relative_to(root) or Path(src["root"]).is_absolute():
        raise ValueError("В config.json нужны относительные пути внутри проекта. "
                         "Для внешнего хоста используйте BSL_AUDIT_REFERENCE_...")
    return path


def index(root, cfg, *, changed=None, out=None, roles=ROLES, product_common_only=False):
    """Индекс источников. Для быстрой сверки справочников хватает общих модулей."""
    data = dict(modules=[], product=[], host=[], tests=[], missing=[], counts=Counter())
    paths = {}
    for src in cfg["sources"]:
        path = source_path(root, src)
        if any(path.is_relative_to(other) or other.is_relative_to(path) for other in paths.values()):
            raise ValueError("Корни источников пересекаются")
        paths[src["id"]] = path
    for src in cfg["sources"]:
        role, path = src["role"], paths[src["id"]]
        if role not in roles:
            continue
        ref = role == "reference"
        common_only = ref or (product_common_only and role == "product")
        found = 0
        if path.is_dir():
            for module, methods in indexer.scan(path, src["id"], common_only=common_only):
                found += 1
                if role != "tests":
                    data["modules"].append(module)
                for m in methods:
                    if ref and not references.host_api(module, m):
                        continue
                    if role == "tests":
                        data["tests"].append(m)
                        continue
                    data["counts"][src["id"] + "/" + m["status"]] += 1
                    if role == "product":
                        rel = (path / m["path"]).relative_to(root)
                        m["changed_module"] = changed is None or rel.as_posix() in changed
                        if changed is not None and module["kind"] == "CommonModule":
                            metadata = rel.with_name(module["name"] + ".mdo")
                            m["changed_module"] |= metadata.as_posix() in changed
                    if out:
                        out.write(dump(m) + "\n")
                    if ref:
                        m.pop("statements")
                        data["host"].append(m)
                    else:
                        data["product"].append(m)
        if not found:
            if role == "product" and not common_only:
                raise ValueError(f"В источнике {src['id']} нет файлов BSL")
            data["missing"].append(src["id"])
    return data


def _owner(method):
    """Короткое имя владельца: общий модуль или объект метаданных из пути."""
    owner = method["module"].split(":", 1)[1]
    if owner.startswith("CommonModule."):
        return owner.split(".", 1)[1]
    parts = owner.split("/")
    return parts[1] if len(parts) > 1 else owner


def behavior(checks, methods, changes_known):
    """Обязательства парных тестов поведения: адреса существуют, изменённые участники видны."""
    if not isinstance(checks, list):
        raise ValueError("behavior_checks должен быть списком")
    by_id = {m["id"]: m for m in methods}
    short = defaultdict(list)
    for m in methods:
        short[_owner(m).casefold(), m["name"].casefold()].append(m["id"])
    results, ids = [], set()
    for check in checks:
        texts = lambda v: isinstance(v, list) and v and all(isinstance(s, str) and s.strip() for s in v)
        if (not isinstance(check, dict) or set(check) - CHECK_FIELDS
                or not all(isinstance(check.get(k), str) and check[k].strip() for k in ("id", "reason", "basis"))
                or not texts(check.get("members")) or not texts(check.get("tests"))
                or check["id"] in ids):
            raise ValueError("В behavior_checks нужны уникальный id, reason, basis и непустые members и tests")
        ids.add(check["id"])
        problems, manual, changed = [], [], []

        def resolve(address, label):
            if address in by_id:
                return by_id[address]
            match = re.fullmatch(rf"({references.IDENT})\.({references.IDENT})", address)
            if not match:
                # Макеты, скрипты OneScript и прочее вне индекса BSL сверяет человек.
                manual.append(address)
                return None
            found = short.get((match[1].casefold(), match[2].casefold()), [])
            if len(found) == 1:
                return by_id[found[0]]
            problems.append(f"{label} {address} " + ("не найден" if not found else "неоднозначен"))
            return None

        for address in check["members"]:
            m = resolve(address, "участник")
            if m and changes_known and m.get("changed_module"):
                changed.append(address)
        for address in check["tests"]:
            resolve(address, "тест")
        status = "broken" if problems else "changed" if changed else "ok"
        results.append(dict(id=check["id"], reason=check["reason"], members=check["members"],
                            tests=check["tests"], status=status, problems=problems,
                            manual=manual, changed=changed))
    return results


def save_history(folder, history):
    path = folder / "history.json"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, delete=False) as out:
        json.dump(history, out, ensure_ascii=False, indent=2)
        out.write("\n")
    Path(out.name).replace(path)


def load_history(folder):
    # Поле releases прежних версий сохраняем как есть, оно больше не используется.
    hist = read(folder / "history.json", {"schema": 1, "runs": []})
    runs = hist.get("runs")
    if not isinstance(runs, list):
        raise ValueError("Повреждена история аудитов")
    seen = set()
    for entry in runs:
        if (not isinstance(entry, dict) or entry.get("schema") != 1
                or not isinstance(entry.get("id"), str)
                or not re.fullmatch("[a-f0-9]{32}", entry["id"]) or entry["id"] in seen
                or entry.get("report") != f"reports/{entry['id']}.md"):
            raise ValueError("Некорректная запись завершённого аудита")
        seen.add(entry["id"])
    return hist


def directory(root):
    folder = (root / STATE).resolve()
    if folder != root / STATE:
        raise ValueError("Каталог состояния не должен быть ссылкой")
    return folder


def run(root, *, full=False):
    root = root.resolve()
    folder = directory(root)
    cfg = settings(folder)
    history = load_history(folder)
    registry = read(folder / "decisions.json")
    if registry.get("normalization") != NORMALIZATION or "decisions" not in registry:
        raise ValueError("Нужна сверка версии отпечатков решений")
    if set(registry) - {"schema", "normalization", "decisions", "behavior_checks"}:
        raise ValueError("Неизвестный раздел в decisions.json")
    workspace = Path(tempfile.mkdtemp(prefix="bsl-audit-"))
    try:
        return analyze(root, cfg, workspace, history, registry, full)
    except BaseException:
        # Только приватный каталог, созданный текущей попыткой, до выдачи пути.
        shutil.rmtree(workspace, ignore_errors=True)
        raise


def analyze(root, cfg, workspace, history, registry, full):
    info, changed = baseline(root, history, full)
    with (workspace / "methods.jsonl").open("w", encoding="utf-8") as out:
        data = index(root, cfg, changed=changed, out=out)
    product, host = data["product"], data["host"]
    today = date.today().isoformat()
    result = duplicates.analyze(product, registry["decisions"], today, cfg.get("min_lines", 8),
                                cfg.get("fragment_size", 4))
    by_id = {m["id"]: m for m in product}
    for c in result["candidates"]:
        c["changed"] = [k for k in c["members"] if by_id[k]["changed_module"]]
    result["behavior"] = behavior(registry.get("behavior_checks", []), product + data["tests"],
                                  changed is not None)
    result["coverage"] = []
    result["references"] = references.check(root, cfg.get("references", []), data["modules"],
                                            product + host, coverage=result["coverage"])
    result["modules"] = data["modules"]
    info.update(schema=1, id=uuid.uuid4().hex, grammar=grammar.VERSION, normalization=NORMALIZATION,
                time=datetime.now(timezone.utc).isoformat(), today=today,
                counts=data["counts"], missing=data["missing"], module_count=len(data["modules"]),
                reference_count=len(cfg.get("references", [])),
                candidate_count=len(result["candidates"]), alert_count=len(result["alerts"]),
                behavior_count=len(result["behavior"]), obsolete=cfg["obsolete"],
                reference_findings=len(result["references"]), sources=cfg["sources"])
    info["previous"] = history["runs"][-1]["id"] if history["runs"] else None
    result["root"] = str(root)
    result["run"] = info
    (workspace / "audit.json").write_text(dump(result) + "\n", encoding="utf-8")
    by_id.update({m["id"]: m for m in host})
    (workspace / "review.md").write_text(review(result, by_id), encoding="utf-8")
    return workspace


def where(item, roots):
    places = []
    for prefix in ("", "source_"):
        if item.get(prefix + "path"):
            path = item[prefix + "path"]
            if prefix:
                path = roots.get(item.get("source"), "") + "/" + path
            places.append(f"`{path}:{item.get(prefix + 'line', '?')}`")
    return " ".join(places)


def obsolete_note(keys):
    return ("Устаревшие параметры config.json не используются, удалите их: " + ", ".join(keys)) if keys else None


def review(result, methods):
    """Короткая навигация по группам. Все участники и доказательства остаются в audit.json."""
    info = result["run"]
    roots = {s["id"]: s["root"] for s in info["sources"]}
    lines = ["# Материалы для разбора BSL", "",
             f"Запуск `{info['id']}` от {info['today']}.",
             f"HEAD `{info['revision'] or 'не установлен'}`, "
             f"дерево {'с изменениями или без Git' if info['dirty'] else 'чистое'}.",
             f"База приоритизации `{info['baseline'] or 'полный проход'}`.",
             f"Модулей {info['module_count']}, кандидатов {info['candidate_count']}, "
             f"уведомлений реестра {info['alert_count']}, проверок поведения {info['behavior_count']}, "
             f"замечаний по справочникам {info['reference_findings']}.",
             "", "## Охват", ""]
    if note := obsolete_note(info["obsolete"]):
        lines.append("- " + note)
    lines.extend(f"- {k} - {v}" for k, v in info["counts"].items())
    lines.extend(f"- Источник {name} недоступен" for name in info["missing"])
    if not info["reference_count"]:
        lines.append("- Проверка справочников не настроена")
    lines.extend("- " + item["message"] for item in result["coverage"])
    for mod in result["modules"]:
        for issue in mod["issues"]:
            lines.append(f"- `{mod['id']}` (`{mod['path']}`) - {issue}")
    for key, title in (("alerts", "Проверить решения и синхронизацию"),
                       ("known", "Действующие решения"), ("references", "Справочники")):
        lines.extend(["", "## " + title, ""])
        for n, item in enumerate(result[key], 1):
            lines.append(f"- {n}. {where(item, roots)} {item['message']}".replace("  ", " "))
        if not result[key]:
            lines.append("Нет записей.")
    lines.extend(["", "## Проверки поведения", ""])
    labels = {"ok": "адреса на месте", "changed": "изменены участники", "broken": "нарушены адреса"}
    for item in result["behavior"]:
        text = f"- {item['id']}: {labels[item['status']]}."
        if item["problems"]:
            text += " " + "; ".join(item["problems"]) + "."
        if item["changed"]:
            text += (" Изменены " + ", ".join(f"`{m}`" for m in item["changed"])
                     + ". Прогоните тесты " + ", ".join(f"`{t}`" for t in item["tests"]) + ".")
        if item["manual"]:
            text += " Вне индекса, проверить вручную: " + ", ".join(f"`{m}`" for m in item["manual"]) + "."
        lines.append(text)
    if not result["behavior"]:
        lines.append("Нет записей.")
    lines.extend(["", "## Кандидаты, требуют проверки по исходникам", ""])
    for number, item in enumerate(result["candidates"], 1):
        ids = item["members"]
        lines.extend([f"### {number}. {item['kind']} ({len(ids)})", ""])
        if item["covered"]:
            lines.append("Уже разобраны подгруппы " + ", ".join(sorted(item["covered"])) + ".")
        new = set(item["new_members"])
        changed = set(item["changed"])
        order = sorted(ids, key=lambda x: (x not in new, x not in changed, -methods[x]["body_lines"]))
        for key in order[:6]:
            m = methods[key]
            coords = item.get("locations", {}).get(key, [[m["line"], m["end"]]])[0]
            place = f"{roots[m['source']]}/{m['path']}:{coords[0]}-{coords[1]}"
            lines.append(f"- `{key}` в `{place}`, {m['status']}, "
                         + (", ".join(m["context"]) or "контекст неизвестен"))
        if len(ids) > 6:
            lines.append("Показана часть группы. Полный состав в audit.json.")
        lines.append("")
    return "\n".join(lines) + "\n"


def show(root, workspace, number, offset, limit):
    """Отдать агенту одну страницу группы без загрузки тел всех методов."""
    data = json.loads((workspace / "audit.json").read_text(encoding="utf-8"))
    if data["root"] != str(root.resolve()):
        raise ValueError("Каталог прогона относится к другому проекту")
    if not 1 <= number <= len(data["candidates"]) or offset < 0 or not 1 <= limit <= 100:
        raise ValueError("Проверьте номер группы, смещение и размер страницы (1-100)")
    item = data["candidates"][number - 1]
    ids = item["members"]
    page = ids[offset:offset + limit]
    needed = set(page)
    rows = {}
    if needed:
        with (workspace / "methods.jsonl").open(encoding="utf-8") as src:
            for line in src:
                method = json.loads(line)
                key = method["id"]
                if key not in needed:
                    continue
                method.pop("statements", None)
                method.pop("hashes", None)
                method["calls"] = sorted(set(method["calls"]))
                method["fragments"] = item.get("locations", {}).get(key, [])
                method["decisions"] = [ref for ref, group in item["covered"].items() if key in group]
                rows[key] = method
                if len(rows) == len(page):
                    break
    return dict(number=number, kind=item["kind"], offset=offset,
                total=len(ids), methods=[rows[k] for k in page])


def refs(root):
    """Быстрая сверка справочников: только общие модули, без истории и рабочего каталога."""
    root = root.resolve()
    cfg = settings(directory(root))
    if not cfg.get("references"):
        raise ValueError("В config.json не настроены справочники references")
    data = index(root, cfg, roles=("product", "reference"), product_common_only=True)
    coverage = []
    findings = references.check(root, cfg["references"], data["modules"], data["product"] + data["host"],
                                coverage=coverage)
    roots = {s["id"]: Path(s["root"]).as_posix() for s in cfg["sources"]}
    lines = []
    if note := obsolete_note(cfg["obsolete"]):
        lines.append(note)
    lines.extend(f"Источник {name} недоступен" for name in data["missing"])
    lines.extend(f"{where(f, roots)} [{f['kind']}] {f['message']}".strip().replace("`", "")
                 for f in findings)
    lines.extend(item["message"] for item in coverage)
    hard = [f for f in findings if f["kind"] != "unverified"]
    lines.append(f"Справочники: замечаний {len(hard)}, непроверенных мест {len(findings) - len(hard)}.")
    return "\n".join(lines), bool(hard)


def finish(root, workspace):
    """Принять подготовленный экспертом отчёт, не перезаписывая существующие итоги."""
    root = root.resolve()
    folder = directory(root)
    result = json.loads((workspace / "audit.json").read_text(encoding="utf-8"))
    info = result["run"]
    if (result["root"] != str(root) or info["schema"] != 1
            or not re.fullmatch("[a-f0-9]{32}", info["id"])):
        raise ValueError("Результат не относится к этому проекту или формату")
    history = load_history(folder)
    previous = history["runs"][-1]["id"] if history["runs"] else None
    if previous != info["previous"]:
        raise ValueError("История уже изменилась, проверьте последний запуск")
    if (workspace / "report.md").is_symlink():
        raise ValueError("Отчёт не должен быть ссылкой")
    report = (workspace / "report.md").read_text(encoding="utf-8-sig")
    if not report.strip() or report.strip() == (workspace / "review.md").read_text(encoding="utf-8").strip():
        raise ValueError("Для завершения нужен отдельный экспертный отчёт report.md")
    directory_reports = folder / "reports"
    if directory_reports.is_symlink():
        raise ValueError("Каталог отчётов не должен быть ссылкой")
    directory_reports.mkdir(exist_ok=True)
    target = directory_reports / (info["id"] + ".md")
    if target.exists() or target.is_symlink():
        if target.is_symlink() or target.read_text(encoding="utf-8") != report:
            raise ValueError("В папке отчётов уже есть другой файл с этим ID")
    else:
        with target.open("x", encoding="utf-8") as out:
            out.write(report)
    # В историю не копируем локальные пути хоста или содержимое индекса.
    entry = {k: v for k, v in info.items() if k not in ("sources", "previous")}
    history["runs"].append(dict(entry, report=target.relative_to(folder).as_posix()))
    save_history(folder, history)
    return target
