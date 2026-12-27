# Описание блока метаданных: формат `метаданные.json`

Файл `specs/<prefix>-<N>/метаданные.json` описывает учётный блок задачи целиком: справочники,
перечисления, определяемые типы, документы с движениями по регистрам, регистры накопления и
сведений, отчёты с их источниками. Один файл служит единым источником для:

- проектировщика и ревьюера (сверка решений с требованиями по видам объектов);
- скрипта проверки графа и минимума решений;
- генерации таблиц новых и изменённых объектов для ТЗ;
- конструктора макетов форм (`tools/form-mockup`, типы, перечисления, предопределённые);
- создания объектов в EDT инструментами MCP и последующей сверки с исходниками.

Схема JSON - [`tools/metadata-block/schema/metadata-block.schema.json`](../tools/metadata-block/schema/metadata-block.schema.json),
словарь русских названий - [`tools/metadata-block/schema/dictionary-ru.json`](../tools/metadata-block/schema/dictionary-ru.json),
пример сквозной цепочки - [`tools/metadata-block/examples/sklad.json`](../tools/metadata-block/examples/sklad.json).

## Принципы

1. **Имена - как в EDT.** Виды объектов, свойства и значения перечислений берутся из `.mdo` EDT
   и `edtmcp` (camelCase для свойств, PascalCase для видов и значений: `Catalog.Склады`,
   `ShowError`, `IndexWithAdditionalOrder`, `RecorderSubordinate`). Свойства, у которых нет
   прямой пары в платформе, перечислены в реестре `x-platform` схемы и в разделе «Свойства вне
   платформы» ниже.
2. **Явные решения вместо умолчаний.** В отличие от `.mdo` и модели макета формы, для нового
   объекта (`status: "new"`) ключевые проектные решения пишутся явно, даже когда совпадают с
   умолчанием платформы: вид регистра (`registerType`), использование измерения в итогах
   (`useInTotals`), разделение итогов (`enableTotalsSplitting`), периодичность и режим записи
   регистра сведений, проведение и нумерация документа, иерархия и код справочника. Отсутствие
   свойства означает «не решено» и ловится проверкой минимума.
3. **Разделение схемы и правил.** Схема JSON проверяет структуру, допустимые имена свойств по
   видам объектов и форматы значений. Полноту решений по виду объекта (минимум) и целостность
   графа («остаточный регистр без расхода», «регистр без читателей», «незаполненное измерение»)
   проверяет отдельный инструмент и ревьюер.
4. **Назначение рядом с объектом.** Поле `purpose` объясняет одной строкой, зачем объект,
   реквизит, измерение или ресурс нужен в блоке; `note` фиксирует обоснование решения, ссылку на
   правило (`std 603`, `m 2726`) или условную логику (например, проверку заполнения в коде).

## Корень файла

```json
{
  "$schema": "../../tools/metadata-block/schema/metadata-block.schema.json",
  "version": 1,
  "block": "Учёт товаров на складах",
  "task": "prj-101",
  "purpose": "Оперативный количественный учёт поступлений, списаний и остатков по складам",
  "subsystems": ["Subsystem.Склад"],
  "objects": {
    "Catalog.Номенклатура": { "status": "existing" }
  }
}
```

| Свойство | Русское | Обяз. | Смысл |
| --- | --- | --- | --- |
| `$schema` | - | нет | Относительный путь к схеме JSON для проверки в редакторе |
| `version` | Версия формата | да | Всегда `1`; *нет в 1С* |
| `block` | Учётный блок | да | Короткое название описываемого блока; *нет в 1С* |
| `task` | Задача | нет | Идентификатор задачи трекера (`prj-101`); *нет в 1С* |
| `purpose` | Назначение | нет | Назначение блока целиком; *нет в 1С* |
| `subsystems` | Подсистемы | нет | Подсистемы блока по умолчанию (`Subsystem.<Имя>` или `Subsystem.<Имя>.Subsystem.<ПодИмя>`); *в 1С не напрямую* |
| `note` | Примечание | нет | Общее примечание для ТЗ и ревьюера; *нет в 1С* |
| `objects` | Объекты блока | да | Словарь `FQN -> описание объекта`; *в 1С не напрямую* |

