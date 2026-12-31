# Antigravity в проекте 1С

Дополнительные правила среды Antigravity для проекта. Общий регламент проекта - в
[PROJECT.md](PROJECT.md), правила независимого ревью - в [AGENTS.md](AGENTS.md). Этот файл читает
только Antigravity, поэтому он не влияет на работу Codex и Claude Code.

## Чтение регламента

Перед работой в основной сессии из корня проекта выполните
`python3 -B tools/read-sections/read-sections.py --profile ТИП`. Выберите профиль по действию:
`base` для консультации, `docs` для документации, `analysis` для разбора поведения,
`bsl` для разработки и ревью BSL, `tests` для тестовых сценариев, `spec` для спеки и плана,
`stage` для координации этапа, `board` для доски. Для изменения файлов добавьте `edit`,
для работы с EDT, базой или подбора методов добавьте `edt`. На Windows можно использовать `py -3`.
Роли используют собственные профили. При ошибке или неясной задаче прочитайте
[регламент](PROJECT.md) целиком в пределах разрешённых материалов. При смене действий
дочитайте разницу через `--loaded`, усечённый вывод через `--lines ОТ ДО`
([примеры](tools/read-sections/README.md)). Стандарты, обязательные для вида правки,
читайте полностью. Журналы расхода читайте и замеры выполняйте только по запросу владельца.

## Язык рассуждений и ответов

Ведите внутренние рассуждения (thoughts) и ответы пользователю на русском языке. Технические
термины, имена инструментов, пути файлов и идентификаторы оставляйте в оригинальном виде.

## Инструменты и среда

Общие процедуры скиллов и ролей в `.claude/skills/` и `.claude/agents/` написаны в терминах
Claude Code. В Antigravity применяются их нативные эквиваленты:

- Чтение, правка, создание файлов: `read_file`, `edit_file`, `write_file` (вместо `Read`, `Edit`,
  `Write`).
- Команды и поиск: `run_command` (вместо `Bash`, `Grep`, `Glob`). Если `rg` нет в `PATH`, на
  macOS/Linux используйте `git grep` / `grep`, на Windows в PowerShell 5.1 - `Select-String` и
  `Get-ChildItem`, без bash-цепочек `&&` и `$(...)`.
- MCP-сервер EDT: `call_mcp_tool` с `ServerName="edtmcp"` (или `codepilot1c` по параметру
  «MCP-сервер» в `PROJECT.md`) и именем инструмента `ToolName` (вместо `mcp__edtmcp__*` /
  `mcp__codepilot1c__*`). Перед первым вызовом ленивого инструмента читайте его схему в
  `<appDataDir>/mcp/<serverName>/<toolName>.json`.
- Субагенты: `invoke_subagent` и `send_message` (вместо `Agent` и `SendMessage`).
- Вопросы пользователю с выбором вариантов: `ask_question` (вместо `AskUserQuestion`).
- Песочница Antigravity: каждую команду сначала пробуйте в стандартной песочнице; пишущие
  операции `git` (`.git/*.lock`, `fetch`), сетевые команды (`gh`, локальный API Antigravity
  `conversations`), headless Chrome (`tools/form-mockup/`, PDF в `analyst-doc`) и скрипты,
  читающие файлы вне репозитория (`bsl-check` с `hbk_md`, `tools/yaxunit/yaxunit.py`,
  `tools/build-diff/build-diff.py`), при отказе прав или сети перезапускайте с
  `BypassSandbox: true`.

## Плагин, роли и цикл этапа (`stage`)

Проектный плагин [`.agents/plugins/edt1c-stage/`](.agents/plugins/edt1c-stage/) регистрирует:

- Четыре роли цикла этапа (`stage-form-designer`, `stage-executor`, `stage-tester`,
  `stage-reviewer`) с обязанностями из `.claude/agents/<роль>.md` и маппингом инструментов
  Antigravity.
- `PostToolUse`-хук `diff-check`, который проверяет правленые `.bsl` через
  `tools/diff-check/diff-check.py --хук` после `edit_file` / `write_file`.

Правила запуска ролей в Antigravity:

- Каждую новую роль этапа запускайте через `invoke_subagent(TypeName="<роль>", Role="<роль этапа>",
  Prompt=<бриф>)` - субагент стартует в свежем контексте без истории куратора.
- Вопросы, дополнения и круг правок адресуйте тому же субагенту через `send_message` по его
  `conversationId`.
- Модель для субагентов цикла этапа - `Model="inherit"` (по умолчанию, совпадает с моделью
  куратора); переключение на `pro` / `flash` / `flash_lite` - только по явному решению владельца.
