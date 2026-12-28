"""Генератор человекочитаемого раздела ТЗ в Markdown + Mermaid-граф из `метаданные.json`.

Все виды объектов, типы, свойства и значения переводятся по `schema/dictionary-ru.json`.
"""

from __future__ import annotations

from .dictionary import format_type, fqn_ru, kind_ru, prop_ru, value_ru

# Порядок видов в сводной таблице и карточках ТЗ: от НСИ и типов к документам, регистрам и отчётам
KIND_ORDER = (
    "DefinedType",
    "Enum",
    "Constant",
    "Catalog",
    "ChartOfCharacteristicTypes",
    "ChartOfAccounts",
    "ChartOfCalculationTypes",
    "Document",
    "DocumentJournal",
    "AccumulationRegister",
    "InformationRegister",
    "AccountingRegister",
    "CalculationRegister",
    "BusinessProcess",
    "Task",
    "Report",
    "DataProcessor",
)

# Свойства объекта, которые выводятся отдельно (шапка карточки или свои таблицы), а не в списке решений
CARD_SKIP_PROPS = {
    "status", "synonym", "purpose", "note", "renamedFrom", "subsystems",
    "type", "length", "allowedLength", "digits", "fractionDigits", "nonNegative", "dateFractions",
    "attributes", "tabularSections", "dimensions", "resources", "enumValues", "predefined",
    "registerRecords", "forms", "roles", "sources", "variants", "parameters", "filters",
    "columns", "accountingFlags", "extDimensionAccountingFlags", "addressingAttributes",
    "recalculations", "routePoints",
}


def _split_fqn(fqn: str) -> tuple[str, str]:
    if "." in fqn:
        kind, name = fqn.split(".", 1)
        return kind, name
    return "", fqn


def _cell(text) -> str:
    return str(text or "").replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _row(values) -> str:
    return "| " + " | ".join(_cell(v) for v in values) + " |"


def _md_table(headers: list[str], rows: list[list]) -> str:
    lines = [_row(headers), _row(["---"] * len(headers))]
    for item in rows:
        lines.append(_row(item))
    return "\n".join(lines)


def _mermaid_label(text: str) -> str:
    """Безопасная подпись узла или ребра Mermaid внутри двойных кавычек (без HTML и кавычек)."""
    cleaned = str(text or "").replace('"', "'").replace("<", "").replace(">", "").replace("\n", " ")
    return cleaned.strip()


def _ordered_objects(objects: dict) -> list[tuple[str, dict]]:
    rank = {kind: idx for idx, kind in enumerate(KIND_ORDER)}
    indexed = list(enumerate(objects.items()))
    indexed.sort(key=lambda pair: (rank.get(_split_fqn(pair[1][0])[0], len(KIND_ORDER)), pair[0]))
    return [pair[1] for pair in indexed]


def _object_caption(fqn: str, obj: dict | None) -> str:
    _, name = _split_fqn(fqn)
    if isinstance(obj, dict) and isinstance(obj.get("synonym"), str) and obj["synonym"].strip():
        return obj["synonym"].strip()
    return name


def _format_prop_value(dictionary: dict, prop: str, value) -> str:
    if prop in ("owners", "basedOn", "registeredDocuments", "baseCalculationTypes", "keyFields"):
        if isinstance(value, list):
            return ", ".join(fqn_ru(dictionary, item) if "." in str(item) else str(item) for item in value)
    if prop in ("keyIndexRegister", "characteristicExtValues", "variantsStorage", "extDimensionTypes",
                "chartOfAccounts", "chartOfCalculationTypes", "schedule", "task", "addressing"):
        return fqn_ru(dictionary, str(value))
    return value_ru(dictionary, prop, value)


