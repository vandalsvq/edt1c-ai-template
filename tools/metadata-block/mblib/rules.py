"""Проверка описания учётного блока: минимум решений, правила ОБЩ/ДОК/РН и целостность графа.

Сверяет `метаданные.json` с:
- `tools/metadata-block/schema/metadata-block.schema.json` (через `SchemaValidator`);
- минимумом явных решений для новых объектов (`status: "new"`) и добавляемых членов (`status: "added"`);
- механическими правилами `docs/metadata-design-common.md` (`ОБЩ-*`),
  `docs/metadata-design-documents.md` (`ДОК-*`) и
  `docs/metadata-design-accumulation-registers.md` (`РН-*`);
- целостностью графа движений, отчётов и ключей аналитики (с учётом неполноты графа
  для `status: "changed"` и `"existing"`).

Опционально принимает `metadata` (экземпляр `mdolib.Metadata`) для разрешения свойств
существующих и изменяемых объектов конфигурации (`--src`).
"""

from __future__ import annotations

from .extract import normalize_type_token
from .schema import Finding, SchemaValidator

MAX_NAME_LENGTH = 80
MAX_DIMENSIONS_HINT = 7
UNBOUNDED_REFS = {"AnyRef", "CatalogRef", "DocumentRef", "EnumRef"}
PRIMITIVE_TYPES = {"String", "Number", "Date", "Boolean", "ValueStorage", "UUID"}
SUSPICIOUS_DIM_PRIMITIVES = {"String", "Boolean", "Date"}

# Стандартные реквизиты документа (русские и английские имена в выражениях fields)
DOCUMENT_STANDARD_FIELDS = {
    "Ссылка", "Ref", "Дата", "Date", "Номер", "Number",
    "Проведен", "Posted", "ПометкаУдаления", "DeletionMark",
    "Период", "Period",
}

DOC_MIN_NUMBERING = (
    "numberType",
    "numberLength",
    "numberAllowedLength",
    "numberPeriodicity",
    "checkUnique",
    "autonumbering",
)

DOC_MIN_POSTING_ALLOW = (
    "realTimePosting",
    "registerRecordsDeletion",
    "postInPrivilegedMode",
    "unpostInPrivilegedMode",
)


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _split_fqn(fqn: str) -> tuple[str, str]:
    if "." in fqn:
        kind, name = fqn.split(".", 1)
        return kind, name
    return "", fqn


def _has_note(item: dict) -> bool:
    note = item.get("note")
    return isinstance(note, str) and bool(note.strip())


def _has_text(item: dict, key: str) -> bool:
    val = item.get(key)
    return isinstance(val, str) and bool(val.strip())


def _is_new_member(obj_status: str | None, member_status: str | None) -> bool:
    """Член требует полноты нового описания.

    Внутри нового объекта (`status: "new"`) все члены обязаны быть полными (чужой статус
    члена внутри `new`-объекта не освобождает от минимума и отдельно ловится как ошибка статуса).
    Внутри `changed`-объекта полнота требуется для `new` / `added`.
    """
    if obj_status == "new":
        return True
    return member_status in ("new", "added")


def _find_in_metadata(fqn: str, obj: dict | None, metadata):
    """Поиск объекта в исходниках с учётом переименования `renamedFrom`."""
    if metadata is None:
        return None
    found = metadata.by_full_name(fqn)
    if found is not None:
        return found
    if isinstance(obj, dict):
        renamed = obj.get("renamedFrom")
        if isinstance(renamed, str) and renamed.strip():
            kind, _ = _split_fqn(fqn)
            if kind:
                return metadata.by_full_name(f"{kind}.{renamed.strip()}")
    return None


def _is_ref_token(token: str) -> bool:
    return token in UNBOUNDED_REFS or (
        "." in token and token.split(".", 1)[0].endswith("Ref")
    )


def _as_type_list(raw) -> list[str]:
    if isinstance(raw, str):
        return [normalize_type_token(raw)]
    if isinstance(raw, list):
        return [normalize_type_token(item) for item in raw if isinstance(item, str)]
    return []


def _resolve_types(raw, objects: dict, metadata=None, _seen: set | None = None) -> list[str]:
    """Раскрывает `DefinedType.<Имя>` по описанию блока и (при наличии) исходникам `metadata`."""
    tokens = _as_type_list(raw)
    if _seen is None:
        _seen = set()
    resolved = []
    for token in tokens:
        if token.startswith("DefinedType."):
            if token in _seen:
                continue
            _seen.add(token)
            obj = objects.get(token)
            if isinstance(obj, dict) and "type" in obj:
                resolved.extend(_resolve_types(obj.get("type"), objects, metadata, _seen))
                continue
            if metadata is not None:
                found = metadata.by_full_name(token)
                if found is not None and found.types:
                    resolved.extend(_resolve_types(found.types, objects, metadata, _seen))
                    continue
            # Неописанный внешний DefinedType оставляем как есть, чтобы не давать ложных ошибок
            resolved.append(token)
        else:
            resolved.append(token)
    return resolved


def _resolve_numeric_qualifiers(raw_item: dict, objects: dict, metadata=None, _seen: set | None = None) -> dict | None:
    """Возвращает словарь квалификаторов числа (`digits`, `fractionDigits`) для `Number` или `DefinedType`.

    Возвращает `None`, если тип - внешний неописанный `DefinedType` (квалификаторы неизвестны).
    """
    tokens = _as_type_list(raw_item.get("type"))
    if len(tokens) != 1:
        return {}
    token = tokens[0]
    if token == "Number":
        result = {}
        if isinstance(raw_item.get("digits"), int) and not isinstance(raw_item.get("digits"), bool):
            result["digits"] = raw_item["digits"]
        if isinstance(raw_item.get("fractionDigits"), int) and not isinstance(raw_item.get("fractionDigits"), bool):
            result["fractionDigits"] = raw_item["fractionDigits"]
        return result
    if token.startswith("DefinedType."):
        if _seen is None:
            _seen = set()
        if token in _seen:
            return None
        _seen.add(token)
        obj = objects.get(token)
        if isinstance(obj, dict) and "type" in obj:
            return _resolve_numeric_qualifiers(obj, objects, metadata, _seen)
        if metadata is not None:
            found = metadata.by_full_name(token)
            if found is not None and found.types:
                synth = {"type": found.types, **(found.qualifiers or {})}
                return _resolve_numeric_qualifiers(synth, objects, metadata, _seen)
        return None
    return {}


def _is_numeric_defined_or_number(raw, objects: dict, metadata=None) -> tuple[bool, bool]:
    """Возвращает (допустим_ли_тип, известно_ли_точно).

    Если тип - `Number` -> (True, True).
    Если тип - `DefinedType.X` и `X` описан в блоке или исходниках -> проверяем его раскрытый тип.
    Если `DefinedType.X` не описан нигде -> (True, False), не даём ложной ошибки.
    """
    tokens = _as_type_list(raw)
    if not tokens:
        return False, True
    if len(tokens) != 1:
        return False, True
    token = tokens[0]
    if token == "Number":
        return True, True
    if token.startswith("DefinedType."):
        expanded = _resolve_types(token, objects, metadata)
        if expanded == [token]:
            return True, False
        return expanded == ["Number"], True
    return False, True