Ключ в `objects` - английский FQN EDT вида `<Вид>.<Имя>` (например, `Catalog.Склады`,
`AccumulationRegister.ТоварыНаСкладах`). Префикс ключа задаёт вид объекта; схема проверяет
набор свойств именно этого вида и запрещает чужие свойства.

Поддерживаемые виды в версии 1:

- **Ядро:** `Catalog`, `Enum`, `ChartOfCharacteristicTypes`, `DefinedType`, `Constant`,
  `Document`, `DocumentJournal`, `AccumulationRegister`, `InformationRegister`, `Report`,
  `DataProcessor`.
- **Каркас для следующих семейств** (свойства уточняются в задачах по бухгалтерии, расчёту и
  бизнес-процессам): `ChartOfAccounts`, `AccountingRegister`, `ChartOfCalculationTypes`,
  `CalculationRegister`, `BusinessProcess`, `Task`.

## Статусы объектов и членов

### Статус объекта (`status`)

| Значение | Русское | Когда ставится |
| --- | --- | --- |
| `existing` | Существующий | Объект уже есть в конфигурации и не меняется. Указывается для полноты графа (ссылки, движения, источники отчёта). Достаточно `{ "status": "existing" }` или с `purpose` |
| `new` | Новый | Новый объект задачи. Записываются все ключевые проектные решения и состав |
| `changed` | Изменённый | Доработка существующего объекта. Записываются только изменённые свойства и затронутые члены |
| `deprecated` | Устаревший | Вывод объекта из эксплуатации (`std 534`: префикс `Удалить`, синоним `(не используется)`) |

### Статус члена (`status` у реквизита, колонки, измерения, ресурса, движения, значения)

| Значение | Русское | Когда ставится |
| --- | --- | --- |
| `existing` | Существующий | Член не меняется; показан в `changed`-объекте для контекста |
| `new` | Новый | Член нового объекта (внутри объекта с `status: "new"` допускается опускать) |
| `added` | Добавлен | Новый член в существующем (`changed`) объекте |
| `changed` | Изменён | У существующего члена меняются свойства (тип, длина, индекс, проверка заполнения) |
| `removed` | Удалён | Член удаляется или переименовывается в `Удалить*` (уточняется в `note`) |

Для переименования объекта или члена указывается `renamedFrom` с прежним именем 1С.

Пример изменения существующего справочника:

```json
"Catalog.Номенклатура": {
  "status": "changed",
  "purpose": "Добавляем признак контроля остатков по товару",
  "attributes": [
    {
      "name": "КонтролироватьОстатки",
      "synonym": "Контролировать остатки",
      "status": "added",
      "type": "Boolean",
      "fillChecking": "DontCheck",
      "purpose": "Исключить услуги и расходники из контроля остатков"
    }
  ]
}
```

## Общие свойства объектов и членов

### Общие свойства любого объекта

| Свойство | Русское | Тип / значения | Смысл |
| --- | --- | --- | --- |
| `status` | Статус | `existing`, `new`, `changed`, `deprecated` | Обязательно; *нет в 1С* |
| `synonym` | Синоним | строка | Русское представление (`std 474`) |
| `comment` | Комментарий | строка | Свойство `Комментарий` в метаданных EDT |
| `purpose` | Назначение | строка | Зачем объект в блоке; *нет в 1С* |
| `note` | Примечание | строка | Обоснование решения, ссылка на правило; *нет в 1С* |
| `renamedFrom` | Прежнее имя | имя 1С | Прежнее имя при переименовании; *нет в 1С* |
| `subsystems` | Подсистемы | массив `Subsystem.*` | В какие подсистемы включается объект; *в 1С не напрямую* |
| `roles` | Права | массив `{ role, rights, rls?, note? }` | Краткое описание прав ролей для ТЗ; *в 1С не напрямую* |
| `forms` | Формы | массив `{ name, formKind?, default?, mockup?, status?, note? }` | Формы объекта и ссылки на макеты (`формы/<имя>.json`); *в 1С не напрямую* |
| `useStandardCommands` | Использовать стандартные команды | булево | Важно явно выключать у служебных справочников-ключей |
| `fullTextSearch` | Полнотекстовый поиск | `Use`, `DontUse` | |
| `dataLockControlMode` | Режим управления блокировкой данных | `Automatic`, `Managed` | |