def _build_mermaid(block: dict, dictionary: dict) -> str:
    """Mermaid `flowchart LR`: движения документов, источники отчётов, ввод на основании и ключи."""
    objects = block.get("objects") or {}
    edges = []
    node_roles: dict[str, str] = {}

    def register_node(fqn: str) -> None:
        if fqn in node_roles:
            return
        kind, _ = _split_fqn(fqn)
        if kind == "Document":
            node_roles[fqn] = "documents"
        elif kind in ("AccumulationRegister", "InformationRegister", "AccountingRegister", "CalculationRegister"):
            node_roles[fqn] = "registers"
        elif kind == "Report":
            node_roles[fqn] = "reports"
        else:
            node_roles[fqn] = "other"

    for fqn, obj in _ordered_objects(objects):
        if not isinstance(obj, dict):
            continue
        kind, _ = _split_fqn(fqn)
        if kind == "Document":
            for base in obj.get("basedOn") or []:
                if isinstance(base, str) and base in objects:
                    register_node(base)
                    register_node(fqn)
                    edges.append((base, fqn, "на основании", "-.->"))
            for rec in obj.get("registerRecords") or []:
                if not isinstance(rec, dict) or rec.get("status") == "removed":
                    continue
                reg = rec.get("register")
                if not isinstance(reg, str):
                    continue
                register_node(fqn)
                register_node(reg)
                parts = []
                if rec.get("recordType"):
                    parts.append(value_ru(dictionary, "recordType", rec["recordType"]))
                else:
                    parts.append("Запись")
                if rec.get("condition"):
                    parts.append("(усл.)")
                if rec.get("control") == "balance":
                    parts.append("[контроль остатков]")
                elif rec.get("control") == "custom":
                    parts.append("[особый контроль]")
                edges.append((fqn, reg, " ".join(parts), "-->"))
        elif kind == "Report":
            for src in obj.get("sources") or []:
                if not isinstance(src, dict):
                    continue
                target = src.get("object")
                if not isinstance(target, str):
                    continue
                # Для источника `Document.Имя.ТЧ` ведём ребро от базового объекта
                parts = target.split(".")
                base_fqn = f"{parts[0]}.{parts[1]}" if len(parts) >= 2 else target
                register_node(base_fqn)
                register_node(fqn)
                table = src.get("table")
                label = value_ru(dictionary, "table", table) if table else "данные"
                if len(parts) > 2:
                    label = f"{parts[2]} ({label})" if table else parts[2]
                edges.append((base_fqn, fqn, label, "-->"))
        elif kind == "Catalog" and obj.get("analyticsKey") is True and obj.get("keyIndexRegister"):
            idx_reg = obj["keyIndexRegister"]
            register_node(fqn)
            register_node(idx_reg)
            edges.append((fqn, idx_reg, "индекс ключа", "-.->"))

    if not edges:
        return ""

    # Детерминированные безопасные ID узлов
    ordered_fqns = list(node_roles.keys())
    node_ids = {fqn: f"n{index + 1}" for index, fqn in enumerate(ordered_fqns)}

    groups = [
        ("other", "Справочники и НСИ"),
        ("documents", "Документы"),
        ("registers", "Регистры"),
        ("reports", "Отчёты"),
    ]
    lines = ["```mermaid", "flowchart LR"]
    active_groups = [(key, title) for key, title in groups if any(node_roles[f] == key for f in ordered_fqns)]
    use_subgraphs = len(active_groups) > 1

    for group_key, group_title in active_groups:
        group_nodes = [f for f in ordered_fqns if node_roles[f] == group_key]
        if use_subgraphs:
            lines.append(f'    subgraph {group_key}["{_mermaid_label(group_title)}"]')
        indent = "        " if use_subgraphs else "    "
        for fqn in group_nodes:
            obj = objects.get(fqn)
            kind, _ = _split_fqn(fqn)
            caption = _object_caption(fqn, obj)
            if group_key == "registers":
                reg_kind = kind_ru(dictionary, kind)
                if isinstance(obj, dict) and obj.get("registerType"):
                    rt = value_ru(dictionary, "registerType", obj["registerType"])
                    label = f"{caption} ({rt})"
                else:
                    label = f"{caption} ({reg_kind})"
            elif group_key == "other":
                label = f"{kind_ru(dictionary, kind)}: {caption}"
            else:
                label = caption
            lines.append(f'{indent}{node_ids[fqn]}["{_mermaid_label(label)}"]')
        if use_subgraphs:
            lines.append("    end")

    for src, dst, label, arrow in edges:
        lines.append(f'    {node_ids[src]} {arrow}|"{_mermaid_label(label)}"| {node_ids[dst]}')
    lines.append("```")
    return "\n".join(lines)