def _merge_member_names(block_items, md_collection: dict, status: str | None) -> list[str] | None:
    """Список актуальных имён членов регистра с учётом `removed` и `renamedFrom` при `changed`."""
    has_block = isinstance(block_items, list)
    active_block = []
    excluded = set()
    if has_block:
        for item in block_items:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            renamed = item.get("renamedFrom")
            if isinstance(renamed, str) and renamed:
                excluded.add(renamed)
            if item.get("status") == "removed":
                if isinstance(name, str) and name:
                    excluded.add(name)
                continue
            if isinstance(name, str) and name:
                active_block.append(name)

    if not md_collection:
        return active_block if has_block else None

    if not has_block:
        return list(md_collection.keys())

    if status == "changed":
        merged = [name for name in md_collection if name not in excluded]
        for name in active_block:
            if name not in merged:
                merged.append(name)
        return merged

    return active_block


def _effective_register_info(fqn: str, objects: dict, metadata=None) -> dict:
    """Собранная информация о регистре (из `objects` + при наличии из `metadata`)."""
    kind, _ = _split_fqn(fqn)
    obj = objects.get(fqn) if isinstance(objects.get(fqn), dict) else None
    md = _find_in_metadata(fqn, obj, metadata)
    status = obj.get("status") if obj else None

    info = {
        "in_block": obj is not None,
        "kind": kind,
        "status": status,
        "registerType": obj.get("registerType") if obj and "registerType" in obj else None,
        "writeMode": obj.get("writeMode") if obj and "writeMode" in obj else None,
        "dimensions": _merge_member_names(
            obj.get("dimensions") if obj else None,
            md.dimensions if md is not None else {},
            status,
        ),
        "resources": _merge_member_names(
            obj.get("resources") if obj else None,
            md.resources if md is not None else {},
            status,
        ),
        "attributes": _merge_member_names(
            obj.get("attributes") if obj else None,
            md.own_attributes if md is not None else {},
            status,
        ),
    }
    if md is not None:
        if info["registerType"] is None and "registerType" in md.properties:
            info["registerType"] = md.properties["registerType"]
        if info["writeMode"] is None and "writeMode" in md.properties:
            info["writeMode"] = md.properties["writeMode"]
    return info


def _field_source_valid(expr) -> bool:
    """Проверка, что источник значения поля движения не пустой и формула после '=' не пуста."""
    if not isinstance(expr, str):
        return False
    stripped = expr.strip()
    if not stripped:
        return False
    if stripped.startswith("="):
        return bool(stripped[1:].strip())
    return True


def check(block: dict, validator: SchemaValidator, metadata=None) -> list[Finding]:
    """Полная проверка описания блока: схема + минимум + ОБЩ/ДОК/РН + граф."""
    findings = validator.validate(block)
    objects = block.get("objects") if isinstance(block, dict) else None
    if not isinstance(objects, dict):
        return findings

    analytics_keys = _collect_analytics_keys(objects)
    recorders_by_reg, readers_by_obj = _collect_graph(objects)

    for fqn, obj in objects.items():
        if not isinstance(obj, dict):
            continue
        kind, name = _split_fqn(fqn)
        obj_path = ("objects", fqn)
        status = obj.get("status")

        if metadata is not None:
            _check_against_sources(fqn, obj, status, obj_path, metadata, findings)

        _check_common_object(fqn, kind, name, obj, obj_path, objects, metadata, findings)

        if kind == "Document":
            _check_document(fqn, obj, obj_path, objects, metadata, findings)
        elif kind == "AccumulationRegister":
            _check_accumulation_register(
                fqn, obj, obj_path, objects, analytics_keys,
                recorders_by_reg.get(fqn, []), readers_by_obj.get(fqn, []),
                metadata, findings,
            )
        elif kind == "InformationRegister":
            _check_information_register(
                fqn, obj, obj_path,
                recorders_by_reg.get(fqn, []), readers_by_obj.get(fqn, []),
                metadata, findings,
            )
        elif kind == "Catalog":
            _check_catalog(fqn, obj, obj_path, objects, findings)
        elif kind == "DefinedType":
            if status in ("new", "changed"):
                _check_type_rules(obj, obj_path, objects, metadata, is_dimension=False,
                                  allow_index_hint=False, findings=findings)

    return findings


def _check_against_sources(fqn: str, obj: dict, status: str | None, path: tuple, metadata, findings: list[Finding]) -> None:
    found = _find_in_metadata(fqn, obj, metadata)
    if status in ("existing", "changed", "deprecated") and found is None:
        findings.append(Finding(
            "warning", "ГРАФ", path,
            f"объект со статусом {status!r} не найден в исходниках конфигурации",
        ))
    elif status == "new" and metadata.by_full_name(fqn) is not None:
        findings.append(Finding(
            "error", "ГРАФ", path,
            "объект со статусом 'new' уже существует в исходниках конфигурации (используйте 'changed' или другое имя)",
        ))


def _collect_analytics_keys(objects: dict) -> dict[str, set[str]]:
    keys = {}
    for fqn, obj in objects.items():
        if not isinstance(obj, dict):
            continue
        kind, _ = _split_fqn(fqn)
        if kind == "Catalog" and obj.get("analyticsKey") is True:
            raw_fields = obj.get("keyFields")
            if isinstance(raw_fields, list):
                keys[fqn] = {item.strip() for item in raw_fields if isinstance(item, str) and item.strip()}
    return keys


def _collect_graph(objects: dict) -> tuple[dict[str, list[tuple[str, dict]]], dict[str, list[str]]]:
    recorders: dict[str, list[tuple[str, dict]]] = {}
    readers: dict[str, list[str]] = {}
    for fqn, obj in objects.items():
        if not isinstance(obj, dict):
            continue
        kind, _ = _split_fqn(fqn)
        if kind == "Document":
            for rec in _as_list(obj.get("registerRecords")):
                if not isinstance(rec, dict) or rec.get("status") == "removed":
                    continue
                reg = rec.get("register")
                if isinstance(reg, str):
                    recorders.setdefault(reg, []).append((fqn, rec))
        elif kind == "Report":
            for src in _as_list(obj.get("sources")):
                if not isinstance(src, dict):
                    continue
                target = src.get("object")
                if isinstance(target, str):
                    readers.setdefault(target, []).append(fqn)
                    parts = target.split(".")
                    if len(parts) >= 2:
                        base = f"{parts[0]}.{parts[1]}"
                        if base != target:
                            readers.setdefault(base, []).append(fqn)
    return recorders, readers


