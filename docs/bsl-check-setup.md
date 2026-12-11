# Установка skill `bsl-check`

Чеклист первичной настройки skill для проверки синтаксиса 1С по локальному справочнику.

Skill - это обёртка над Python-скриптом `1c-syntax-check.py`, который ищет методы и свойства в индексе `shcntx_ru_v*/search-index-ru.json`. Скрипт и справочники живут в отдельном публичном репозитории - этот шаблон регистрирует skill в Codex, Claude Code и Antigravity и подставляет путь к ним.

## Зависимости

| Что | Где взять | Зачем |
| --- | --- | --- |
| Python 3.8+ | `python3 --version` | Запуск `1c-syntax-check.py` |
| git | `git --version` | Клонирование справочника |
| Репозиторий `vandalsvq/hbk_md` | <https://github.com/vandalsvq/hbk_md> | Содержит скрипт `1c-syntax-check.py` (`.claude/`) + справочники `shcntx_ru_v*` (~40 MB на версию) |

В этой инструкции в качестве примера используется путь `~/Repository/hbk_md` - подставьте свой, если клонируете в другое место.

## Шаг 1. Склонировать `hbk_md`

```bash
git clone https://github.com/vandalsvq/hbk_md.git ~/Repository/hbk_md
```

Если репозиторий уже склонирован - обновите его:

```bash
git -C ~/Repository/hbk_md pull
```

После клонирования в каталоге будут только инструменты - `.claude/1c-syntax-check.py` (skill-runner) и `process_hbk_complete.py` (разборщик). **Сам справочник** (`*.hbk` и распакованные `shcntx_ru_v*/` ~80 MB) **в репозиторий не коммитится** - его готовит каждый разработчик у себя.

## Шаг 2. Подготовить справочник (распаковать `.hbk`)

Сначала проверьте, не подготовлен ли он уже:

```bash
ls ~/Repository/hbk_md/shcntx_ru_v*/search-index-ru.json 2>/dev/null
```

Если файл нашёлся - справочник готов, переходите к Шагу 3.

Если нет - нужно один раз его подготовить:

1. Получите файл справочника платформы `*.hbk`. Обычно он находится в дистрибутиве платформы 1С (`shcntx_ru.hbk` рядом с `1cv8.exe` / в каталоге шаблонов конфигурации) или на диске ИТС.
2. Скопируйте `.hbk` в корень `~/Repository/hbk_md/`, переименовав в формат версии `X.X.X.X.hbk`:

   ```bash
   cp /path/to/shcntx_ru.hbk ~/Repository/hbk_md/8.5.1.1302.hbk
   ```

3. Запустите утилиту разбора:

   ```bash
   cd ~/Repository/hbk_md
   python3 process_hbk_complete.py
   ```

4. По завершении в `~/Repository/hbk_md/` появится `shcntx_ru_v8.5.1.1302/` с индексом `search-index-ru.json`. Это и есть готовый справочник.

Разбор нужен один раз на каждую новую версию платформы. Скрипт `1c-syntax-check.py` автоматически выбирает самую свежую папку `shcntx_ru_v*` рядом с собой - отдельно версию указывать не нужно.

## Шаг 3. Задать путь для выбранного клиента

**Codex.** При запуске скрипта передайте абсолютный путь к клону через `HBK_MD_HOME` в окружении команды. На Windows добавьте `PYTHONIOENCODING=utf-8`. В новом чате проекта вызовите `$bsl-check Структура.Вставить`.

**Antigravity.** Навык подхватывается автоматически из `.agents/skills/bsl-check/`. Передайте путь к клону через `HBK_MD_HOME` в окружении команды (или глобально в системе). Если клон `hbk_md` лежит вне каталога проекта и песочница терминала блокирует чтение, перезапустите команду проверки с `BypassSandbox: true` (или разрешите доступ к каталогу в настройках проекта Antigravity). На Windows добавьте `PYTHONIOENCODING=utf-8`.

**Claude Code.** Настройте `.claude/settings.local.json`.

`SKILL.md` в репозитории не содержит абсолютных путей - он берёт каталог `hbk_md` из переменной окружения `HBK_MD_HOME`. Эту переменную (вместе с permission на запуск skill) задаёт каждый разработчик у себя в `.claude/settings.local.json` - этот файл в `.gitignore` и в репозиторий не попадает.

```bash
# если файла ещё нет - скопируйте пример
cp .claude/settings.local.json.example .claude/settings.local.json
```

Откройте `.claude/settings.local.json` и:

