"""Проверка `метаданные.json` по JSON Schema (Draft 2020-12) без внешних зависимостей.

Поддержаны все ключевые слова `metadata-block.schema.json`, включая `patternProperties`,
`minProperties`, `minLength`, `minItems`, `minimum`, `maximum`, `allOf`, `oneOf`,
`additionalProperties`, `unevaluatedProperties` и реестр `x-platform`.
Схема с неподдержанным ключевым словом отвергается (`SchemaError`), чтобы правки схемы
не проверялись молча наполовину.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_KEYWORDS = {
    "$schema", "$id", "$defs", "$ref", "title", "description",
    "type", "const", "enum", "pattern",
    "minimum", "maximum", "minLength", "minItems", "minProperties",
    "properties", "patternProperties", "required",
    "additionalProperties", "unevaluatedProperties",
    "items", "allOf", "oneOf",
}

PLATFORM_GROUPS = {
    "model": "нет в 1С",
    "indirect": "в 1С не напрямую",
}

TYPE_NAMES = {
    "object": "объект",
    "array": "массив",
    "string": "строка",
    "integer": "целое число",
    "number": "число",
    "boolean": "булево",
    "null": "null",
}

PATTERN_HINTS = {
    "name": "не имя 1С (буквы, цифры, _, не с цифры)",
    "fqn": "не FQN объекта метаданных (например, Catalog.Склады)",
    "subsystemFqn": "не FQN подсистемы (например, Subsystem.Склад)",
    "roleFqn": "не FQN роли (например, Role.ОсновнаяРоль)",
    "registerFqn": "не FQN регистра (AccumulationRegister.*, InformationRegister.*, ...)",
    "sourceObjectFqn": "не FQN источника данных (Вид.Имя или Вид.Имя.ТабличнаяЧасть)",
    "valueTypeToken": "не тип значения 1С (String, Number, CatalogRef.Имя, DefinedType.Имя, ...)",
}


class SchemaError(Exception):
    """Схема использует то, чего валидатор не умеет."""


@dataclass
class Finding:
    """Замечание проверки: уровень (`error` / `warning`), код правила, путь, текст."""

    severity: str
    rule: str
    path: tuple
    message: str

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "rule": self.rule,
            "path": format_path(self.path),
            "message": self.message,
        }


def format_path(path) -> str:
    """Путь вида `objects.Document.ПоступлениеТоваров.registerRecords[0].fields`."""
    text = ""
    for part in path:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += ("." if text else "") + str(part)
    return text or "(корень)"


def json_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


def type_matches(value, expected: str) -> bool:
    actual = json_type(value)
    if expected == "number":
        return actual in ("integer", "number")
    return actual == expected


class SchemaValidator:
    """Валидатор описания блока по загруженной JSON Schema."""

    def __init__(self, schema: dict):
        self.schema = schema
        self.defs = schema.get("$defs", {})
        self._check_keywords(schema, "#")
        self.def_names = {id(node): name for name, node in self.defs.items()}
        self.owners = self._collect_owners()
        self.platform = self._load_platform()

    @classmethod
    def from_file(cls, path: Path) -> "SchemaValidator":
        with open(path, encoding="utf-8") as file:
            return cls(json.load(file))

    def _check_keywords(self, node, where: str) -> None:
        if not isinstance(node, dict):
            raise SchemaError(f"{where}: узел схемы не объект")
        allowed = SUPPORTED_KEYWORDS | ({"x-platform"} if where == "#" else set())
        unknown = set(node) - allowed
        if unknown:
            raise SchemaError(f"{where}: не поддержано {sorted(unknown)}")
        for name, sub in node.get("properties", {}).items():
            self._check_keywords(sub, f"{where}/properties/{name}")
        for pattern, sub in node.get("patternProperties", {}).items():
            try:
                re.compile(pattern)
            except re.error as error:
                raise SchemaError(f"{where}/patternProperties/{pattern}: неверный regex - {error}")
            self._check_keywords(sub, f"{where}/patternProperties/{pattern}")
        for name, sub in node.get("$defs", {}).items():
            self._check_keywords(sub, f"{where}/$defs/{name}")
        if "items" in node:
            self._check_keywords(node["items"], f"{where}/items")
        for key in ("allOf", "oneOf"):
            for index, sub in enumerate(node.get(key, [])):
                self._check_keywords(sub, f"{where}/{key}/{index}")
        if isinstance(node.get("additionalProperties"), dict):
            if "properties" in node or "patternProperties" in node:
                raise SchemaError(
                    f"{where}/additionalProperties: схема значений - только у словаря без properties"
                )
            self._check_keywords(node["additionalProperties"], f"{where}/additionalProperties")
        elif "additionalProperties" in node and node["additionalProperties"] is not False:
            raise SchemaError(f"{where}/additionalProperties: поддержано false или схема значений словаря")
        if "unevaluatedProperties" in node and node["unevaluatedProperties"] is not False:
            raise SchemaError(f"{where}/unevaluatedProperties: поддержано только false")

    def _collect_property_names(self, node, names: set) -> None:
        if not isinstance(node, dict):
            return
        for prop, sub in node.get("properties", {}).items():
            if not prop.startswith("$"):
                names.add(prop)
            self._collect_property_names(sub, names)
        for sub in node.get("patternProperties", {}).values():
            self._collect_property_names(sub, names)
        for sub in node.get("$defs", {}).values():
            self._collect_property_names(sub, names)
        if "items" in node:
            self._collect_property_names(node["items"], names)
        for key in ("allOf", "oneOf"):
            for sub in node.get(key, []):
                self._collect_property_names(sub, names)
        if isinstance(node.get("additionalProperties"), dict):
            self._collect_property_names(node["additionalProperties"], names)

    def property_names(self) -> set:
        """Все свойства схемы: корень, $defs и вложенные объекты."""
        names = set()
        self._collect_property_names(self.schema, names)
        return names

    def _load_platform(self) -> dict:
        registry = self.schema.get("x-platform", {})
        if not isinstance(registry, dict) or set(registry) - set(PLATFORM_GROUPS):
            raise SchemaError(f"#/x-platform: ожидаются группы {sorted(PLATFORM_GROUPS)}")
        known = self.property_names()
        platform = {}
        for group, entries in registry.items():
            if not isinstance(entries, dict):
                raise SchemaError(f"#/x-platform/{group}: ожидается объект свойство -> пояснение")
            for prop, text in entries.items():
                where = f"#/x-platform/{group}/{prop}"
                if prop not in known:
                    raise SchemaError(f"{where}: такого свойства в схеме нет")
                if prop in platform:
                    raise SchemaError(f"{where}: свойство уже в группе {platform[prop][0]}")
                if not isinstance(text, str) or not text.strip():
                    raise SchemaError(f"{where}: нужно пояснение строкой")
                platform[prop] = (group, text)
        return platform

    def platform_mark(self, prop: str) -> str:
        """Пометка свойства вне платформы для человека; пусто - свойство платформы."""
        if prop not in self.platform:
            return ""
        group, text = self.platform[prop]
        return f"{PLATFORM_GROUPS[group]}: {text}"

    def resolve(self, node: dict) -> dict:
        seen = set()
        while "$ref" in node:
            ref = node["$ref"]
            if ref in seen:
                raise SchemaError(f"циклическая ссылка {ref}")
            seen.add(ref)
            if not ref.startswith("#/"):
                raise SchemaError(f"внешняя ссылка не поддержана: {ref}")
            target = self.schema
            for part in ref[2:].split("/"):
                target = target[part]
            node = target
        return node

    def evaluated_properties(self, node: dict) -> set:
        node = self.resolve(node)
        names = set(node.get("properties", {}))
        for sub in node.get("allOf", []):
            names |= self.evaluated_properties(sub)
        return names

    def _collect_owners(self) -> dict:
        """Свойство -> виды объектов метаданных (Catalog, Document, ...), у которых оно есть."""
        owners = {}
        for name, node in self.defs.items():
            if not name or not name[0].isupper():
                continue
            for prop in self.evaluated_properties(node):
                owners.setdefault(prop, set()).add(name)
        return owners

    def validate(self, instance) -> list[Finding]:
        findings: list[Finding] = []
        self._validate(instance, self.schema, (), findings, None)
        return findings

    def _pattern_message(self, value: str, pattern: str, def_name: str | None) -> str:
        if def_name in PATTERN_HINTS:
            return f"{value!r} - {PATTERN_HINTS[def_name]}"
        prefix = re.match(r"^\^([A-Za-z]+)\\\.", pattern)
        if prefix:
            return f"{value!r} - ожидается FQN вида {prefix.group(1)}.<Имя>"
        return f"{value!r} не соответствует формату {pattern}"

    def _validate(self, value, node: dict, path: tuple, findings: list[Finding], kind: str | None) -> None:
        def_name = None
        if "$ref" in node:
            target = self.resolve(node)
            def_name = self.def_names.get(id(target))
            if def_name and def_name[0].isupper():
                kind = def_name
            node = target

        if "type" in node:
            expected = node["type"] if isinstance(node["type"], list) else [node["type"]]
            if not any(type_matches(value, item) for item in expected):
                wanted = " или ".join(TYPE_NAMES[item] for item in expected)
                got = TYPE_NAMES[json_type(value)]
                findings.append(Finding("error", "schema", path, f"ожидается {wanted}, получено: {got}"))
                return

        if "const" in node and (
            isinstance(value, bool) != isinstance(node["const"], bool) or value != node["const"]
        ):
            findings.append(
                Finding("error", "schema", path, f"ожидается {json.dumps(node['const'], ensure_ascii=False)}")
            )
        if "enum" in node and not any(
            isinstance(value, bool) == isinstance(item, bool) and value == item
            for item in node["enum"]
        ):
            allowed = ", ".join(str(item) for item in node["enum"])
            findings.append(Finding("error", "schema", path, f"значение {value!r} не из списка: {allowed}"))
        if "pattern" in node and isinstance(value, str) and not re.search(node["pattern"], value):
            findings.append(Finding("error", "schema", path, self._pattern_message(value, node["pattern"], def_name)))
        if "minLength" in node and isinstance(value, str) and len(value) < node["minLength"]:
            findings.append(Finding("error", "schema", path, f"строка короче {node['minLength']} симв."))
        if "minimum" in node and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < node["minimum"]:
                findings.append(Finding("error", "schema", path, f"значение меньше {node['minimum']}"))
        if "maximum" in node and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value > node["maximum"]:
                findings.append(Finding("error", "schema", path, f"значение больше {node['maximum']}"))

        for sub in node.get("allOf", []):
            self._validate(value, sub, path, findings, kind)
        if "oneOf" in node:
            self._validate_one_of(value, node["oneOf"], path, findings, kind)

        if isinstance(value, dict):
            self._validate_object(value, node, path, findings, kind)
        if isinstance(value, list):
            if "minItems" in node and len(value) < node["minItems"]:
                findings.append(Finding("error", "schema", path, f"элементов меньше {node['minItems']}"))
            if "items" in node:
                for index, item in enumerate(value):
                    self._validate(item, node["items"], path + (index,), findings, kind)

    def _validate_object(self, value: dict, node: dict, path: tuple, findings: list[Finding], kind: str | None) -> None:
        if "minProperties" in node and len(value) < node["minProperties"]:
            findings.append(Finding("error", "schema", path, f"должно быть не меньше {node['minProperties']} свойств"))

        properties = node.get("properties", {})
        pattern_props = node.get("patternProperties", {})

        for prop, sub in properties.items():
            if prop in value:
                self._validate(value[prop], sub, path + (prop,), findings, kind)
        for prop in node.get("required", []):
            if prop not in value:
                findings.append(Finding("error", "schema", path, f"нет обязательного свойства {prop}"))

        matched_by_pattern = set()
        if pattern_props:
            compiled = [(re.compile(pat), sub) for pat, sub in pattern_props.items()]
            for prop, item in value.items():
                for regex, sub in compiled:
                    if regex.search(prop):
                        matched_by_pattern.add(prop)
                        self._validate(item, sub, path + (prop,), findings, kind)

        if isinstance(node.get("additionalProperties"), dict):
            for prop, item in value.items():
                self._validate(item, node["additionalProperties"], path + (prop,), findings, kind)
            return

        if node.get("additionalProperties") is False:
            allowed = set(properties) | matched_by_pattern
        elif node.get("unevaluatedProperties") is False:
            allowed = self.evaluated_properties(node) | matched_by_pattern
        else:
            return

        for prop in value:
            if prop not in allowed:
                if pattern_props and path == ("objects",):
                    findings.append(Finding(
                        "error",
                        "schema",
                        path + (prop,),
                        f"ключ {prop!r} не соответствует поддерживаемому FQN объекта метаданных (<Вид>.<Имя>)",
                    ))
                else:
                    findings.append(self._extra_property(prop, path, kind))

    def _extra_property(self, prop: str, path: tuple, kind: str | None) -> Finding:
        owners = self.owners.get(prop)
        if owners and kind:
            listed = ", ".join(sorted(owners))
            return Finding(
                "error",
                "foreign-property",
                path + (prop,),
                f"свойство {prop} не относится к виду {kind}; оно есть у: {listed}",
            )
        return Finding("error", "schema", path + (prop,), f"неизвестное свойство {prop}")

    def _validate_one_of(self, value, branches: list, path: tuple, findings: list[Finding], kind: str | None) -> None:
        matched = 0
        branch_probes = []
        for branch in branches:
            probe: list[Finding] = []
            self._validate(value, branch, path, probe, kind)
            if not probe:
                matched += 1
            else:
                branch_probes.append((branch, probe))
        if matched == 1:
            return
        if matched > 1:
            findings.append(Finding("error", "schema", path, f"подходит вариантов oneOf: {matched}, нужен ровно один"))
            return
        # Если одна из ветвей совпала по типу JSON (например, объект или массив), показываем её детальные замечания
        val_type = json_type(value)
        type_matched = []
        for branch, probe in branch_probes:
            resolved = self.resolve(branch)
            expected = resolved.get("type")
            if expected == val_type or (isinstance(expected, list) and val_type in expected):
                type_matched.append(probe)
        if len(type_matched) == 1:
            findings.extend(type_matched[0])
        else:
            findings.append(Finding("error", "schema", path, "значение не соответствует ни одному допустимому варианту"))