def _check_name_and_synonym(name: str, synonym, path: tuple, check_required_synonym: bool,
                            findings: list[Finding]) -> None:
    if name:
        if "ё" in name or "Ё" in name:
            findings.append(Finding(
                "error", "ОБЩ-05", path,
                f"имя {name!r} содержит букву «ё» (std 474, EDT: mdo-ru-name-unallowed-letter)",
            ))
        if len(name) > MAX_NAME_LENGTH:
            findings.append(Finding(
                "error", "ОБЩ-05", path,
                f"длина имени {name!r} ({len(name)}) превышает {MAX_NAME_LENGTH} симв. (EDT: mdo-name-length)",
            ))
    if check_required_synonym and (not isinstance(synonym, str) or not synonym.strip()):
        findings.append(Finding("error", "ОБЩ-05", path + ("synonym",), "для нового объекта обязателен синоним (std 474)"))
    elif isinstance(synonym, str) and ("ё" in synonym or "Ё" in synonym):
        findings.append(Finding(
            "warning", "ОБЩ-05", path + ("synonym",),
            f"синоним {synonym!r} содержит букву «ё» (std 474)",
        ))


def _check_duplicate_names(items, path: tuple, findings: list[Finding]) -> None:
    if not isinstance(items, list):
        return
    seen = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name:
            continue
        if name in seen:
            findings.append(Finding(
                "error", "ГРАФ", path + (index, "name"),
                f"повтор имени {name!r} (уже объявлено в позиции [{seen[name]}])",
            ))
        else:
            seen[name] = index


def _check_type_rules(item: dict, path: tuple, objects: dict, metadata, is_dimension: bool,
                      allow_index_hint: bool, findings: list[Finding], member_name: str = "") -> None:
    raw_type = item.get("type")
    if not raw_type:
        return
    tokens = _as_type_list(raw_type)
    expanded = _resolve_types(raw_type, objects, metadata)

    # Квалификаторы числа
    if "Number" in tokens or "Number" in expanded:
        digits = item.get("digits")
        frac = item.get("fractionDigits")
        if (isinstance(digits, int) and not isinstance(digits, bool)
                and isinstance(frac, int) and not isinstance(frac, bool)
                and frac > digits):
            findings.append(Finding(
                "error", "ГРАФ", path + ("fractionDigits",),
                f"дробная часть ({frac}) не может превышать разрядность ({digits})",
            ))

    # ОБЩ-06: строковые реквизиты
    if "String" in tokens:
        if item.get("allowedLength") == "Fixed" and not _has_note(item):
            findings.append(Finding(
                "warning", "ОБЩ-06", path + ("allowedLength",),
                "фиксированная длина строки допускается только при обосновании в note (std 432)",
            ))
        if "length" not in item:
            findings.append(Finding(
                "warning", "ОБЩ-06", path + ("length",),
                "для строкового поля рекомендуется явно указать length (std 432)",
            ))
        elif item.get("length") == 0 and member_name != "Комментарий" and not _has_note(item):
            findings.append(Finding(
                "warning", "ОБЩ-06", path + ("length",),
                "строка неограниченной длины (length: 0) допускается только для произвольного текста или техданных; обоснуйте в note (std 432)",
            ))

    # ОБЩ-07: неограниченные ссылочные типы (AnyRef, CatalogRef, DocumentRef, EnumRef)
    unbounded = [t for t in tokens if t in UNBOUNDED_REFS]
    if unbounded:
        listed = ", ".join(unbounded)
        if _has_note(item):
            findings.append(Finding(
                "warning", "ОБЩ-07", path + ("type",),
                f"используется неограниченный ссылочный тип {listed} с обоснованием в note - проверить исключение на ревью (std 728 п. 2.1-2.2)",
            ))
        else:
            findings.append(Finding(
                "error", "ОБЩ-07", path + ("type",),
                f"неограниченный ссылочный тип {listed} запрещён в прикладных полях; сузьте состав типов/DefinedType или обоснуйте библиотечный механизм в note (std 728)",
            ))

    # ОБЩ-07 / РН-04: составные типы с примитивами
    if len(expanded) > 1:
        has_ref = any(_is_ref_token(t) for t in expanded)
        has_prim = any(t in PRIMITIVE_TYPES for t in expanded)
        if is_dimension and has_prim:
            findings.append(Finding(
                "error", "РН-04", path + ("type",),
                "в измерении регистра составной тип не может содержать примитивные типы (допустимы только ссылки, std 728)",
            ))
        elif not is_dimension and has_ref and has_prim and not _has_note(item):
            findings.append(Finding(
                "warning", "ОБЩ-07", path + ("type",),
                "составной тип смешивает ссылочные и примитивные типы - допустимо только для малых таблиц <= 1000 записей с обоснованием в note (std 728 п. 1.3)",
            ))

    # ОБЩ-10: предпочтителен IndexWithAdditionalOrder для реквизитов справочников и документов
    if allow_index_hint and item.get("indexing") == "Index" and not _has_note(item):
        findings.append(Finding(
            "warning", "ОБЩ-10", path + ("indexing",),
            "для реквизита справочника/документа предпочтительно IndexWithAdditionalOrder (std 652); иначе обоснуйте в note",
        ))