### Типы и квалификаторы

Одинаковы у реквизитов, колонок табличных частей, измерений, ресурсов, констант, определяемых
типов, ПВХ и параметров отчётов.

| Свойство | Русское | Значения | Смысл |
| --- | --- | --- | --- |
| `type` | Тип | строка или массив строк | Примитив (`String`, `Number`, `Date`, `Boolean`, `ValueStorage`, `UUID`), ссылка (`CatalogRef.<Имя>`, `DocumentRef.<Имя>`, `EnumRef.<Имя>`, `ChartOfCharacteristicTypesRef.<Имя>`, `ChartOfAccountsRef.<Имя>`, `ChartOfCalculationTypesRef.<Имя>`, `ExchangePlanRef.<Имя>`, `BusinessProcessRef.<Имя>`, `TaskRef.<Имя>`, `BusinessProcessRoutePointRef.<Имя>`), обобщённая ссылка (`AnyRef`, `CatalogRef`, `DocumentRef`, `EnumRef`), определяемый тип (`DefinedType.<Имя>`), характеристика (`Characteristic.<Имя>`). Составной тип - массивом, например `["CatalogRef.Контрагенты", "CatalogRef.Производители"]`; *в 1С не напрямую* |
| `length` | Длина строки | целое >= 0 | Для `String`; `0` - неограниченная длина; *в 1С не напрямую* |
| `allowedLength` | Допустимая длина | `Variable`, `Fixed` | Для `String`; *в 1С не напрямую* |
| `digits` | Разрядность числа | целое 1..38 | Для `Number` (`precision` в `.mdo`); *в 1С не напрямую* |
| `fractionDigits` | Дробная часть | целое 0..38 | Для `Number` (`scale` в `.mdo`); *в 1С не напрямую* |
| `nonNegative` | Неотрицательное | булево | Для `Number`; *в 1С не напрямую* |
| `dateFractions` | Состав даты | `Date`, `Time`, `DateTime` | Для `Date`; *в 1С не напрямую* |

Формат имён типов и квалификаторов совпадает с `tools/form-mockup` (`valueType`, `length`,
`digits`, `fractionDigits`, `dateFractions`), чтобы конструктор макетов читал `метаданные.json`
напрямую.

### Реквизиты и табличные части

У члена (`memberBase`) всегда есть `name` (обязательно) и опционально `synonym`, `status`,
`renamedFrom`, `purpose`, `note`.

- **Реквизит (`attributes[]`, `columns[]`):** база + тип и квалификаторы + `fillChecking`
  (`DontCheck`, `ShowError`), `indexing` (`DontIndex`, `Index`, `IndexWithAdditionalOrder`),
  `fillValue`, `fullTextSearch` (`Use`, `DontUse`), `use` (`ForItem`, `ForFolder`,
  `ForFolderAndItem` - для иерархических справочников и ПВХ). Условная проверка заполнения в
  `ОбработкаПроверкиЗаполнения` фиксируется в `note`.
- **Табличная часть (`tabularSections[]`):** база + `fillChecking` + `columns` (массив
  реквизитов).

## Виды объектов: ядро

### `DefinedType` - Определяемый тип

Задаёт простой тип с прикладным смыслом (например, `КоличествоТовара` = `Number(15, 3)`) или
массовый составной ссылочный тип (`std 704`).

