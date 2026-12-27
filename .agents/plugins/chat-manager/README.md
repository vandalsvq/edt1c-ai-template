# Chat Manager (`chat-manager`)

Кроссплатформенный плагин Antigravity с единой CLI-командой `ag-chat` для управления локальными чатами через `ConversationService`: создание, переименование, просмотр и обратимая архивация.

Плагин не содержит проектной специфики и хранится в репозитории шаблона `.agents/plugins/chat-manager/`:

- в 1С-проектах на базе `edt1c-ai-template` переносится целиком через `/sync-template`;
- чтобы команда `ag-chat` появилась в `PATH` во всех чатах (включая 1С-проекты и не-1С чаты), плагин подключается один раз в глобальный каталог `~/.gemini/config/plugins/chat-manager` (симлинком на macOS/Linux или directory junction `mklink /J` на Windows).

Antigravity добавляет каталог `bin/` в `PATH` только для плагинов из `~/.gemini/config/plugins/<name>/` (проектные `.agents/plugins/` и записи в `plugins.json` загружают `rules/AGENTS.md`, но не добавляют `bin/` в `PATH`). Внешние симлинки в `/opt/homebrew/bin` и копирование `.cmd` в системные папки не требуются. Нужен только Python 3 (стандартная библиотека, без внешних пакетов).

## Команды `ag-chat`

Все команды сами читают `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_CONVERSATION_ID` и `ANTIGRAVITY_PROJECT_ID` из окружения.

### `ag-chat new`

Создаёт новый чат (`CreateConversation`). По умолчанию наследует `ANTIGRAVITY_PROJECT_ID`.

```sh
ag-chat new --title "prj-123. Разбор импорта" --prompt "Проверь входной формат"
ag-chat new --title "prj-123. Длинное задание" --prompt-file "/abs/path/to/prompt.md"
ag-chat new --title "Личная заметка" --no-project --model flash --tag notes
```

Основные флаги:

- `--title` - заголовок нового чата (нормализуется);
- `--prompt` / `--prompt-file` - стартовый текст (повторяемые, сохраняют порядок; файл читается как `utf-8-sig`);
- `--model` - `flash_lite`, `flash`, `pro` или ID модели;
- `--tag` - тег `metadata.tags` (повторяемый, дедупликация с сохранением порядка);
- `--project` / `--no-project` - явный `projectId` или создание вне проекта (взаимоисключающие);
- `--environment` - `environmentId` внутри проекта (требует эффективного `projectId`);
- `--json` - сырой JSON-ответ сервера;
- `--dry-run` - выводит `{"url": ..., "payload": ...}` без обращения к серверу и без переменных окружения.

### `ag-chat title <заголовок...>`

Переименовывает чат (`GetConversation` + `UpdateConversation`).

```sh
ag-chat title "prj-123. Конвертер json -> xml"
ag-chat title --force "prj-123. Новое описание"
```

Поведение:

- нормализует тире (`U+2014`, `U+2013`, `U+2212` -> `-`), схлопывает лишние пробелы и убирает одиночную точку в конце (многоточие `...` не трогает);
- если чат дочерний (`metadata.parentConversationId`) и `--conversation-id` не указан явно - пропускает с кодом 0;
- если текущий `annotations.title` пуст - ждёт до ~2.4 с (`6 * 0.4s`), чтобы обогнать стартовый авто-тайтлер платформы;
- если текущий заголовок уже совпадает с целевым - возвращает 0 (`unchanged`);
- если текущий заголовок уже задачного формата (`^[a-z]{2,10}-\d+\.\s+\S`) и `--force` не передан - сохраняет его с кодом 0.

Флаги: `--force`, `--conversation-id`, `--json`, `--dry-run`.

### `ag-chat archive` и `ag-chat unarchive`

Обратимо архивирует или разархивирует чат(ы) через `UpdateConversation` (`annotations.archived`). `DeleteConversation` не используется.