def _member_extra_props(member: dict, dictionary: dict, skip: set[str]) -> str:
    parts = []
    for key, val in member.items():
        if key in skip or val is None:
            continue
        if key == "fillChecking" and val == "DontCheck":
            continue
        if key == "indexing" and val == "DontIndex":
            continue
        if isinstance(val, bool):
            if key == "useInTotals":
                parts.append(f"Итоги: {'да' if val else 'нет'}")
            elif val:
                parts.append(prop_ru(dictionary, key))
        else:
            parts.append(f"{prop_ru(dictionary, key)}: {value_ru(dictionary, key, val)}")
    return "; ".join(parts)


def _member_note_cell(member: dict) -> str:
    parts = []
    if member.get("purpose"):
        parts.append(str(member["purpose"]))
    if member.get("note"):
        parts.append(f"Примечание: {member['note']}")
    if member.get("renamedFrom"):
        parts.append(f"Переименован из `{member['renamedFrom']}`")
    return "; ".join(parts)


def _render_attributes_table(items: list, dictionary: dict, show_status: bool, first_col: str = "Реквизит") -> str:
    headers = [first_col, "Синоним", "Тип"]
    if show_status:
        headers.append("Статус")
    headers += ["Проверка заполнения", "Свойства", "Назначение и примечание"]

    skip = {
        "name", "synonym", "status", "renamedFrom", "purpose", "note",
        "type", "length", "allowedLength", "digits", "fractionDigits", "nonNegative", "dateFractions",
        "fillChecking",
    }
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        fill = value_ru(dictionary, "fillChecking", item["fillChecking"]) if "fillChecking" in item else ""
        row = [
            f"`{item.get('name', '')}`",
            item.get("synonym") or "",
            format_type(dictionary, item),
        ]
        if show_status:
            row.append(value_ru(dictionary, "status", item.get("status", "")))
        row += [fill, _member_extra_props(item, dictionary, skip), _member_note_cell(item)]
        rows.append(row)
    return _md_table(headers, rows)


def _render_dimensions_table(items: list, dictionary: dict, show_status: bool) -> str:
    headers = ["Измерение", "Тип"]
    if show_status:
        headers.append("Статус")
    headers += ["Параметры", "Назначение и примечание"]
    skip = {
        "name", "synonym", "status", "renamedFrom", "purpose", "note",
        "type", "length", "allowedLength", "digits", "fractionDigits", "nonNegative", "dateFractions",
    }
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name_cell = f"`{item.get('name', '')}`"
        if item.get("synonym") and item["synonym"] != item.get("name"):
            name_cell = f"{item['synonym']} ({name_cell})"
        row = [name_cell, format_type(dictionary, item)]
        if show_status:
            row.append(value_ru(dictionary, "status", item.get("status", "")))
        row += [_member_extra_props(item, dictionary, skip), _member_note_cell(item)]
        rows.append(row)
    return _md_table(headers, rows)


def _render_resources_table(items: list, dictionary: dict, show_status: bool, has_unit: bool) -> str:
    headers = ["Ресурс", "Тип"]
    if show_status:
        headers.append("Статус")
    if has_unit:
        headers.append("Единица и знак")
    headers.append("Назначение и примечание")
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name_cell = f"`{item.get('name', '')}`"
        if item.get("synonym") and item["synonym"] != item.get("name"):
            name_cell = f"{item['synonym']} ({name_cell})"
        row = [name_cell, format_type(dictionary, item)]
        if show_status:
            row.append(value_ru(dictionary, "status", item.get("status", "")))
        if has_unit:
            row.append(item.get("unit") or "")
        row.append(_member_note_cell(item))
        rows.append(row)
    return _md_table(headers, rows)