Свойства: общие + `type` и квалификаторы.

### `Constant` - Константа

Свойства: общие + `type` и квалификаторы + `fillChecking`.

### `Enum` - Перечисление

| Свойство | Русское | Значения |
| --- | --- | --- |
| `quickChoice` | Быстрый выбор | булево |
| `choiceMode` | Способ выбора | `FromForm`, `QuickChoice`, `BothWays` |
| `enumValues` | Значения перечисления | массив `{ name, synonym?, status?, renamedFrom?, purpose?, note? }` |

### `Catalog` - Справочник

| Свойство | Русское | Значения |
| --- | --- | --- |
| `hierarchical` | Иерархический | булево |
| `hierarchyType` | Вид иерархии | `HierarchyFoldersAndItems`, `HierarchyOfItems` |
| `limitLevelCount`, `levelCount`, `foldersOnTop` | Ограничение уровней, Количество уровней, Группы сверху | булево, целое >= 1, булево |
| `owners` | Владельцы | массив FQN владельцев (`Catalog.*`, `Document.*`, ...) |
| `subordinationUse` | Использование подчинённости | `ToItems`, `ToFolders`, `ToFoldersAndItems` |
| `codeLength`, `codeType`, `codeAllowedLength`, `codeSeries` | Код (длина, тип, допустимая длина, серии) | целое >= 0 (`0` - без кода), `String` / `Number`, `Variable` / `Fixed`, `WholeCatalog` / `WithinSubordination` / `WithinOwnerSubordination` |
| `checkUnique`, `autonumbering` | Контроль уникальности, Автонумерация | булево |
| `descriptionLength` | Длина наименования | целое >= 0 (`0` - без наименования) |
| `defaultPresentation` | Основное представление | `AsDescription`, `AsCode` |
| `quickChoice`, `createOnInput`, `choiceMode`, `editType` | Выбор и ввод | булево, `Auto`/`Use`/`DontUse`, `FromForm`/`QuickChoice`/`BothWays`, `InDialog`/`InList`/`BothWays` |
| `predefinedDataUpdate` | Обновление предопределённых | `Auto`, `AutoUpdate`, `DontAutoUpdate` (`std 697`) |
| `analyticsKey`, `keyFields`, `keyIndexRegister` | Ключ аналитики, Поля ключа, Регистр-индекс | булево, массив имён полей, `InformationRegister.<Имя>`; *нет в 1С* |
| `attributes`, `tabularSections`, `predefined` | Реквизиты, Табличные части, Предопределённые | массивы членов; у предопределённого: `name`, `description`, `code?`, `isFolder?`, `parent?` |

Отметка `analyticsKey: true` с `keyFields` выделяет служебный справочник-ключ аналитики, чтобы
проверка графа могла отловить дублирование: когда ключ и заменяемые им поля одновременно
вынесены в измерения одного регистра.

### `ChartOfCharacteristicTypes` - План видов характеристик

Общие свойства + `type` и квалификаторы (составной тип значений характеристик) + свойства
иерархии, кода, наименования и выбора (как у `Catalog`) + `characteristicExtValues`
(`Catalog.<Имя>`) + `attributes`, `tabularSections`, `predefined` (у каждого предопределённого
вида характеристики может быть суженный `type` с квалификаторами).

### `Document` - Документ