def _check_common_object(fqn: str, kind: str, name: str, obj: dict, obj_path: tuple,
                         objects: dict, metadata, findings: list[Finding]) -> None:
    status = obj.get("status")

    # ОБЩ-11: вывод устаревших объектов
    if status == "deprecated":
        if not name.startswith("Удалить"):
            findings.append(Finding(
                "warning", "ОБЩ-11", obj_path,
                "устаревшему объекту добавляется префикс «Удалить» (std 534)",
            ))
        syn = obj.get("synonym")
        if isinstance(syn, str) and "(не используется)" not in syn.lower():
            findings.append(Finding(
                "warning", "ОБЩ-11", obj_path + ("synonym",),
                "в синониме устаревшего объекта рекомендуется пометка «(не используется)» (std 534)",
            ))
        return

    if status == "existing":
        return

    _check_name_and_synonym(name, obj.get("synonym"), obj_path, check_required_synonym=(status == "new"), findings=findings)

    if status == "new" and kind not in ("Document", "AccumulationRegister") and not _has_text(obj, "purpose"):
        findings.append(Finding(
            "warning", "МИН", obj_path + ("purpose",),
            "для нового объекта рекомендуется указать назначение (purpose)",
        ))

    # Проверка совместимости статусов членов со статусом нового объекта (status: "new")
    if status == "new":
        for coll in ("attributes", "dimensions", "resources", "enumValues", "predefined",
                     "tabularSections", "columns", "accountingFlags", "extDimensionAccountingFlags",
                     "addressingAttributes", "recalculations", "routePoints",
                     "registerRecords", "forms", "variants", "parameters"):
            for idx, item in enumerate(_as_list(obj.get(coll))):
                if not isinstance(item, dict):
                    continue
                m_st = item.get("status")
                if m_st is not None and m_st != "new":
                    findings.append(Finding(
                        "error", "ГРАФ", obj_path + (coll, idx, "status"),
                        f"у нового объекта (status: 'new') недопустим статус члена {m_st!r} (допустимо 'new' или пропуск)",
                    ))
                if coll == "tabularSections":
                    for c_idx, col in enumerate(_as_list(item.get("columns"))):
                        if isinstance(col, dict):
                            c_st = col.get("status")
                            if c_st is not None and c_st != "new":
                                findings.append(Finding(
                                    "error", "ГРАФ", obj_path + (coll, idx, "columns", c_idx, "status"),
                                    f"у нового объекта (status: 'new') недопустим статус колонки {c_st!r}",
                                ))

    allow_index_hint = kind in ("Catalog", "Document", "ChartOfCharacteristicTypes")

    for collection in ("attributes", "dimensions", "resources", "enumValues", "predefined",
                       "tabularSections", "columns", "accountingFlags", "extDimensionAccountingFlags",
                       "addressingAttributes", "recalculations", "routePoints"):
        items = obj.get(collection)
        if not isinstance(items, list):
            continue
        coll_path = obj_path + (collection,)
        _check_duplicate_names(items, coll_path, findings)
        is_dim = collection == "dimensions"
        for index, member in enumerate(items):
            if not isinstance(member, dict):
                continue
            m_path = coll_path + (index,)
            m_status = member.get("status")
            m_name = member.get("name") or ""
            if m_status == "removed":
                if not _has_note(member):
                    findings.append(Finding(
                        "warning", "ОБЩ-11", m_path,
                        f"у удаляемого члена {m_name!r} укажите в note порядок вывода (удаление без данных или переименование в Удалить*, std 534)",
                    ))
                continue
            if m_status != "existing":
                _check_name_and_synonym(m_name, member.get("synonym"), m_path,
                                        check_required_synonym=False, findings=findings)
                _check_type_rules(member, m_path, objects, metadata,
                                  is_dimension=is_dim,
                                  allow_index_hint=(allow_index_hint and collection == "attributes"),
                                  findings=findings, member_name=m_name)
            if collection == "tabularSections":
                cols = member.get("columns")
                if isinstance(cols, list):
                    cols_path = m_path + ("columns",)
                    _check_duplicate_names(cols, cols_path, findings)
                    for c_index, col in enumerate(cols):
                        if not isinstance(col, dict):
                            continue
                        c_path = cols_path + (c_index,)
                        c_status = col.get("status")
                        c_name = col.get("name") or ""
                        if c_status == "removed":
                            if not _has_note(col):
                                findings.append(Finding(
                                    "warning", "ОБЩ-11", c_path,
                                    f"у удаляемой колонки {c_name!r} укажите в note порядок вывода (std 534)",
                                ))
                            continue
                        if c_status != "existing":
                            _check_name_and_synonym(c_name, col.get("synonym"), c_path,
                                                    check_required_synonym=False, findings=findings)
                            _check_type_rules(col, c_path, objects, metadata,
                                              is_dimension=False, allow_index_hint=False,
                                              findings=findings, member_name=c_name)


def _check_catalog(fqn: str, obj: dict, obj_path: tuple, objects: dict, findings: list[Finding]) -> None:
    status = obj.get("status")
    if status in ("existing", "deprecated"):
        return

    # Базовый минимум явных решений для нового справочника (иерархия и код)
    if status == "new":
        if "hierarchical" not in obj:
            findings.append(Finding(
                "error", "МИН", obj_path + ("hierarchical",),
                "для нового справочника обязательно явно задать hierarchical (иерархия)",
            ))
        if "codeLength" not in obj:
            findings.append(Finding(
                "error", "МИН", obj_path + ("codeLength",),
                "для нового справочника обязательно явно задать codeLength (0 - без кода)",
            ))

    if obj.get("analyticsKey") is True:
        code_len = obj.get("codeLength")
        if isinstance(code_len, int) and not isinstance(code_len, bool) and code_len > 0 and not _has_note(obj):
            findings.append(Finding(
                "warning", "РН-13", obj_path + ("codeLength",),
                "справочник-ключ аналитики обычно создаётся без кода (codeLength: 0)",
            ))
        idx_reg = obj.get("keyIndexRegister")
        if isinstance(idx_reg, str) and idx_reg not in objects:
            findings.append(Finding(
                "warning", "РН-13", obj_path + ("keyIndexRegister",),
                f"регистр-индекс ключа {idx_reg} не описан в objects",
            ))


