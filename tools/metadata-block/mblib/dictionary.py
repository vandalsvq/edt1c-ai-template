"""Словарь русских названий метаданных (`dictionary-ru.json`) и форматирование значений."""

from __future__ import annotations

import json
from pathlib import Path

from . import DICTIONARY_PATH


def load_dictionary(path: Path = DICTIONARY_PATH) -> dict:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def kind_ru(dictionary: dict, kind: str) -> str:
    return dictionary.get("kinds", {}).get(kind, kind)


def prop_ru(dictionary: dict, prop: str) -> str:
    return dictionary.get("properties", {}).get(prop, prop)


def value_ru(dictionary: dict, prop: str, value) -> str:
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, list):
        return ", ".join(value_ru(dictionary, prop, item) for item in value)
    text = str(value)
    return dictionary.get("values", {}).get(prop, {}).get(text, text)


def fqn_ru(dictionary: dict, fqn: str) -> str:
    """`Catalog.Склады` -> `Справочник.Склады`, `Subsystem.А.Subsystem.Б` -> `А / Б`."""
    if not isinstance(fqn, str) or "." not in fqn:
        return str(fqn)
    if fqn.startswith("Subsystem."):
        parts = [part for part in fqn.split(".") if part != "Subsystem"]
        return " / ".join(parts)
    kind, rest = fqn.split(".", 1)
    ru_kind = dictionary.get("kinds", {}).get(kind)
    if ru_kind:
        return f"{ru_kind}.{rest}"
    return fqn


def type_token_ru(dictionary: dict, token: str) -> str:
    """`CatalogRef.Склады` -> `СправочникСсылка.Склады`, `String` -> `Строка`."""
    types_map = dictionary.get("types", {})
    if token in types_map:
        return types_map[token]
    if "." in token:
        prefix, name = token.split(".", 1)
        if prefix in types_map:
            return f"{types_map[prefix]}.{name}"
    return token


def format_type(dictionary: dict, item: dict) -> str:
    """Человекочитаемый тип с квалификаторами: `Строка (250)`, `Число (15, 3, >= 0)`, `Дата`."""
    raw = item.get("type")
    if not raw:
        return ""
    tokens = raw if isinstance(raw, list) else [raw]
    parts = []
    for token in tokens:
        base = type_token_ru(dictionary, token)
        if token == "String":
            quals = []
            if "length" in item:
                quals.append("неограниченная" if item["length"] == 0 else str(item["length"]))
            if item.get("allowedLength") == "Fixed":
                quals.append("фикс.")
            if quals:
                base = f"{base} ({', '.join(quals)})"
        elif token == "Number":
            quals = []
            if "digits" in item:
                quals.append(str(item["digits"]))
                if "fractionDigits" in item:
                    quals.append(str(item["fractionDigits"]))
            if item.get("nonNegative") is True:
                quals.append(">= 0")
            if quals:
                base = f"{base} ({', '.join(quals)})"
        elif token == "Date":
            frac = item.get("dateFractions")
            if frac:
                base = value_ru(dictionary, "dateFractions", frac)
        parts.append(base)
    return ", ".join(parts)


def translate(dictionary: dict, query: str, validator=None) -> list[str]:
    """Двусторонний поиск термина в `dictionary-ru.json` (английский <-> русский)."""
    needle = query.strip()
    if not needle:
        return []
    low = needle.lower()
    results = []

    def mark(prop: str) -> str:
        if validator is None:
            return ""
        text = validator.platform_mark(prop)
        return f" [{text}]" if text else ""

    # Поддержка `prop=Value`
    if "=" in needle:
        prop, val = needle.split("=", 1)
        prop_name = prop.strip()
        val_name = val.strip()
        values_map = dictionary.get("values", {}).get(prop_name, {})
        if val_name in values_map:
            results.append(f"{prop_name}={val_name} -> {prop_ru(dictionary, prop_name)}: {values_map[val_name]}{mark(prop_name)}")
            return results
        for eng, rus in values_map.items():
            if rus.lower() == val_name.lower():
                results.append(f"{prop_name}={rus} -> {prop_name}={eng}{mark(prop_name)}")
        return results

    for section, label in (("kinds", "вид"), ("types", "тип"), ("properties", "свойство")):
        for eng, rus in dictionary.get(section, {}).items():
            suffix = mark(eng) if section == "properties" else ""
            if eng.lower() == low:
                results.append(f"{eng} ({label}) -> {rus}{suffix}")
            elif rus.lower() == low:
                results.append(f"{rus} ({label}) -> {eng}{suffix}")

    for prop, mapping in dictionary.get("values", {}).items():
        for eng, rus in mapping.items():
            if eng.lower() == low:
                results.append(f"{prop}={eng} (значение) -> {rus}")
            elif rus.lower() == low:
                results.append(f"{rus} (значение {prop}) -> {eng}")

    if not results:
        # Мягкий подстрочный поиск, если точного совпадения нет
        for section, label in (("kinds", "вид"), ("types", "тип"), ("properties", "свойство")):
            for eng, rus in dictionary.get(section, {}).items():
                if low in eng.lower() or low in rus.lower():
                    suffix = mark(eng) if section == "properties" else ""
                    results.append(f"{eng} ({label}) -> {rus}{suffix}")
    return results
