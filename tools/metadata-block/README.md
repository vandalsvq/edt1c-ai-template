# Описание блока метаданных (`metadata-block`)

Схема, словарь и примеры формата `specs/<prefix>-<N>/метаданные.json` - единого описания
объектов метаданных учётного блока задачи.

## Состав

- [`schema/metadata-block.schema.json`](schema/metadata-block.schema.json) - JSON Schema
  (Draft 2020-12) структуры описания блока, видов объектов и свойств в терминах EDT.
- [`schema/dictionary-ru.json`](schema/dictionary-ru.json) - словарь русских названий видов
  объектов, типов, свойств и значений перечислений.
- [`examples/sklad.json`](examples/sklad.json) - эталонный пример сквозной цепочки:
  определяемый тип и перечисление -> справочники -> документы с движениями -> регистры накопления
  и сведений -> отчёт на СКД.

Справочник формата - [`docs/metadata-block-format.md`](../../docs/metadata-block-format.md).

Инструмент проверки минимума решений, целостности графа и генерации таблиц ТЗ добавляется в этот
каталог отдельной задачей ([#11](https://github.com/vandalsvq/edt1c-ai-template/issues/11)).