def _render_register_records(records: list, dictionary: dict) -> str:
    headers = ["Регистр", "Вид движения", "Источник строк", "Условие", "Контроль остатков", "Поля и примечание"]
    rows = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        reg = fqn_ru(dictionary, rec.get("register", ""))
        rec_status = rec.get("status")
        if rec_status and rec_status != "new":
            reg = f"{reg} ({value_ru(dictionary, 'status', rec_status).lower()})"
        rec_type = value_ru(dictionary, "recordType", rec["recordType"]) if rec.get("recordType") else "-"
        rows_src = rec.get("rows")
        if rows_src == "header":
            rows_text = "Шапка документа"
        elif isinstance(rows_src, list):
            rows_text = ", ".join(f"`{r}`" for r in rows_src)
        elif rows_src:
            rows_text = f"ТЧ `{rows_src}`"
        else:
            rows_text = "-"
        cond = f"`{rec['condition']}`" if rec.get("condition") else "-"
        ctrl = value_ru(dictionary, "control", rec["control"]) if rec.get("control") else "-"
        details = []
        fields = rec.get("fields")
        if isinstance(fields, dict) and fields:
            details.append("; ".join(f"`{k}` = `{v}`" for k, v in fields.items()))
        if rec.get("note"):
            details.append(f"Примечание: {rec['note']}")
        rows.append([reg, rec_type, rows_text, cond, ctrl, ". ".join(details) or "-"])
    return _md_table(headers, rows)