1. В секции `env` подставьте абсолютный путь к каталогу `hbk_md`:

   ```json
   "env": {
     "HBK_MD_HOME": "/Users/<имя-пользователя>/Repository/hbk_md",
     "PYTHONIOENCODING": "utf-8"
   }
   ```

   `PYTHONIOENCODING` держит кириллицу в выводе скрипта целой в консоли Windows (без неё вывод
   приходит кракозябрами); на macOS и Linux не мешает. Задаётся здесь, а не в команде скилла:
   правило в `permissions.allow` сравнивает команду дословно, и префикс перед `python3` его
   сломал бы.

2. Убедитесь, что в `permissions.allow` есть две строки для skill:

   ```json
   "Bash(: \"${HBK_MD_HOME:?*)",
   "Bash(python3 \"$HBK_MD_HOME/.claude/1c-syntax-check.py\":*)"
   ```

   Первая разрешает bash-проверку наличия переменной (`${HBK_MD_HOME:?…}`), вторая - собственно вызов Python-скрипта. Без первой Claude Code будет запрашивать подтверждение на каждый вызов.

> Используйте именно абсолютный путь - Claude Code запускает skill из произвольного рабочего каталога, и `~` в shell-команде раскроется не всегда.
>
> Если переменная `HBK_MD_HOME` не задана, skill упадёт с понятным сообщением (`HBK_MD_HOME не задана…`) до запуска Python - благодаря конструкции `${VAR:?msg}` в `SKILL.md`.

## Шаг 4. Проверка

Из корня шаблона:

```bash
python3 "$HBK_MD_HOME/.claude/1c-syntax-check.py" Структура.Вставить
# Ожидаемый вывод:
# ✓ Структура.Вставить (Structure.Insert)
```

В Claude Code:

```text
/bsl-check Структура.Вставить
/bsl-check -m Массив
/bsl-check -p Строка
```

Если первая команда вернула результат, а вторая - нет, перезапустите Claude Code (skill и `env` из `settings.local.json` подхватываются при старте сессии).

## Обновление

**Обновить скрипты `hbk_md`:**

```bash
git -C ~/Repository/hbk_md pull
```

**Добавить новую версию платформы:** скопируйте новый `.hbk` в `~/Repository/hbk_md/`, переименуйте в формат `X.X.X.X.hbk` и запустите `python3 process_hbk_complete.py` (Шаг 2). Старые версии можно удалить - скрипт автоматически выбирает самую свежую папку `shcntx_ru_v*` по имени, менять `SKILL.md` или `HBK_MD_HOME` повторно не нужно.

## Если skill не нужен

Удалите вход Codex `.agents/skills/bsl-check/` и каталог [`.claude/skills/bsl-check/`](../.claude/skills/bsl-check/) - Claude Code перестанет регистрировать команду `/bsl-check`. Также можно убрать упоминания skill из `PROJECT.md` и `README.md`, если они мешают.

## Troubleshooting

**`/bsl-check` не появляется в списке skill.**
Проверьте, что путь к каталогу проекта корректный, файл `.claude/skills/bsl-check/SKILL.md` существует, и перезапустите Claude Code.

**`❌ Справочник не найден: .../shcntx_ru_md`.**
Скрипт не нашёл `shcntx_ru_v*` рядом с собой. Это значит, что разбор `.hbk` ещё не выполнен - публичный репо не содержит готовых справочников. Вернитесь к Шагу 2 и подготовьте справочник из `.hbk` файла платформы.

**`HBK_MD_HOME не задана…`** при запуске `/bsl-check`.
Переменная окружения `HBK_MD_HOME` не пробросилась в shell skill'а. Проверьте, что в `.claude/settings.local.json` есть секция `env` с `HBK_MD_HOME`, и перезапустите Claude Code (env подхватывается при старте сессии).

**`Bash(python3 ...) - permission denied` или промт согласия каждый раз.**
В `permissions.allow` правило должно совпадать с тем, что фактически вызывается. Шаблон `Bash(python3 "$HBK_MD_HOME/.claude/1c-syntax-check.py":*)` соответствует команде из `SKILL.md` дословно (с переменной, без раскрытия). Также должно быть правило для проверки переменной - `Bash(: "${HBK_MD_HOME:?*)`, иначе bash-проверка `${HBK_MD_HOME:?…}` отдельно потребует подтверждения.

**Skill вызывается, но возвращает ошибку Python.**
Проверьте версию: `python3 --version` (нужно 3.8+). Если используете `pyenv`/`aspenv`, убедитесь, что `python3` из `PATH` - тот, что нужен.
