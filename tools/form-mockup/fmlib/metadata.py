"""Метаданные конфигурации для импорта формы.

Реэкспорт общей читалки `.mdo` / выгрузки конфигуратора из `tools/mdolib/metadata.py`,
чтобы `tools/form-mockup` и `tools/metadata-block` использовали единую реализацию.
"""

from __future__ import annotations

import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parents[2])
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from mdolib.metadata import (  # noqa: E402, F401
    BASED_ON_CACHE,
    BASED_ON_DESIGNER,
    BASED_ON_EDT,
    BASED_ON_KINDS,
    COMMAND_OWNERS,
    COMMANDS_CACHE,
    COMMON_CACHE,
    EDT_COMMAND_REPRESENTATION,
    FOLDERS,
    KINDS,
    LONG_PATH,
    MD,
    MD_REF,
    NAME,
    PRIMITIVES,
    REF_KINDS,
    STANDARD,
    STANDARD_RU,
    TYPE_PATTERN,
    V8,
    XR,
    XSI_TYPE,
    Attribute,
    LayeredMetadata,
    MetaObject,
    Metadata,
    clean_path,
    command_representation,
    designer_attribute,
    designer_picture,
    designer_qualifiers,
    designer_text,
    designer_types,
    edt_numeric,
    edt_picture,
    edt_qualifiers,
    edt_text,
    edt_types,
    kind_type,
    local_text,
    locate,
    long_path,
    merged,
    parse_type,
    qualifiers_of,
    read_designer,
    read_mdo,
    read_subsystem,
    simple_type,
    split_name,
    standard_qualifiers,
    subsystem_objects,
)