def _render_object_card(fqn: str, obj: dict, dictionary: dict, h_prefix: str) -> list[str]:
    kind, name = _split_fqn(fqn)
    caption = _object_caption(fqn, obj)
    status = obj.get("status", "")
    status_ru = value_ru(dictionary, "status", status)
    show_member_status = status == "changed"

    lines = []
    add = lines.append
    add(f"{h_prefix} {kind_ru(dictionary, kind)} «{caption}» (`{fqn}`)")
    add("")

    meta_parts = [f"**Статус:** {status_ru}"]
    if obj.get("renamedFrom"):
        meta_parts.append(f"переименован из `{obj['renamedFrom']}`")
    if obj.get("subsystems"):
        subs = ", ".join(fqn_ru(dictionary, s) for s in obj["subsystems"])
        meta_parts.append(f"**Подсистемы:** {subs}")
    add(". ".join(meta_parts) + ".")
    if obj.get("purpose"):
        add(f"**Назначение:** {obj['purpose']}.")
    if obj.get("note"):
        add(f"**Примечание:** {obj['note']}")
    add("")

    # Тип значения (DefinedType, Constant, ChartOfCharacteristicTypes)
    if "type" in obj:
        add(f"**Тип значения:** {format_type(dictionary, obj)}.")
        add("")

    # Проектные решения (скалярные свойства объекта)
    decisions = []
    for prop, value in obj.items():
        if prop in CARD_SKIP_PROPS or value is None:
            continue
        decisions.append(f"- **{prop_ru(dictionary, prop)}:** {_format_prop_value(dictionary, prop, value)}")
    if decisions:
        add("**Проектные решения:**")
        add("")
        lines.extend(decisions)
        add("")

    # Значения перечисления
    if obj.get("enumValues"):
        add("**Значения перечисления:**")
        add("")
        has_st = show_member_status or any(v.get("status") not in (None, "new") for v in obj["enumValues"] if isinstance(v, dict))
        headers = ["Имя", "Синоним"] + (["Статус"] if has_st else []) + ["Назначение и примечание"]
        rows = []
        for item in obj["enumValues"]:
            if not isinstance(item, dict):
                continue
            row = [f"`{item.get('name', '')}`", item.get("synonym") or ""]
            if has_st:
                row.append(value_ru(dictionary, "status", item.get("status", "")))
            row.append(_member_note_cell(item))
            rows.append(row)
        add(_md_table(headers, rows))
        add("")

    # Измерения и ресурсы регистров
    if obj.get("dimensions"):
        add("**Измерения:**")
        add("")
        has_st = show_member_status or any(d.get("status") not in (None, "new") for d in obj["dimensions"] if isinstance(d, dict))
        add(_render_dimensions_table(obj["dimensions"], dictionary, has_st))
        add("")

    if obj.get("resources"):
        add("**Ресурсы:**")
        add("")
        has_st = show_member_status or any(r.get("status") not in (None, "new") for r in obj["resources"] if isinstance(r, dict))
        has_unit = any(isinstance(r, dict) and r.get("unit") for r in obj["resources"])
        add(_render_resources_table(obj["resources"], dictionary, has_st, has_unit))
        add("")

    # Реквизиты
    if obj.get("attributes"):
        add("**Реквизиты:**")
        add("")
        has_st = show_member_status or any(a.get("status") not in (None, "new") for a in obj["attributes"] if isinstance(a, dict))
        add(_render_attributes_table(obj["attributes"], dictionary, has_st, first_col="Реквизит"))
        add("")

    # Табличные части
    for ts in obj.get("tabularSections") or []:
        if not isinstance(ts, dict):
            continue
        ts_title = ts.get("synonym") or ts.get("name", "")
        ts_meta = []
        if ts.get("status") and ts["status"] != "new":
            ts_meta.append(value_ru(dictionary, "status", ts["status"]))
        if ts.get("fillChecking"):
            ts_meta.append(f"проверка заполнения: {value_ru(dictionary, 'fillChecking', ts['fillChecking'])}")
        if ts.get("purpose"):
            ts_meta.append(str(ts["purpose"]))
        suffix = f" ({'; '.join(ts_meta)})" if ts_meta else ""
        add(f"**Табличная часть «{ts_title}» (`{ts.get('name', '')}`)**{suffix}:")
        add("")
        cols = ts.get("columns") or []
        if cols:
            has_st = show_member_status or any(c.get("status") not in (None, "new") for c in cols if isinstance(c, dict))
            add(_render_attributes_table(cols, dictionary, has_st, first_col="Колонка"))
            add("")

    # Предопределённые элементы
    if obj.get("predefined"):
        add("**Предопределённые элементы:**")
        add("")
        has_code = any(isinstance(p, dict) and p.get("code") is not None for p in obj["predefined"])
        has_st = show_member_status or any(
            p.get("status") not in (None, "new") for p in obj["predefined"] if isinstance(p, dict)
        )
        headers = ["Имя", "Наименование"] + (["Код"] if has_code else []) + (["Статус"] if has_st else []) + ["Назначение и примечание"]
        rows = []
        for item in obj["predefined"]:
            if not isinstance(item, dict):
                continue
            row = [f"`{item.get('name', '')}`", item.get("description") or item.get("synonym") or ""]
            if has_code:
                row.append(item.get("code") if item.get("code") is not None else "")
            if has_st:
                row.append(value_ru(dictionary, "status", item.get("status", "")))
            row.append(_member_note_cell(item))
            rows.append(row)
        add(_md_table(headers, rows))
        add("")

    # Движения документа
    if obj.get("registerRecords"):
        add("**Движения по регистрам:**")
        add("")
        add(_render_register_records(obj["registerRecords"], dictionary))
        add("")

    # Графы журнала документов
    if obj.get("columns"):
        add("**Графы журнала:**")
        add("")
        has_st = show_member_status or any(
            c.get("status") not in (None, "new") for c in obj["columns"] if isinstance(c, dict)
        )
        headers = ["Имя", "Синоним"] + (["Статус"] if has_st else []) + ["Индексирование", "Ссылки", "Назначение и примечание"]
        rows = []
        for col in obj["columns"]:
            if not isinstance(col, dict):
                continue
            idx_ru = value_ru(dictionary, "indexing", col["indexing"]) if col.get("indexing") else ""
            refs = ", ".join(f"`{r}`" for r in (col.get("references") or []))
            row = [f"`{col.get('name', '')}`", col.get("synonym") or ""]
            if has_st:
                row.append(value_ru(dictionary, "status", col.get("status", "")))
            row += [idx_ru, refs, _member_note_cell(col)]
            rows.append(row)
        add(_md_table(headers, rows))
        add("")

    # Отчёт: источники, варианты, параметры, отборы
    if obj.get("sources"):
        add("**Источники данных:**")
        add("")
        rows = []
        for src in obj["sources"]:
            if not isinstance(src, dict):
                continue
            table_ru = value_ru(dictionary, "table", src["table"]) if src.get("table") else "-"
            rows.append([fqn_ru(dictionary, src.get("object", "")), table_ru, src.get("note") or ""])
        add(_md_table(["Объект-источник", "Виртуальная таблица", "Примечание"], rows))
        add("")

    if obj.get("variants"):
        add("**Варианты отчёта:**")
        add("")
        for var in obj["variants"]:
            if isinstance(var, str):
                add(f"- {var}")
            elif isinstance(var, dict):
                title = var.get("presentation") or var.get("name", "")
                st = var.get("status")
                st_mark = f" [{value_ru(dictionary, 'status', st)}]" if st and st != "new" else ""
                tail_parts = []
                if var.get("purpose"):
                    tail_parts.append(str(var["purpose"]))
                if var.get("note"):
                    tail_parts.append(f"Примечание: {var['note']}")
                extra = f" - {'; '.join(tail_parts)}" if tail_parts else ""
                add(f"- **{title}** (`{var.get('name', '')}`){st_mark}{extra}")
        add("")

    if obj.get("parameters"):
        add("**Параметры отчёта:**")
        add("")
        for param in obj["parameters"]:
            if isinstance(param, str):
                add(f"- `{param}`")
            elif isinstance(param, dict):
                st = param.get("status")
                st_mark = f" [{value_ru(dictionary, 'status', st)}]" if st and st != "new" else ""
                ptype = format_type(dictionary, param)
                req = ", обязательный" if param.get("required") else ""
                type_part = f": {ptype}{req}" if ptype else (f" ({req.lstrip(', ')})" if req else "")
                note_part = f" - {param['note']}" if param.get("note") else ""
                add(f"- `{param.get('name', '')}`{st_mark}{type_part}{note_part}")
        add("")

    if obj.get("filters"):
        filters_text = ", ".join(f"`{f}`" for f in obj["filters"])
        add(f"**Основные отборы:** {filters_text}.")
        add("")

    # Формы
    if obj.get("forms"):
        add("**Формы:**")
        add("")
        for form in obj["forms"]:
            if not isinstance(form, dict):
                continue
            st = form.get("status")
            st_mark = f" [{value_ru(dictionary, 'status', st)}]" if st and st != "new" else ""
            head = f"`{form.get('name', '')}`{st_mark}"
            if form.get("formKind"):
                head += f" - {value_ru(dictionary, 'formKind', form['formKind'])}"
            details = []
            if form.get("default"):
                details.append("была основной" if st == "removed" else "основная")
            if form.get("mockup"):
                details.append(f"макет: `{form['mockup']}`")
            if form.get("note"):
                details.append(str(form["note"]))
            suffix = f" ({', '.join(details)})" if details else ""
            add(f"- {head}{suffix}")
        add("")

    # Права
    if obj.get("roles"):
        add("**Права доступа:**")
        add("")
        rows = []
        for role_item in obj["roles"]:
            if not isinstance(role_item, dict):
                continue
            rights_ru = ", ".join(value_ru(dictionary, "rights", r) for r in (role_item.get("rights") or []))
            extra = []
            if role_item.get("rls"):
                extra.append(f"RLS: {role_item['rls']}")
            if role_item.get("note"):
                extra.append(str(role_item["note"]))
            rows.append([fqn_ru(dictionary, role_item.get("role", "")), rights_ru, "; ".join(extra)])
        add(_md_table(["Роль", "Права", "RLS и примечание"], rows))
        add("")

    return lines