| Свойство | Русское | Значения |
| --- | --- | --- |
| `numberType`, `numberLength`, `numberAllowedLength`, `numberPeriodicity` | Нумерация | `String` / `Number`, целое >= 0, `Variable` / `Fixed`, `Nonperiodical` / `Year` / `Quarter` / `Month` / `Day` |
| `checkUnique`, `autonumbering` | Контроль уникальности, Автонумерация | булево |
| `posting`, `realTimePosting` | Проведение, Оперативное проведение | `Allow`, `Deny` |
| `registerRecordsDeletion` | Удаление движений | `AutoDelete`, `AutoDeleteOnUnpost`, `AutoDeleteOff` |
| `registerRecordsWritingOnPost` | Запись движений при проведении | `WriteModified`, `WriteSelected` |
| `postInPrivilegedMode`, `unpostInPrivilegedMode` | Привилегированный режим проведения/отмены | булево (`std 689`) |
| `basedOn` | Вводится на основании | массив FQN объектов-оснований |
| `inputByString` | Ввод по строке | массив путей полей ввода по строке |
| `attributes`, `tabularSections` | Реквизиты шапки, Табличные части | массивы членов |
| `registerRecords` | Движения по регистрам | массив записей `registerRecord` (ниже); *в 1С не напрямую* |

#### Движение документа (`registerRecords[]`)

| Свойство | Русское | Обяз. | Смысл |
| --- | --- | --- | --- |
| `register` | Регистр | да | FQN регистра (`AccumulationRegister.*`, `InformationRegister.*`, `AccountingRegister.*`, `CalculationRegister.*`) |
| `status` | Статус | нет | Статус связи движения в задаче (`added`, `changed`, `removed`...) |
| `recordType` | Вид движения | для остаточного РН | `Receipt` (Приход) или `Expense` (Расход). Для оборотного РН и РС не указывается. Если один документ делает и приход, и расход по одному регистру - оформляются две записи в `registerRecords` |
| `rows` | Источник строк | нет | `"header"` (одна запись из шапки), имя табличной части (`"Товары"`) или массив имён ТЧ (`["Материалы", "МатериалыВходнойКонтроль"]`) при объединении нескольких табличных частей; *нет в 1С* |
| `condition` | Условие | нет | При каком условии формируются записи (`"Товары.Отклонение > 0"`, `"Подписан = Истина"`); *нет в 1С* |
| `control` | Контроль остатков | нет | `none` (без контроля), `balance` (контроль отрицательных остатков), `custom` (особый контроль, описанный в `note`); *нет в 1С* |
| `fields` | Поля движения | нет | Словарь `ИмяПоляРегистра -> Источник`. Прямой путь (`"Склад"`, `"Товары.Номенклатура"`, `"Дата"`, `"Ссылка"`) или формула/расчёт с префиксом `= ` (`"= -Товары.Отклонение"`, `"= Материалы.Количество - Контроль.КоличествоПлан"`); *нет в 1С* |
| `note` | Примечание | нет | Пояснение алгоритма, контроля или частичного заполнения ресурсов-стадий |

Если регистр содержит несколько ресурсов-стадий (которые заполняют разные документы), в `fields`
указываются только ресурсы, заполняемые данным документом; все измерения регистра должны быть
указаны явно (иначе проверка отметит незаполненное измерение).

### `DocumentJournal` - Журнал документов

- `registeredDocuments`: массив FQN `Document.*`.
- `columns`: массив граф (`name`, `synonym?`, `indexing?`, `references`: массив строк вида
  `Document.<Имя>.Attribute.<Реквизит>`).

### `AccumulationRegister` - Регистр накопления

| Свойство | Русское | Значения |
| --- | --- | --- |
| `registerType` | Вид регистра | `Balance` (Остатки), `Turnovers` (Обороты) |
| `enableTotalsSplitting` | Разрешить разделение итогов | булево (`std 664`) |
| `dimensions` | Измерения | массив: база + тип + `useInTotals` (булево), `denyIncompleteValues` (булево), `indexing` (`DontIndex` / `Index`), `fillChecking` |
| `resources` | Ресурсы | массив: база + тип (только числа или числовой `DefinedType`) + `fillChecking` + `unit` (единица измерения и знак, *нет в 1С*) |
| `attributes` | Реквизиты | массив: база + тип + `fillChecking`, `indexing` |

### `InformationRegister` - Регистр сведений