- У `stage-reviewer` на уровне инструментов отключены `edit_file` и `write_file`, но `run_command`
  и `call_mcp_tool` открыты для диагностики EDT и прогона тестов; запрет записи в git и
  записывающих вызовов MCP держится на инструкции роли (отмечать это при аудите границ).
- После завершённого этапа вместо `/clear` из инструкций Claude Code предлагайте владельцу начать
  новый чат (или выполнить `/compact`). Замеры по журналам Claude (`tools/usage/usage.py`) в
  Antigravity не выполняются.

## Управление чатами (`chat-manager` / `ag-chat`)

Проектный плагин [`.agents/plugins/chat-manager/`](.agents/plugins/chat-manager/) даёт единую
кроссплатформенную команду `ag-chat` (создание, переименование, список и обратимая архивация
локальных чатов через `ConversationService`) и правило `rules/AGENTS.md`. Чтобы `ag-chat`
автоматически попадал в `PATH`, плагин нужно один раз подключить в `~/.gemini/config/plugins/chat-manager`
(симлинком на macOS/Linux или `mklink /J` на Windows - см.
[`.agents/plugins/chat-manager/README.md`](.agents/plugins/chat-manager/README.md)): для проектных
`.agents/plugins/` и `plugins.json` Antigravity загружает правила, но не добавляет `bin/` в `PATH`.
Все вызовы `ag-chat` делаются отдельной однострочной командой с `BypassSandbox: true`, без `$VAR`,
`&&`, `;` и перенаправлений, чтобы работало одно разрешение (`command(ag-chat)` на macOS/Linux,
`command(regex:ag-chat( .*)?)` на Windows). Для создания нового чата используется `ag-chat new`
(для делегирования подзадач внутри хода по-прежнему применяется `invoke_subagent`).

### Название чата

В начале новой беседы задайте чату осмысленный русский заголовок: `<prefix>-<N>. Краткое описание`
(для чата по задаче) или короткое название по теме (для общего обсуждения без привязки к задаче).
Правило действует только для основной беседы пользователя - субагентам вызывать переименование не
нужно.

- Основной способ: `ag-chat title "<заголовок>"` из плагина `chat-manager` (подробные правила
  формата и Plan Mode - в `.agents/plugins/chat-manager/rules/AGENTS.md`).
- Если плагин `chat-manager` отключён, а `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN` и
  `ANTIGRAVITY_CONVERSATION_ID` заданы, используйте встроенный скилл `conversations`
  (`product.v1.ConversationService/UpdateConversation` с телом
  `{"conversationId": "<ANTIGRAVITY_CONVERSATION_ID>", "annotations": {"title": "<заголовок>"}}`,
  заголовки `Content-Type: application/json; charset=utf-8`, `Connect-Protocol-Version: 1`,
  `x-antigravity-csrf-token: <ANTIGRAVITY_CSRF_TOKEN>`; на Windows в PowerShell 5.1 передавайте
  тело байтами UTF-8 через `[System.Text.Encoding]::UTF8.GetBytes(...)` и указывайте `-TimeoutSec 3`
  в `Invoke-RestMethod`; при блокировке локального порта песочницей используйте
  `BypassSandbox: true`).

### Архивация чатов при закрытии задачи (`close-task`)

После завершения процедуры `close-task` (мерж в ветку разработки и комментарий в трекер
выполнены), если сессия идёт в Antigravity (заданы `ANTIGRAVITY_LS_ADDRESS` и
`ANTIGRAVITY_CSRF_TOKEN`), предложите архивацию локальных чатов закрытой задачи:

1. Получите список чатов через `ag-chat list --prefix "<prefix>-<N>" --limit 100` (при отключённом
   плагине - через встроенный скилл `conversations`, `ListConversations` с
   `{"pageSize": 100, "includeArchived": false}` и отбором по `<prefix>-<N>` в `annotations.title`
   или `state.summary`).
2. Покажите список владельцу с отметкой текущего чата (`[current]`) и дождитесь подтверждения
   (какие архивировать и включать ли текущий). Без подтверждения чаты не архивировать;
   `DeleteConversation` не использовать.
3. После подтверждения выполните `ag-chat archive --conversation-id <id1> --conversation-id <id2> ...`
   (текущий чат переносится в конец автоматически; при отключённом плагине -
   `UpdateConversation` с `{"conversationId": "<id>", "annotations": {"archived": true}}`,
   текущий чат последним).

Архивация локальна для текущей машины; если работа по задаче шла на второй машине, там чаты
архивируются отдельно при следующем запуске Antigravity.