def _check_document(fqn: str, obj: dict, obj_path: tuple, objects: dict, metadata,
                    findings: list[Finding]) -> None:
    status = obj.get("status")
    if status in ("existing", "deprecated"):
        return

    is_new = status == "new"
    posting = obj.get("posting")
    raw_attrs = _as_list(obj.get("attributes"))
    raw_ts = _as_list(obj.get("tabularSections"))

    # МИН-ДОК: минимум описания нового документа
    if is_new:
        if not _has_text(obj, "purpose"):
            findings.append(Finding("error", "МИН-ДОК", obj_path + ("purpose",), "для нового документа обязательно указать purpose"))
        for prop in DOC_MIN_NUMBERING:
            if prop not in obj:
                findings.append(Finding("error", "МИН-ДОК", obj_path + (prop,), f"для нового документа обязательно задать {prop}"))
        if posting is None:
            findings.append(Finding("error", "МИН-ДОК", obj_path + ("posting",), "для нового документа обязательно задать posting (Allow/Deny)"))
        elif posting == "Deny":
            if not _has_note(obj):
                findings.append(Finding(
                    "error", "ДОК-04", obj_path + ("note",),
                    "для непроводимого документа (posting: Deny) обязательно обоснование в note (std 603)",
                ))
        elif posting == "Allow":
            for prop in DOC_MIN_POSTING_ALLOW:
                if prop not in obj:
                    findings.append(Finding(
                        "error", "МИН-ДОК", obj_path + (prop,),
                        f"для нового проводимого документа обязательно задать {prop}",
                    ))

    # Состав данных: для новых документов и добавляемых членов (`added`) обязательны type и fillChecking
    for index, attr in enumerate(raw_attrs):
        if not isinstance(attr, dict) or (not is_new and attr.get("status") in ("removed", "existing")):
            continue
        if _is_new_member(status, attr.get("status")):
            a_path = obj_path + ("attributes", index)
            if "type" not in attr:
                findings.append(Finding("error", "МИН-ДОК", a_path + ("type",), "у реквизита документа обязателен type"))
            if "fillChecking" not in attr:
                findings.append(Finding("error", "МИН-ДОК", a_path + ("fillChecking",), "у реквизита документа обязательно явно задать fillChecking"))

    for ts_index, ts in enumerate(raw_ts):
        if not isinstance(ts, dict) or (not is_new and ts.get("status") in ("removed", "existing")):
            continue
        ts_path = obj_path + ("tabularSections", ts_index)
        ts_is_new = _is_new_member(status, ts.get("status"))
        if ts_is_new and "fillChecking" not in ts:
            findings.append(Finding(
                "error", "МИН-ДОК", ts_path + ("fillChecking",),
                "у табличной части документа обязательно явно задать fillChecking",
            ))
        cols = ts.get("columns")
        if ts_is_new and (not isinstance(cols, list) or not cols):
            findings.append(Finding("error", "МИН-ДОК", ts_path + ("columns",), "у табличной части нового документа должны быть описаны колонки (columns)"))
            continue
        for c_index, col in enumerate(_as_list(cols)):
            if not isinstance(col, dict) or (not ts_is_new and col.get("status") in ("removed", "existing")):
                continue
            if _is_new_member(status if ts_is_new else None, col.get("status")) or ts_is_new:
                c_path = ts_path + ("columns", c_index)
                if "type" not in col:
                    findings.append(Finding("error", "МИН-ДОК", c_path + ("type",), "у колонки табличной части обязателен type"))
                if "fillChecking" not in col:
                    findings.append(Finding("error", "МИН-ДОК", c_path + ("fillChecking",), "у колонки табличной части обязательно явно задать fillChecking"))

    # ДОК-01: нумерация
    if obj.get("numberType") == "Number" and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-01", obj_path + ("numberType",),
            "рекомендуется строковый номер документа (numberType: String, std 473); числовой номер обоснуйте в note",
        ))
    if obj.get("numberAllowedLength") == "Fixed" and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-01", obj_path + ("numberAllowedLength",),
            "рекомендуется переменная допустимая длина номера (numberAllowedLength: Variable, std 473 п. 3.4)",
        ))
    num_len = obj.get("numberLength")
    if isinstance(num_len, int) and not isinstance(num_len, bool) and 0 < num_len < 11 and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-01", obj_path + ("numberLength",),
            f"длина номера {num_len} меньше 11 (с префиксацией БСП рекомендуется >= 11, std 473); иначе обоснуйте в note",
        ))

    # ДОК-02: уникальность и автонумерация
    if obj.get("checkUnique") is False and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-02", obj_path + ("checkUnique",),
            "контроль уникальности номера выключен (checkUnique: false) - обоснуйте в note",
        ))
    if obj.get("autonumbering") is False and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-02", obj_path + ("autonumbering",),
            "автонумерация выключена (autonumbering: false) - обоснуйте в note",
        ))

    # ДОК-05: оперативное проведение
    if posting == "Allow" and obj.get("realTimePosting") == "Allow" and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-05", obj_path + ("realTimePosting",),
            "оперативное проведение по умолчанию запрещается (realTimePosting: Deny); исключение (например, чек ККМ) обоснуйте в note",
        ))

    # ДОК-06: привилегированный режим проведения/отмены
    if posting == "Allow":
        for prop in ("postInPrivilegedMode", "unpostInPrivilegedMode"):
            if obj.get(prop) is False:
                if _has_note(obj):
                    findings.append(Finding(
                        "warning", "ДОК-06", obj_path + (prop,),
                        f"{prop}: false с обоснованием в note - проверить наличие ролей на изменение регистров на ревью (std 689 п. 1.7)",
                    ))
                else:
                    findings.append(Finding(
                        "error", "ДОК-06", obj_path + (prop,),
                        f"{prop} должен быть true (std 689 п. 1.7); исключение для корректировки регистров обоснуйте в note",
                    ))

    # ДОК-10: Комментарий (с учётом статуса члена в changed-документе)
    attrs = [a for a in raw_attrs if isinstance(a, dict) and a.get("status") != "removed"]
    comment_pair = next(
        ((idx, a) for idx, a in enumerate(raw_attrs)
         if isinstance(a, dict) and a.get("name") == "Комментарий" and a.get("status") != "removed"),
        None,
    )
    if is_new and comment_pair is None:
        findings.append(Finding(
            "warning", "ДОК-10", obj_path + ("attributes",),
            "у нового документа рекомендуется служебный реквизит Комментарий (String, length: 0, std 531)",
        ))
    elif comment_pair is not None:
        c_idx, c_attr = comment_pair
        c_status = c_attr.get("status")
        c_path = obj_path + ("attributes", c_idx)
        if c_status != "existing":
            if _is_new_member(status, c_status):
                if c_attr.get("type") != "String" or c_attr.get("length") != 0:
                    findings.append(Finding(
                        "error", "ДОК-10", c_path,
                        "реквизит Комментарий должен иметь тип String неограниченной длины (length: 0, std 531)",
                    ))
            else:
                # Изменение существующего Комментария: проверяем только явно переданные свойства
                bad_type = "type" in c_attr and c_attr.get("type") != "String"
                bad_len = "length" in c_attr and c_attr.get("length") != 0
                if bad_type or bad_len:
                    findings.append(Finding(
                        "error", "ДОК-10", c_path,
                        "реквизит Комментарий должен иметь тип String неограниченной длины (length: 0, std 531)",
                    ))
            if c_attr.get("fillChecking") == "ShowError":
                findings.append(Finding(
                    "warning", "ДОК-10", c_path + ("fillChecking",),
                    "служебный реквизит Комментарий не должен быть обязательным к заполнению (fillChecking: DontCheck)",
                ))

    # Движения документа (ДОК-04, ДОК-12, ДОК-13, ДОК-14)
    records = _as_list(obj.get("registerRecords"))
    active_records = [
        (idx, rec) for idx, rec in enumerate(records)
        if isinstance(rec, dict) and rec.get("status") != "removed"
    ]
    if posting == "Deny" and active_records:
        if _has_note(obj):
            findings.append(Finding(
                "warning", "ДОК-04", obj_path + ("registerRecords",),
                "непроводимый документ с движениями и обоснованием в note - проверить на ревью как ручную операцию (std 603 п. 2.3)",
            ))
        else:
            findings.append(Finding(
                "error", "ДОК-04", obj_path + ("registerRecords",),
                "непроводимый документ (posting: Deny) не должен иметь движений в registerRecords; для ручной операции обоснуйте в note (std 603 п. 2.3)",
            ))
    elif is_new and posting == "Allow" and not active_records and not _has_note(obj):
        findings.append(Finding(
            "warning", "ДОК-04", obj_path + ("registerRecords",),
            "проводимый документ без движений - укажите в note, зачем документ проводится (std 603 п. 6)",
        ))

    attr_names = {a.get("name") for a in attrs if isinstance(a.get("name"), str)}
    ts_map = {}
    for ts in raw_ts:
        if isinstance(ts, dict) and isinstance(ts.get("name"), str) and ts.get("status") != "removed":
            col_names = {
                c.get("name") for c in _as_list(ts.get("columns"))
                if isinstance(c, dict) and isinstance(c.get("name"), str) and c.get("status") != "removed"
            }
            ts_map[ts["name"]] = col_names

    # Контроль дублей по ДОК-13
    seen_reg_keys = {}
    for idx, rec in active_records:
        r_path = obj_path + ("registerRecords", idx)
        rec_status = rec.get("status")
        if not is_new and rec_status == "existing":
            # Существующая запись показана в changed-документе только для контекста
            continue

        rec_is_new = _is_new_member(status, rec_status)
        reg_fqn = rec.get("register")
        if not isinstance(reg_fqn, str):
            continue
        reg_kind, _ = _split_fqn(reg_fqn)
        reg_info = _effective_register_info(reg_fqn, objects, metadata)

        if not reg_info["in_block"]:
            findings.append(Finding(
                "warning", "ГРАФ", r_path + ("register",),
                f"регистр {reg_fqn} не описан в objects (добавьте его хотя бы со status: 'existing' для полноты графа)",
            ))

        # Проверка rows
        rows = rec.get("rows")
        if rec_is_new and rows is None:
            findings.append(Finding(
                "error", "МИН-ДОК", r_path + ("rows",),
                "в записи движения обязательно указать rows ('header', имя ТЧ или массив ТЧ)",
            ))
        elif rows is not None and is_new:
            row_items = [rows] if isinstance(rows, str) else _as_list(rows)
            for item in row_items:
                if isinstance(item, str) and item != "header" and item not in ts_map:
                    findings.append(Finding(
                        "error", "ГРАФ", r_path + ("rows",),
                        f"источник строк {item!r} не найден среди табличных частей документа (tabularSections)",
                    ))

        # Проверка несовместимости с независимым РС
        if reg_kind == "InformationRegister" and reg_info["writeMode"] == "Independent":
            findings.append(Finding(
                "error", "ГРАФ", r_path + ("register",),
                f"документ не может формировать движения по независимому регистру сведений {reg_fqn} (writeMode: Independent)",
            ))

        # Проверка recordType относительно вида регистра
        rec_type = rec.get("recordType")
        if reg_kind == "AccumulationRegister":
            if reg_info["registerType"] == "Balance":
                if rec_is_new and rec_type not in ("Receipt", "Expense"):
                    findings.append(Finding(
                        "error", "МИН-ДОК", r_path + ("recordType",),
                        f"для остаточного регистра {reg_fqn} обязательно указать recordType ('Receipt' или 'Expense')",
                    ))
            elif reg_info["registerType"] == "Turnovers":
                if rec_type is not None:
                    findings.append(Finding(
                        "error", "ДОК-12", r_path + ("recordType",),
                        f"для оборотного регистра {reg_fqn} (Turnovers) свойство recordType не указывается",
                    ))
        elif reg_kind == "InformationRegister" and rec_type is not None:
            findings.append(Finding(
                "error", "ДОК-12", r_path + ("recordType",),
                f"для регистра сведений {reg_fqn} свойство recordType не указывается",
            ))

        # ДОК-14: контроль остатков у Expense по Balance
        if reg_kind == "AccumulationRegister" and reg_info["registerType"] == "Balance" and rec_type == "Expense":
            ctrl = rec.get("control")
            if rec_is_new and ctrl is None:
                findings.append(Finding(
                    "error", "ДОК-14", r_path + ("control",),
                    "для расходного движения (Expense) по остаточному регистру обязательно указать control (balance, custom или none)",
                ))
            elif ctrl in ("none", "custom") and not _has_note(rec):
                findings.append(Finding(
                    "warning", "ДОК-14", r_path + ("note",),
                    f"при control: {ctrl!r} у расхода по остаточному регистру обоснуйте решение в note",
                ))

        # ДОК-13: повторяющаяся запись без различий condition / rows
        safe_rt = rec_type if isinstance(rec_type, str) else ""
        safe_cond = rec.get("condition") if isinstance(rec.get("condition"), str) else ""
        safe_rows = (
            tuple(r for r in rows if isinstance(r, str))
            if isinstance(rows, list)
            else (rows if isinstance(rows, str) else "")
        )
        dup_key = (reg_fqn, safe_rt)
        sig = (safe_cond, safe_rows)
        if dup_key in seen_reg_keys and seen_reg_keys[dup_key] == sig:
            findings.append(Finding(
                "warning", "ДОК-13", r_path,
                f"повторная запись движения по {reg_fqn} с теми же recordType, rows и condition",
            ))
        seen_reg_keys[dup_key] = sig

        # ДОК-12: проверка fields
        fields = rec.get("fields")
        if rec_is_new and (not isinstance(fields, dict) or not fields):
            if not _has_note(rec):
                findings.append(Finding(
                    "error", "МИН-ДОК", r_path + ("fields",),
                    "в записи движения обязательно заполнить fields (либо пояснить общий механизм в note)",
                ))
            continue

        if isinstance(fields, dict):
            if not fields and not _has_note(rec):
                findings.append(Finding(
                    "error", "ДОК-12", r_path + ("fields",),
                    f"в записи движения по {reg_fqn} передано пустое fields (заполните поля или поясните общий механизм в note)",
                ))
            # Исключаем пустые источники и пустые формулы `=` из заполненных полей
            filled_fields = {}
            for target_field, expr in fields.items():
                if not _field_source_valid(expr):
                    findings.append(Finding(
                        "error", "ДОК-12", r_path + ("fields", target_field),
                        f"пустой источник значения для поля {target_field!r} в движении по {reg_fqn}",
                    ))
                else:
                    filled_fields[target_field] = expr

            # 1) Все измерения регистра должны быть заполнены (для нового/добавленного движения, а для changed - при переданном fields)
            if reg_info["dimensions"]:
                missing_dims = [d for d in reg_info["dimensions"] if d not in filled_fields]
                for dim in missing_dims:
                    findings.append(Finding(
                        "error", "ДОК-12", r_path + ("fields",),
                        f"в движении по {reg_fqn} не заполнено измерение {dim!r} (риск пустого измерения и разрыва остатков, РН-12)",
                    ))
            # 2) У регистра накопления должен заполняться хотя бы один ресурс
            if reg_kind == "AccumulationRegister" and reg_info["resources"]:
                if not any(r in filled_fields for r in reg_info["resources"]):
                    findings.append(Finding(
                        "warning", "ДОК-12", r_path + ("fields",),
                        f"в движении по {reg_fqn} не заполнен ни один ресурс ({', '.join(reg_info['resources'])})",
                    ))
            # 3) У нового регистра неизвестные целевые поля - ошибка
            if reg_info["status"] == "new":
                known_reg_fields = (
                    set(reg_info["dimensions"] or [])
                    | set(reg_info["resources"] or [])
                    | set(reg_info["attributes"] or [])
                    | {"Период", "Period", "Активность", "Active"}
                )
                for target_field in fields:
                    if target_field not in known_reg_fields:
                        findings.append(Finding(
                            "error", "ДОК-12", r_path + ("fields", target_field),
                            f"поле {target_field!r} отсутствует в составе регистра {reg_fqn}",
                        ))
            # 4) Для нового документа проверяем первый сегмент прямого источника данных
            if is_new:
                for target_field, expr in filled_fields.items():
                    if expr.lstrip().startswith("="):
                        continue
                    head, _, tail = expr.strip().partition(".")
                    if head in DOCUMENT_STANDARD_FIELDS or head in attr_names:
                        continue
                    if head in ts_map:
                        col = tail.split(".", 1)[0] if tail else ""
                        if col and col not in ts_map[head] and col not in ("НомерСтроки", "LineNumber"):
                            findings.append(Finding(
                                "warning", "ДОК-12", r_path + ("fields", target_field),
                                f"колонка {col!r} в источнике {expr!r} не найдена в табличной части {head!r}",
                            ))
                        continue
                    findings.append(Finding(
                        "warning", "ДОК-12", r_path + ("fields", target_field),
                        f"источник {expr!r} не найден среди реквизитов и табличных частей документа (проверьте ДОК-08)",
                    ))