| Свойство | Русское | Значения |
| --- | --- | --- |
| `informationRegisterPeriodicity` | Периодичность | `Nonperiodical`, `Second`, `Day`, `Month`, `Quarter`, `Year`, `RecorderPosition` |
| `writeMode` | Режим записи | `Independent` (Независимый), `RecorderSubordinate` (Подчинение регистратору) |
| `mainFilterOnPeriod` | Основной отбор по периоду | булево |
| `enableTotalsSliceFirst`, `enableTotalsSliceLast` | Итоги среза первых / последних | булево (`std 708`) |
| `dimensions` | Измерения | массив: база + тип + `master` (ведущее), `mainFilter` (основной отбор), `denyIncompleteValues`, `indexing`, `fillChecking` |
| `resources` | Ресурсы | массив: база + тип + `fillChecking`, `indexing` |
| `attributes` | Реквизиты | массив: база + тип + `fillChecking`, `indexing` |

### `Report` - Отчёт

| Свойство | Русское | Смысл |
| --- | --- | --- |
| `mainDataCompositionSchema` | Основная СКД | Имя макета схемы компоновки данных |
| `variantsStorage` | Хранилище вариантов | `SettingsStorage.<Имя>` |
| `audience` | Пользователи отчёта | Кто смотрит отчёт; *нет в 1С* |
| `sources` | Источники данных | Массив `{ object, table?, note? }`: `object` - FQN регистра, документа, справочника или ТЧ (`Document.<Имя>.<ТЧ>`), `table` - виртуальная таблица (`Balance`, `Turnovers`, `BalanceAndTurnovers`, `SliceLast`, `SliceFirst`, `Records`, `RecordsWithExtDimensions`, `ExtDimensions`, `DrCrTurnovers`, `ActualActionPeriod`, `BaseData`, `ScheduleData`); *нет в 1С* |
| `variants` | Варианты отчёта | Массив строк или объектов `{ name, presentation?, purpose?, status?, note? }`; *нет в 1С* |
| `parameters` | Параметры | Массив строк или объектов (база + тип + `required`); *нет в 1С* |
| `filters` | Отборы | Массив имён/путей основных отборов; *нет в 1С* |
| `attributes`, `tabularSections` | Реквизиты и ТЧ | Если у отчёта есть реквизиты объекта |

### `DataProcessor` - Обработка

Общие свойства + `attributes` и `tabularSections`.

## Каркас семейств следующих задач

Свойства для бухгалтерии, расчёта и бизнес-процессов заложены в схеме по именам `.mdo` EDT и
уточняются в задачах по соответствующим семействам:

- **`ChartOfAccounts`:** `extDimensionTypes`, `maxExtDimensionCount`, `codeMask`, `codeLength`,
  `descriptionLength`, `autoOrderByCode`, `orderLength`, `checkUnique`, `accountingFlags`,
  `extDimensionAccountingFlags`, `attributes`, `tabularSections`, `predefined` (с `accountType`,
  `offBalance`, `order`, `accountingFlags`, `extDimensionTypes`).
- **`AccountingRegister`:** `chartOfAccounts`, `correspondence`, `periodAdjustmentLength`,
  `enableTotalsSplitting`, `dimensions` (`balance`, `accountingFlag`), `resources` (`balance`,
  `accountingFlag`, `extDimensionAccountingFlag`, `unit`), `attributes`.
- **`ChartOfCalculationTypes`:** `dependenceOnCalculationTypes`, `actionPeriodUse`,
  `baseCalculationTypes`, `codeLength`, `descriptionLength`, `attributes`, `tabularSections`,
  `predefined` (с `actionPeriodIsBase`, `base`, `displaced`, `leading`).
- **`CalculationRegister`:** `chartOfCalculationTypes`, `periodicity`, `actionPeriod`,
  `basePeriod`, `schedule`, `scheduleValue`, `scheduleDate`, `dimensions`, `resources`,
  `attributes`, `recalculations`.
- **`BusinessProcess`:** `task`, `createTaskInPrivilegedMode`, `numberType`, `numberLength`,
  `numberPeriodicity`, `checkUnique`, `autonumbering`, `attributes`, `tabularSections`,
  `routePoints`.
