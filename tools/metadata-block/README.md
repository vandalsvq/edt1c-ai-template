# Описание блока метаданных (`metadata-block`)

Схема, словарь, проверка и генератор раздела ТЗ по файлу `specs/<prefix>-<N>/метаданные.json` -
единому описанию объектов метаданных учётного блока задачи. Без внешних зависимостей (Python 3.9+).

## Состав

- [`metadatablock.py`](metadatablock.py) - CLI-инструмент (`check`, `tz`, `ru`, `inspect`).
- [`mblib/`](mblib/) - валидатор JSON Schema (`schema.py`), правила и граф (`rules.py`), генератор
  Markdown + Mermaid для ТЗ (`tz.py`), словарь (`dictionary.py`), извлечение из `.mdo` (`extract.py`).
- [`schema/metadata-block.schema.json`](schema/metadata-block.schema.json) - JSON Schema
  (Draft 2020-12) структуры описания блока, видов объектов и свойств в терминах EDT.
- [`schema/dictionary-ru.json`](schema/dictionary-ru.json) - словарь русских названий видов
  объектов, типов, свойств и значений перечислений.
- [`examples/sklad.json`](examples/sklad.json) - эталонный пример сквозной цепочки:
  определяемый тип и перечисление -> справочники -> документы с движениями -> регистры накопления
  и сведений -> отчёт на СКД.
- [`tests/`](tests/) - регрессионные тесты схемы, правил, генератора ТЗ и общей читалки `.mdo`.

Чтение исходников конфигурации (`.mdo` EDT и выгрузка конфигуратора `.xml`) вынесено в общую
библиотеку [`tools/mdolib/`](../mdolib/), которую используют одновременно `tools/metadata-block`
и `tools/form-mockup`.

Справочник формата - [`docs/metadata-block-format.md`](../../docs/metadata-block-format.md).
Требования к проектированию - [`docs/metadata-design-common.md`](../../docs/metadata-design-common.md),
[`docs/metadata-design-documents.md`](../../docs/metadata-design-documents.md),
[`docs/metadata-design-accumulation-registers.md`](../../docs/metadata-design-accumulation-registers.md).

## Команды

### Проверка описания блока (`check`)

```bash
python3 tools/metadata-block/metadatablock.py check tools/metadata-block/examples/sklad.json
python3 tools/metadata-block/metadatablock.py check specs/prj-101/метаданные.json --strict --json
python3 tools/metadata-block/metadatablock.py check specs/prj-101/метаданные.json --src <каталог-src>
```

Проверяет в одном проходе:

- структуру по `metadata-block.schema.json` (включая `patternProperties` и `foreign-property`);
- минимум явных решений для новых объектов (`status: "new"`): `МИН-ДОК`, `МИН-РН`, `МИН`
  (для `changed` и `existing` учитывается неполнота графа);
- механические правила из `ОБЩ-*` (`ОБЩ-05`, `ОБЩ-06`, `ОБЩ-07`, `ОБЩ-10`, `ОБЩ-11`),
  `ДОК-*` (`ДОК-01`, `ДОК-02`, `ДОК-04`, `ДОК-05`, `ДОК-06`, `ДОК-10`, `ДОК-12`, `ДОК-13`, `ДОК-14`),
  `РН-*` (`РН-02`, `РН-03`, `РН-04`, `РН-05`, `РН-06`, `РН-09`, `РН-11`, `РН-12`, `РН-13`)
  с разделением на `error` / `warning` и учётом допустимых исключений в `note`;
- целостность графа движений, отчётов и ограничений платформы (`ГРАФ`); с `--src` дополнительно
  подтягивает свойства существующих объектов из исходников конфигурации и проверяет конфликты имён.

Коды возврата: `0` - ошибок нет (`warning` допустимы без `--strict`), `1` - есть ошибки
(или предупреждения при `--strict`), `2` - файл не найден, не JSON или ошибка схемы.

### Раздел ТЗ в Markdown и Mermaid (`tz`)

```bash
python3 tools/metadata-block/metadatablock.py tz tools/metadata-block/examples/sklad.json
python3 tools/metadata-block/metadatablock.py tz specs/prj-101/метаданные.json -o specs/prj-101/объекты.md
```

Генерирует сводную таблицу объектов блока, Mermaid-схему (`flowchart LR`) движений документов и
источников отчётов, матрицу движений и подробные карточки новых и изменённых объектов с русскими
терминами из `dictionary-ru.json`. Флаг `--no-mermaid` отключает диаграмму, `--heading-level`
задаёт базовый уровень заголовков (`1`, `2` или `3`).

### Перевод терминов (`ru`)

```bash
python3 tools/metadata-block/metadatablock.py ru registerType control=balance ОстаткиИОбороты
```

Ищет термины в обе стороны по `dictionary-ru.json` и выводит пометки `x-platform` (`нет в 1С` /
`в 1С не напрямую`).

### Извлечение черновика из исходников (`inspect`)

```bash
python3 tools/metadata-block/metadatablock.py inspect <каталог-src> --subsystem Склад -o draft.json
python3 tools/metadata-block/metadatablock.py inspect <каталог-src> --objects Document.ПоступлениеТоваров AccumulationRegister.ТоварыНаСкладах
```

Читает `.mdo` через `tools/mdolib/` и формирует черновик `метаданные.json` по подсистеме EDT или
списку FQN (удобно для обкатки правил на существующей конфигурации и подготовки описаний доработок).

## Тесты

```bash
python3 -m unittest discover -s tools/metadata-block/tests
```

На Windows при необходимости вывода UTF-8 из раннера: `python -X utf8 -m unittest discover -s tools/metadata-block/tests`.