def _check_accumulation_register(fqn: str, obj: dict, obj_path: tuple, objects: dict,
                                 analytics_keys: dict[str, set[str]],
                                 recorders: list[tuple[str, dict]], readers: list[str],
                                 metadata, findings: list[Finding]) -> None:
    status = obj.get("status")
    if status in ("existing", "deprecated"):
        return

    is_new = status == "new"
    reg_type = obj.get("registerType")
    if reg_type is None and metadata is not None:
        md = _find_in_metadata(fqn, obj, metadata)
        if md is not None:
            reg_type = md.properties.get("registerType")

    # МИН-РН: минимум нового регистра накопления
    if is_new:
        if not _has_text(obj, "purpose"):
            findings.append(Finding("error", "МИН-РН", obj_path + ("purpose",), "для нового регистра накопления обязательно указать purpose"))
        if "registerType" not in obj:
            findings.append(Finding("error", "МИН-РН", obj_path + ("registerType",), "для нового регистра накопления обязательно задать registerType (Balance/Turnovers)"))
        if "enableTotalsSplitting" not in obj:
            findings.append(Finding("error", "МИН-РН", obj_path + ("enableTotalsSplitting",), "для нового регистра накопления обязательно явно задать enableTotalsSplitting"))

    # РН-09: выключенное разделение итогов
    if obj.get("enableTotalsSplitting") is False and not _has_note(obj):
        findings.append(Finding(
            "warning", "РН-09", obj_path + ("enableTotalsSplitting",),
            "разделение итогов выключено (enableTotalsSplitting: false) - обоснуйте в note (регламентная однопоточная запись и т.п., std 664)",
        ))

    # Измерения: МИН-РН, РН-02, РН-03, РН-04, РН-05, РН-13
    raw_dims = _as_list(obj.get("dimensions"))
    active_dims = [
        (idx, d) for idx, d in enumerate(raw_dims)
        if isinstance(d, dict) and d.get("status") != "removed"
    ]
    if is_new and not active_dims:
        findings.append(Finding("error", "МИН-РН", obj_path + ("dimensions",), "у нового регистра накопления должно быть хотя бы одно измерение"))

    if len(active_dims) > MAX_DIMENSIONS_HINT:
        findings.append(Finding(
            "warning", "РН-05", obj_path + ("dimensions",),
            f"число измерений ({len(active_dims)}) превышает {MAX_DIMENSIONS_HINT} - проверьте, нельзя ли свернуть часть полей в ключ аналитики (РН-13) или вынести в реквизиты",
        ))

    used_keys = []
    for idx, dim in active_dims:
        d_path = obj_path + ("dimensions", idx)
        d_status = dim.get("status")
        d_is_new = _is_new_member(status, d_status)
        if d_is_new:
            if "type" not in dim:
                findings.append(Finding("error", "МИН-РН", d_path + ("type",), "у измерения регистра накопления обязателен type"))
            if not _has_text(dim, "purpose"):
                findings.append(Finding("error", "РН-03", d_path + ("purpose",), "у каждого измерения регистра накопления обязательно указать purpose"))
            if reg_type == "Turnovers" and "useInTotals" not in dim:
                findings.append(Finding("error", "РН-02", d_path + ("useInTotals",), "для оборотного регистра (Turnovers) у каждого измерения обязательно явно задать useInTotals"))

        if reg_type == "Balance" and dim.get("useInTotals") is False:
            findings.append(Finding(
                "error", "РН-02", d_path + ("useInTotals",),
                "у остаточного регистра накопления (Balance) все измерения участвуют в итогах; useInTotals: false запрещено платформой",
            ))

        expanded = _resolve_types(dim.get("type"), objects, metadata)
        if is_new or d_status != "existing":
            if "ValueStorage" in expanded:
                findings.append(Finding(
                    "error", "РН-04", d_path + ("type",),
                    "ХранилищеЗначения (ValueStorage) не может использоваться в измерении регистра",
                ))
            elif len(expanded) == 1 and expanded[0] in SUSPICIOUS_DIM_PRIMITIVES:
                findings.append(Finding(
                    "warning", "РН-04", d_path + ("type",),
                    f"измерение типа {expanded[0]} - проверить на ревью (String: риск построчного учёта, Boolean: признак вместо перечисления/ресурса, Date: дубль Период)",
                ))

        for token in expanded:
            if token.startswith("CatalogRef."):
                cat_fqn = "Catalog." + token.split(".", 1)[1]
                if cat_fqn in analytics_keys:
                    used_keys.append((dim.get("name"), cat_fqn, analytics_keys[cat_fqn]))

    # РН-13: дублирование полей ключа аналитики в измерениях того же регистра
    if used_keys:
        for idx, dim in active_dims:
            d_name = dim.get("name") or ""
            expanded = _resolve_types(dim.get("type"), objects, metadata)
            for key_dim_name, key_fqn, key_fields in used_keys:
                if d_name == key_dim_name:
                    continue
                candidates = {d_name}
                for token in expanded:
                    candidates.add(token)
                    if "." in token:
                        prefix, target = token.split(".", 1)
                        candidates.add(target)
                        if prefix.endswith("Ref"):
                            candidates.add(f"{prefix[:-3]}.{target}")
                overlap = candidates & key_fields
                if overlap:
                    findings.append(Finding(
                        "error", "РН-13", obj_path + ("dimensions", idx),
                        f"измерение {d_name!r} дублирует поле ключа аналитики {key_fqn} в том же регистре",
                    ))

    # Ресурсы: МИН-РН, РН-06
    raw_resources = _as_list(obj.get("resources"))
    active_resources = [
        (idx, r) for idx, r in enumerate(raw_resources)
        if isinstance(r, dict) and r.get("status") != "removed"
    ]
    if is_new and not active_resources:
        findings.append(Finding("error", "МИН-РН", obj_path + ("resources",), "у нового регистра накопления должен быть хотя бы один ресурс"))

    for idx, res in active_resources:
        r_path = obj_path + ("resources", idx)
        r_status = res.get("status")
        r_is_new = _is_new_member(status, r_status)
        if r_is_new:
            if "type" not in res:
                findings.append(Finding("error", "МИН-РН", r_path + ("type",), "у ресурса регистра накопления обязателен type"))
            if not _has_text(res, "unit"):
                findings.append(Finding("error", "РН-06", r_path + ("unit",), "у ресурса регистра накопления обязательно указать unit (единицу измерения и знак)"))
            if not _has_text(res, "purpose"):
                findings.append(Finding("error", "МИН-РН", r_path + ("purpose",), "у ресурса регистра накопления обязательно указать purpose"))
        if "type" in res and (is_new or r_status != "existing"):
            ok_num, _ = _is_numeric_defined_or_number(res.get("type"), objects, metadata)
            if not ok_num:
                findings.append(Finding(
                    "error", "РН-06", r_path + ("type",),
                    "ресурс регистра накопления может иметь только числовой тип (Number или числовой DefinedType)",
                ))
            else:
                quals = _resolve_numeric_qualifiers(res, objects, metadata)
                if quals is not None:
                    missing = [q for q in ("digits", "fractionDigits") if q not in quals]
                    if missing:
                        findings.append(Finding(
                            "warning", "РН-06", r_path + (missing[0],),
                            f"у числового ресурса не задана полная точность ({', '.join(missing)})",
                        ))

    # Реквизиты регистра
    for idx, attr in enumerate(_as_list(obj.get("attributes"))):
        if not isinstance(attr, dict) or (not is_new and attr.get("status") in ("removed", "existing")):
            continue
        if _is_new_member(status, attr.get("status")):
            a_path = obj_path + ("attributes", idx)
            if "type" not in attr:
                findings.append(Finding("error", "МИН-РН", a_path + ("type",), "у реквизита регистра накопления обязателен type"))
            if not _has_text(attr, "purpose"):
                findings.append(Finding("error", "МИН-РН", a_path + ("purpose",), "у реквизита регистра накопления обязательно указать purpose"))

    # РН-11 и РН-12: связи в графе (только для status: "new", т.к. у changed/existing граф может быть неполным)
    if is_new:
        if not recorders:
            severity = "warning" if _has_note(obj) else "error"
            findings.append(Finding(
                severity, "РН-11", obj_path,
                "у нового регистра накопления нет ни одного регистратора в objects",
            ))
        elif reg_type == "Balance":
            rec_types = {rec.get("recordType") for _, rec in recorders if isinstance(rec.get("recordType"), str)}
            if "Receipt" not in rec_types:
                severity = "warning" if _has_note(obj) else "error"
                findings.append(Finding(
                    severity, "РН-11", obj_path,
                    "у остаточного регистра накопления (Balance) нет ни одного приходного регистратора (Receipt)",
                ))
            if "Expense" not in rec_types:
                severity = "warning" if _has_note(obj) else "error"
                findings.append(Finding(
                    severity, "РН-11", obj_path,
                    "у остаточного регистра накопления (Balance) нет ни одного расходного регистратора (Expense); если расход в другом этапе - укажите в note",
                ))

        if not readers and not _has_note(obj):
            findings.append(Finding(
                "warning", "РН-12", obj_path,
                "у нового регистра накопления нет читателей среди отчётов блока (Report.sources); если читается кодом/обработкой - укажите в note",
            ))