- **`Task`:** `addressing`, `mainAddressingAttribute`, `currentPerformer`, `numberType`,
  `numberLength`, `descriptionLength`, `checkUnique`, `autonumbering`, `addressingAttributes`,
  `attributes`, `tabularSections`.

## Связь с формами, подсистемами и правами

- **Формы (`forms`):** указываются массивом на объекте (`{ "name": "ФормаДокумента", "formKind":
  "DocumentForm", "default": true, "mockup": "формы/поступление-товаров.json" }`). Поле `mockup`
  связывает описание блока с макетом формы `tools/form-mockup` в той же папке спеки; состав
  реквизитов и перечислений объекта конструктор макетов берёт из `метаданные.json`.
- **Подсистемы (`subsystems`):** задаются в корне (для всего блока) и при необходимости
  переопределяются на конкретном объекте.
- **Права (`roles`):** опциональный список ролей и прав доступа на объекте (имена прав - как в
  `edtmcp` / `Rights.xml`: `Read`, `Insert`, `Update`, `Posting`, `View`, `Edit` и др., плюс
  опционально `rls`).

## Свойства вне платформы (`x-platform`)

Все свойства, у которых нет прямой пары с тем же именем в `.mdo` EDT, занесены в реестр
`x-platform` в корне [`metadata-block.schema.json`](../tools/metadata-block/schema/metadata-block.schema.json):

- **Нет в 1С (`model`):** `version`, `block`, `task`, `status`, `purpose`, `note`, `renamedFrom`,
  `analyticsKey`, `keyFields`, `keyIndexRegister`, `unit`, `rows`, `condition`, `control`,
  `fields`, `sources`, `variants`, `parameters`, `filters`, `audience`, `mockup`.
- **В 1С не напрямую (`indirect`):** `objects`, `type`, `length`, `allowedLength`, `digits`,
  `fractionDigits`, `nonNegative`, `dateFractions`, `columns`, `registerRecords`, `forms`,
  `subsystems`, `roles`, `routePoints`.

Новое свойство без пары в `.mdo` добавляется в `x-platform` и в `dictionary-ru.json` тем же
коммитом, что и в схему.

## Пример сквозной цепочки

Полный валидный пример лежит в [`tools/metadata-block/examples/sklad.json`](../tools/metadata-block/examples/sklad.json).
Он покрывает цепочку:

```text
DefinedType.КоличествоТовара + Enum.ВидыСкладов
  -> Catalog.Номенклатура (changed) + Catalog.Склады (new, предопределённый)
    -> Document.ПоступлениеТоваров (Receipt + РС)
    -> Document.СписаниеТоваров (Expense + control: balance)
    -> Document.КорректировкаОстатковТоваров (Receipt + Expense с condition и формулой)
      -> AccumulationRegister.ТоварыНаСкладах (Balance)
      -> InformationRegister.ДатыПоследнихПоступлений (RecorderSubordinate, SliceLast)
        -> Report.ОстаткиТоваров (BalanceAndTurnovers + SliceLast)
```

Что видно по этому файлу ещё до создания объектов в EDT и до кода:

- остаточный регистр `ТоварыНаСкладах` закрывается: есть приход (`ПоступлениеТоваров`), расход с
  контролем остатков (`СписаниеТоваров`) и корректирующий регистратор (`КорректировкаОстатковТоваров`);
- оба измерения (`Склад`, `Номенклатура`) заполняются во всех движениях каждого регистратора;
- у обоих регистров есть читатель (`Report.ОстаткиТоваров`) с указанными виртуальными таблицами;
- `Комментарий` у всех документов - строка неограниченной длины (`length: 0`, `std 531`);
- числовой тип количества вынесен в `DefinedType.КоличествоТовара`, а у `Catalog.Номенклатура`
  видна точечная доработка существующего объекта (`status: "changed"`, реквизит `status: "added"`).
