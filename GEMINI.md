# Antigravity в проекте 1С

Дополнительные правила среды Antigravity для проекта. Общий регламент проекта - в
[PROJECT.md](PROJECT.md), правила независимого ревью - в [AGENTS.md](AGENTS.md). Этот файл читает
только Antigravity, поэтому он не влияет на работу Codex и Claude Code.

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

## Название чата

В начале новой беседы задайте чату осмысленный русский заголовок: `<prefix>-<N>. Краткое описание`
(для чата по задаче) или короткое название по теме (для общего обсуждения без привязки к задаче).
Правило действует только для основной беседы пользователя - субагентам вызывать переименование не
нужно.

- Если на машине установлен глобальный плагин `chat-titles`, используйте его команду `ag-title`
  (отдельным вызовом с `BypassSandbox: true`, без `$VAR` и `&&` для автоодобрения по префиксу;
  работает одинаково на macOS и Windows).
- Если `chat-titles` не установлен, а `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN` и
  `ANTIGRAVITY_CONVERSATION_ID` заданы, переименуйте чат один раз через встроенный скилл
  `conversations` (`product.v1.ConversationService/UpdateConversation` с телом
  `{"conversationId": "<ANTIGRAVITY_CONVERSATION_ID>", "annotations": {"title": "<заголовок>"}}`,
  заголовки `Content-Type: application/json; charset=utf-8`, `Connect-Protocol-Version: 1`,
  `x-antigravity-csrf-token: <ANTIGRAVITY_CSRF_TOKEN>`; на Windows в PowerShell 5.1 передавайте
  тело байтами UTF-8 через `[System.Text.Encoding]::UTF8.GetBytes(...)` и указывайте `-TimeoutSec 3`
  в `Invoke-RestMethod`, чтобы не ждать 25 с до отказа песочницы; при блокировке локального порта
  песочницей используйте `BypassSandbox: true`).

## Архивация чатов при закрытии задачи (`close-task`)

После завершения процедуры `close-task` (мерж в ветку разработки и комментарий в трекер
выполнены), если сессия идёт в Antigravity (заданы `ANTIGRAVITY_LS_ADDRESS` и
`ANTIGRAVITY_CSRF_TOKEN`), предложите архивацию локальных чатов закрытой задачи:

1. Прочитать встроенный скилл `conversations` и вызвать
   `product.v1.ConversationService/ListConversations` с
   `{"pageSize": 100, "includeArchived": false}`.
2. Отобрать чаты, относящиеся к закрытой задаче `<prefix>-<N>` (по префиксу `<prefix>-<N>` в
   `annotations.title` или `state.summary`). Отметить текущий чат (`ANTIGRAVITY_CONVERSATION_ID`).
3. Показать список владельцу и дождаться подтверждения (какие архивировать и включать ли текущий).
   Без подтверждения чаты не архивировать; `DeleteConversation` не использовать.
4. После подтверждения для каждого выбранного чата вызвать
   `product.v1.ConversationService/UpdateConversation` с
   `{"conversationId": "<id>", "annotations": {"archived": true}}`. Текущий чат архивировать
   последним (после всех остальных шагов закрытия).

Архивация локальна для текущей машины; если работа по задаче шла на второй машине, там чаты
архивируются отдельно при следующем запуске Antigravity.
