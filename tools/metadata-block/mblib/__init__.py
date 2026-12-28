"""Библиотека проверки и генерации ТЗ по описанию учётного блока (`метаданные.json`)."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema" / "metadata-block.schema.json"
DICTIONARY_PATH = ROOT / "schema" / "dictionary-ru.json"


class BlockLoadError(Exception):
    """Файл описания блока не прочитан или не JSON - код возврата 2."""


def load_block(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as file:
            data = json.load(file)
    except FileNotFoundError:
        raise BlockLoadError(f"файл не найден: {path}")
    except OSError as error:
        raise BlockLoadError(f"{path}: ошибка чтения - {error}")
    except json.JSONDecodeError as error:
        raise BlockLoadError(f"{path}: не JSON - {error.msg}, строка {error.lineno}, позиция {error.colno}")
    except UnicodeDecodeError:
        raise BlockLoadError(f"{path}: не текст в UTF-8")
    if not isinstance(data, dict):
        raise BlockLoadError(f"{path}: корень описания блока должен быть JSON-объектом")
    return data


def write_text_lf(path: Path, text: str) -> None:
    """Запись текста в UTF-8 с переносами LF на любой ОС."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(text.replace("\r\n", "\n"))