def build_tz(block: dict, dictionary: dict, source_ref: str = "", include_mermaid: bool = True,
             heading_level: int = 2) -> str:
    """Собрать раздел ТЗ в Markdown (сводная таблица, Mermaid-граф, матрица движений и карточки)."""
    h2 = "#" * heading_level
    h3 = "#" * (heading_level + 1)
    h4 = "#" * (heading_level + 2)

    lines = []
    add = lines.append
    title = block.get("block") or "Учётный блок"
    add(f"{h2} Учётный блок «{title}»")
    add("")
    if source_ref:
        add(f"<!-- собрано metadatablock.py tz из {source_ref}: правка - в метаданные.json, затем tz заново -->")
        add("")

    header_meta = []
    if block.get("task"):
        header_meta.append(f"**Задача:** `{block['task']}`")
    if block.get("subsystems"):
        subs = ", ".join(fqn_ru(dictionary, s) for s in block["subsystems"])
        header_meta.append(f"**Подсистемы:** {subs}")
    if source_ref:
        header_meta.append(f"**Описание:** `{source_ref}`")
    if header_meta:
        add(". ".join(header_meta) + ".")
    if block.get("purpose"):
        add(f"**Назначение:** {block['purpose']}.")
    if block.get("note"):
        add(f"**Примечание:** {block['note']}")
    if header_meta or block.get("purpose") or block.get("note"):
        add("")

    objects = block.get("objects") or {}
    ordered = _ordered_objects(objects)

    # 1. Сводная таблица объектов
    add(f"{h3} Состав объектов блока")
    add("")
    summary_rows = []
    for fqn, obj in ordered:
        if not isinstance(obj, dict):
            continue
        kind, name = _split_fqn(fqn)
        summary_rows.append([
            kind_ru(dictionary, kind),
            f"`{name}`",
            obj.get("synonym") or "",
            value_ru(dictionary, "status", obj.get("status", "")),
            obj.get("purpose") or "",
        ])
    add(_md_table(["Вид", "Имя", "Синоним", "Статус", "Назначение"], summary_rows))
    add("")

    # 2. Схема движений и отчётов (Mermaid)
    if include_mermaid:
        mermaid = _build_mermaid(block, dictionary)
        if mermaid:
            add(f"{h3} Схема движений и источников данных")
            add("")
            add(mermaid)
            add("")

    # 3. Сводная матрица движений (если есть документы с движениями)
    movement_rows = []
    for fqn, obj in ordered:
        if not isinstance(obj, dict) or _split_fqn(fqn)[0] != "Document":
            continue
        doc_label = _object_caption(fqn, obj)
        for rec in obj.get("registerRecords") or []:
            if not isinstance(rec, dict) or rec.get("status") == "removed":
                continue
            reg = fqn_ru(dictionary, rec.get("register", ""))
            rec_type = value_ru(dictionary, "recordType", rec["recordType"]) if rec.get("recordType") else "-"
            rows_src = rec.get("rows")
            if rows_src == "header":
                rows_text = "Шапка"
            elif isinstance(rows_src, list):
                rows_text = ", ".join(f"`{r}`" for r in rows_src)
            elif rows_src:
                rows_text = f"`{rows_src}`"
            else:
                rows_text = "-"
            cond = f"`{rec['condition']}`" if rec.get("condition") else "-"
            ctrl = value_ru(dictionary, "control", rec["control"]) if rec.get("control") else "-"
            movement_rows.append([doc_label, reg, rec_type, rows_text, cond, ctrl])

    if movement_rows:
        add(f"{h3} Матрица движений")
        add("")
        add(_md_table(["Документ", "Регистр", "Вид движения", "Источник строк", "Условие", "Контроль остатков"], movement_rows))
        add("")

    # 4. Детальное описание новых, изменённых и устаревших объектов
    detailed = [
        (fqn, obj) for fqn, obj in ordered
        if isinstance(obj, dict) and obj.get("status") in ("new", "changed", "deprecated")
    ]
    if detailed:
        add(f"{h3} Описание новых и изменённых объектов")
        add("")
        for fqn, obj in detailed:
            lines.extend(_render_object_card(fqn, obj, dictionary, h4))

    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"