def _check_information_register(fqn: str, obj: dict, obj_path: tuple,
                                recorders: list[tuple[str, dict]], readers: list[str],
                                metadata, findings: list[Finding]) -> None:
    status = obj.get("status")
    if status in ("existing", "deprecated"):
        return

    md = _find_in_metadata(fqn, obj, metadata) if status == "changed" else None
    md_props = md.properties if md is not None else {}

    periodicity = obj.get("informationRegisterPeriodicity", md_props.get("informationRegisterPeriodicity"))
    write_mode = obj.get("writeMode", md_props.get("writeMode"))
    main_filter_on_period = obj.get("mainFilterOnPeriod", md_props.get("mainFilterOnPeriod"))

    # Минимум явных решений для нового РС (периодичность и режим записи)
    if status == "new":
        if "informationRegisterPeriodicity" not in obj:
            findings.append(Finding(
                "error", "МИН", obj_path + ("informationRegisterPeriodicity",),
                "для нового регистра сведений обязательно явно задать informationRegisterPeriodicity",
            ))
        if "writeMode" not in obj:
            findings.append(Finding(
                "error", "МИН", obj_path + ("writeMode",),
                "для нового регистра сведений обязательно явно задать writeMode (Independent/RecorderSubordinate)",
            ))

    # Ограничение платформы: RecorderPosition только при RecorderSubordinate
    if periodicity == "RecorderPosition" and write_mode == "Independent":
        findings.append(Finding(
            "error", "ГРАФ", obj_path + ("informationRegisterPeriodicity",),
            "периодичность 'RecorderPosition' возможна только при writeMode: 'RecorderSubordinate'",
        ))

    if write_mode == "RecorderSubordinate" and main_filter_on_period is True:
        findings.append(Finding(
            "warning", "ГРАФ", obj_path + ("mainFilterOnPeriod",),
            "основной отбор по периоду (mainFilterOnPeriod: true) не используется у подчинённых регистров сведений",
        ))

    # Итоги среза первых/последних (платформа и std 708)
    for slice_prop in ("enableTotalsSliceFirst", "enableTotalsSliceLast"):
        slice_val = obj.get(slice_prop, md_props.get(slice_prop))
        if slice_val is True:
            if periodicity == "Nonperiodical":
                findings.append(Finding(
                    "error", "ГРАФ", obj_path + (slice_prop,),
                    f"{slice_prop}: true недопустимо для непериодического регистра сведений (Nonperiodical)",
                ))
            elif obj.get(slice_prop) is True and not _has_note(obj):
                findings.append(Finding(
                    "warning", "ГРАФ", obj_path + (slice_prop,),
                    f"итоги среза ({slice_prop}: true) включаются только при обосновании по std 708 - зафиксируйте в note",
                ))

    # Регистраторы для нового подчинённого регистра сведений
    if status == "new" and write_mode == "RecorderSubordinate" and not recorders:
        severity = "warning" if _has_note(obj) else "error"
        findings.append(Finding(
            severity, "ГРАФ", obj_path,
            "у нового подчинённого регистра сведений (RecorderSubordinate) нет ни одного регистратора в objects",
        ))

    if status == "new" and not readers and not _has_note(obj):
        findings.append(Finding(
            "warning", "РН-12", obj_path,
            "у нового регистра сведений нет читателей среди отчётов блока (Report.sources); если читается кодом/обработкой - укажите в note",
        ))
