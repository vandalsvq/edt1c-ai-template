"""Чтение объектов из исходников 1С (`.mdo` / выгрузка) через общую библиотеку `tools/mdolib`.

Используется для:
- подключения метаданных существующих объектов в `metadatablock.py check --src <src>`;
- извлечения черновика `метаданные.json` по подсистеме или списку FQN (`metadatablock.py inspect`).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parents[2])
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from mdolib import MetaObject, Metadata, subsystem_objects  # noqa: E402

SUPPORTED_OBJECT_KINDS = {
    "Catalog",
    "Enum",
    "ChartOfCharacteristicTypes",
    "DefinedType",
    "Constant",
    "Document",
    "DocumentJournal",
    "AccumulationRegister",
    "InformationRegister",
    "Report",
    "DataProcessor",
    "ChartOfAccounts",
    "AccountingRegister",
    "ChartOfCalculationTypes",
    "CalculationRegister",
    "BusinessProcess",
    "Task",
}

_XML_TYPE_MAP = {
    "xs:string": "String",
    "xs:decimal": "Number",
    "xs:dateTime": "Date",
    "xs:boolean": "Boolean",
}

_ALLOWED_TYPE_PREFIXES = (
    "CatalogRef.", "DocumentRef.", "EnumRef.",
    "ChartOfCharacteristicTypesRef.", "ChartOfAccountsRef.", "ChartOfCalculationTypesRef.",
    "ExchangePlanRef.", "BusinessProcessRef.", "TaskRef.", "BusinessProcessRoutePointRef.",
    "DefinedType.", "Characteristic.",
)
_ALLOWED_TYPE_EXACT = {
    "String", "Number", "Date", "Boolean", "ValueStorage", "UUID",
    "AnyRef", "CatalogRef", "DocumentRef", "EnumRef",
}


def normalize_type_token(item) -> str:
    """Привести имя типа из `.mdo` или выгрузки конфигуратора к токену `метаданные.json`."""
    text = re.sub(r"^(cfg|d\d+p\d+):", "", str(item).strip())
    return _XML_TYPE_MAP.get(text, text)


def _normalize_types(raw_types: list) -> str | list[str] | None:
    cleaned = []
    for item in raw_types or []:
        text = normalize_type_token(item)
        if text in _ALLOWED_TYPE_EXACT or text.startswith(_ALLOWED_TYPE_PREFIXES):
            if text not in cleaned:
                cleaned.append(text)
    if not cleaned:
        return None
    return cleaned[0] if len(cleaned) == 1 else cleaned


def _apply_type_and_qualifiers(target: dict, types: list, qualifiers: dict) -> None:
    norm = _normalize_types(types)
    if norm is not None:
        target["type"] = norm
    for key in ("length", "allowedLength", "digits", "fractionDigits", "nonNegative", "dateFractions"):
        if key in (qualifiers or {}) and qualifiers[key] is not None:
            target[key] = qualifiers[key]


def _member_to_dict(attr, kind: str, role: str) -> dict:
    entry = {"name": attr.name}
    if attr.title:
        entry["synonym"] = attr.title
    _apply_type_and_qualifiers(entry, attr.types, attr.qualifiers)
    if role == "dimension" and kind == "AccumulationRegister":
        if attr.use_in_totals is not None:
            entry["useInTotals"] = attr.use_in_totals
        if attr.deny_incomplete_values is not None:
            entry["denyIncompleteValues"] = attr.deny_incomplete_values
        if attr.indexing and attr.indexing in ("DontIndex", "Index"):
            entry["indexing"] = attr.indexing
        if attr.fill_checking:
            entry["fillChecking"] = attr.fill_checking
    elif role == "dimension" and kind == "InformationRegister":
        if attr.master is not None:
            entry["master"] = attr.master
        if attr.main_filter is not None:
            entry["mainFilter"] = attr.main_filter
        if attr.deny_incomplete_values is not None:
            entry["denyIncompleteValues"] = attr.deny_incomplete_values
        if attr.indexing and attr.indexing in ("DontIndex", "Index"):
            entry["indexing"] = attr.indexing
        if attr.fill_checking:
            entry["fillChecking"] = attr.fill_checking
    elif role == "resource":
        if attr.fill_checking:
            entry["fillChecking"] = attr.fill_checking
        if kind == "InformationRegister" and attr.indexing in ("DontIndex", "Index"):
            entry["indexing"] = attr.indexing
    else:
        if attr.fill_checking:
            entry["fillChecking"] = attr.fill_checking
        if attr.indexing:
            if kind in ("AccumulationRegister", "InformationRegister", "AccountingRegister", "CalculationRegister"):
                if attr.indexing in ("DontIndex", "Index"):
                    entry["indexing"] = attr.indexing
            else:
                entry["indexing"] = attr.indexing
    return entry


def meta_object_to_dict(obj: MetaObject, status: str = "new") -> dict:
    """Преобразовать `MetaObject` из `mdolib` в структуру объекта `метаданные.json`."""
    data: dict = {"status": status}
    if obj.synonym:
        data["synonym"] = obj.synonym
    for key, val in obj.properties.items():
        data[key] = val

    if obj.kind in ("DefinedType", "Constant", "ChartOfCharacteristicTypes"):
        _apply_type_and_qualifiers(data, obj.types, obj.qualifiers)

    if obj.kind == "Catalog" and obj.owners:
        data["owners"] = list(obj.owners)
    if obj.kind == "Document" and obj.based_on_list:
        data["basedOn"] = list(obj.based_on_list)

    if obj.kind == "Enum" and obj.values:
        data["enumValues"] = [
            {"name": name, **({"synonym": syn} if syn else {})}
            for name, syn in obj.values.items()
        ]

    if obj.dimensions:
        data["dimensions"] = [_member_to_dict(d, obj.kind, "dimension") for d in obj.dimensions.values()]
    if obj.resources:
        data["resources"] = [_member_to_dict(r, obj.kind, "resource") for r in obj.resources.values()]
    if obj.own_attributes:
        data["attributes"] = [_member_to_dict(a, obj.kind, "attribute") for a in obj.own_attributes.values()]

    if obj.tabular:
        sections = []
        for ts in obj.tabular.values():
            sec = {"name": ts.name}
            if ts.title:
                sec["synonym"] = ts.title
            if ts.fill_checking:
                sec["fillChecking"] = ts.fill_checking
            sec["columns"] = [_member_to_dict(col, obj.kind, "column") for col in ts.columns.values()]
            sections.append(sec)
        data["tabularSections"] = sections

    if obj.kind == "Document" and obj.register_records:
        data["registerRecords"] = [
            {"register": reg} for reg in obj.register_records
            if reg.split(".", 1)[0] in ("AccumulationRegister", "InformationRegister",
                                        "AccountingRegister", "CalculationRegister")
        ]

    return data


def extract_block(src: Path, fqns: list[str], block_name: str, edt: bool = True,
                  status: str = "new", subsystems: list[str] | None = None) -> dict:
    """Собрать черновик `метаданные.json` по списку FQN из исходников конфигурации."""
    md = Metadata(src, edt=edt)
    objects = {}
    for fqn in fqns:
        kind = fqn.split(".", 1)[0] if "." in fqn else ""
        if kind not in SUPPORTED_OBJECT_KINDS:
            continue
        obj = md.by_full_name(fqn)
        if obj is not None:
            objects[fqn] = meta_object_to_dict(obj, status=status)
    result = {
        "version": 1,
        "block": block_name,
        "objects": objects,
    }
    if subsystems:
        result["subsystems"] = subsystems
    return result


def extract_subsystem(src: Path, subsystem_path: str, edt: bool = True,
                      status: str = "new", recursive: bool = True) -> dict:
    """Собрать черновик `метаданные.json` по подсистеме EDT."""
    fqns = subsystem_objects(src, subsystem_path, recursive=recursive)
    parts = [part for part in subsystem_path.split(".") if part and part != "Subsystem"]
    sub_fqn = ".".join(f"Subsystem.{part}" for part in parts)
    title = " / ".join(parts) if parts else subsystem_path
    subsystems = [sub_fqn] if sub_fqn else None
    return extract_block(src, fqns, block_name=title, edt=edt, status=status, subsystems=subsystems)