```sh
ag-chat archive
ag-chat archive --conversation-id id-1 --conversation-id id-2
ag-chat unarchive --conversation-id id-1
```

Если передано несколько `--conversation-id` и среди них есть текущий `ANTIGRAVITY_CONVERSATION_ID`, при архивации текущий чат обрабатывается последним. Флаги: `--conversation-id` (повторяемый), `--json`, `--dry-run`.

### `ag-chat list`

Выводит список локальных чатов (`ListConversations`).

```sh
ag-chat list
ag-chat list --prefix "prj-123" --limit 100
ag-chat list --current-project --include-archived --tag automation
```

Флаги: `--limit` (по умолчанию 20, макс 100), `--project`, `--current-project`, `--tag` (повторяемый), `--prefix` (локальный регистронезависимый фильтр по `annotations.title` и `state.summary`), `--include-archived`, `--json`.

В текстовом режиме выводит `id`, пометки `[current]` / `[archived]`, `title` (или fallback `state.summary`) и `runState`.

## Подключение на машине (macOS / Linux / Windows)

Чтобы `ag-chat` автоматически попадал в `PATH` и правило работало во всех чатах (как в 1С-проектах, так и вне проектов), подключите только каталог `chat-manager` из локального клона `edt1c-ai-template` (или своего проекта) в глобальный каталог плагинов Antigravity. Проектный `edt1c-stage` при этом глобально не подтянется.

> Почему не `plugins.json`: Antigravity загружает `rules/AGENTS.md` из `.agents/plugins/` и `plugins.json`, но добавляет каталог `bin/` в `PATH` только для плагинов, расположенных в `~/.gemini/config/plugins/<name>/`. При подключении симлинком или junction правила дедуплицируются по реальному пути файла, поэтому конфликта с проектным `.agents/plugins/chat-manager/` нет.

**macOS / Linux** (симлинк):

```sh
mkdir -p ~/.gemini/config/plugins
ln -s /path/to/edt1c_ai_template/.agents/plugins/chat-manager ~/.gemini/config/plugins/chat-manager
```

**Windows** (directory junction, права администратора не требуются):

```cmd
if not exist "%USERPROFILE%\.gemini\config\plugins" mkdir "%USERPROFILE%\.gemini\config\plugins"
mklink /J "%USERPROFILE%\.gemini\config\plugins\chat-manager" "C:\path\to\edt1c_ai_template\.agents\plugins\chat-manager"
```

Обновление плагина на машине - обычный `git pull` в клоне `edt1c-ai-template` (или `/sync-template` в проекте). Если локального клона нет, каталог `chat-manager` можно просто скопировать в `~/.gemini/config/plugins/chat-manager` (`%USERPROFILE%\.gemini\config\plugins\chat-manager`).

## Одно разрешение вместо запросов на каждый `curl`

После подключения плагина достаточно один раз разрешить запуск `ag-chat`:

- **macOS / Linux**: `command(ag-chat)`
- **Windows**: `command(regex:ag-chat( .*)?)`

Так как команда сама читает переменные `ANTIGRAVITY_*` и правило запрещает `$VAR`, `&&`, `;` и перенаправления, вызовы `ag-chat` стабильно попадают под это разрешение.

## Миграция с `chat-titles` и `chat-creator`

Если ранее использовались отдельные плагины `chat-titles` и `chat-creator`:

1. Подключите `chat-manager` в `~/.gemini/config/plugins/chat-manager` (симлинком на macOS/Linux или `mklink /J` на Windows) и проверьте `ag-chat list --limit 5`.
2. Отключите или удалите `chat-titles` и `chat-creator` на их страницах в Antigravity, чтобы их правила в `AGENTS.md` не дублировались с правилами `chat-manager`.
3. При необходимости удалите старые внешние симлинки/обёртки (`ag-title`, `ag-new-chat`) из системных папок `PATH` и замените старые разрешения на `command(ag-chat)` / `command(regex:ag-chat( .*)?)`.
