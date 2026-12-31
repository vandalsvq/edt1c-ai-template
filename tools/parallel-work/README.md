# `tools/parallel-work` - координация параллельной работы с EDT и worktree

Скрипт `parallel-work.py` автоматизирует механику параллельной работы, описанную в
[`docs/parallel-work.md`](../../docs/parallel-work.md) и скилле
[`parallel-work`](../../.claude/skills/parallel-work/SKILL.md):

- создаёт `worktree` задачи рядом с репозиторием (`../wt-<prefix>-<N>`);
- ведёт манифесты активных задач в `<git-common-dir>/parallel-work/<task>.json` под
  межпроцессной блокировкой реестра (внутри `.git/`, виден из основного каталога и всех
  `worktree`, не попадает в `git status`);
- проверяет пересечения по четырём источникам с учётом регистра ФС, скрытых каталогов и
  переименований (`--no-renames`): незакоммиченные правки основного каталога, коммиты основной
  ветки относительно ветки разработки, чужие активные манифесты и общие файлы метаданных 1С
  (`Configuration.mdo`, `Subsystems/*.mdo`, `Roles/*.mdo`);
- переносит файлы манифеста из основного каталога в `worktree` двухфазно (сначала проверяет все
  файлы, затем пишет) с защитой от затирания независимых правок в `worktree` и отставшей базы;
- перед откатом в основном каталоге проверяет, что ветка (или `--commit <SHA>`) уже влита в
  целевую ветку, индекс основного каталога не содержит файлов манифеста, а содержимое на диске
  совпадает с целевой веткой по Git blob SHA (корректно работает при `core.autocrlf=true`),
  после чего восстанавливает только рабочую копию (`git restore --source=HEAD --worktree`) и
  отмечает откат для безопасного повторного вызова;
- предоставляет атомарную блокировку общей рабочей ИБ (`ib.lock`) с уникальным токеном захвата
  (снятие без токена запрещено, кроме явного `--force` для осиротевшей блокировки).

Требования: Python 3.9+, Git, только стандартная библиотека. Работает на macOS, Linux и Windows.

## Основные команды

```bash
# Общая картина: активные параллельные задачи, блокировка ИБ, чьи файлы в git status
python3 tools/parallel-work/parallel-work.py status

# Список путей, занятых параллельными задачами (для основной сессии)
python3 tools/parallel-work/parallel-work.py foreign-files

# Старт параллельной задачи (режим edt - правки в основном каталоге под EDT, коммит в ../wt-prj-42)
python3 tools/parallel-work/parallel-work.py init prj-42 --base develop --mode edt

# Старт задачи без EDT (доки, спеки, tools - вся работа целиком в ../wt-prj-43)
python3 tools/parallel-work/parallel-work.py init prj-43 --base develop --mode isolated

# Проверка пересечений до правки
python3 tools/parallel-work/parallel-work.py check prj-42 Project/src/CommonModules/prj_Модуль/Module.bsl

# Регистрация файлов в манифесте задачи (с автоматической проверкой пересечений)
python3 tools/parallel-work/parallel-work.py track prj-42 Project/src/CommonModules/prj_Модуль/Module.bsl

# Перенос файлов из основного каталога в worktree перед коммитом (основной каталог не откатывается)
python3 tools/parallel-work/parallel-work.py sync prj-42

# Атомарная блокировка рабочей ИБ на время update_database / прогона YAxUnit (возвращает токен)
python3 tools/parallel-work/parallel-work.py lock acquire --task prj-42 --operation "update_database + yaxunit"
python3 tools/parallel-work/parallel-work.py lock release --task prj-42 --token <токен>

# Зафиксировать текущий SHA ветки задачи в манифесте (при необходимости удалить ветку до отката)
python3 tools/parallel-work/parallel-work.py record-commit prj-42

# После мержа feature/prj-42 в develop (до удаления worktree и ветки): сверка и откат
python3 tools/parallel-work/parallel-work.py rollback prj-42 --target develop

# После git merge develop в основном каталоге и revalidate_objects: удаление worktree и манифеста
python3 tools/parallel-work/parallel-work.py cleanup prj-42 --remove-worktree
```

Если скрипт аварийно прервался во время операции с реестром и остался каталог
`<git-common-dir>/parallel-work/.registry.lock`, проверьте в его файле `owner.json` (`pid`,
`operation`, `started_at`), что процесс уже завершён, и удалите каталог `.registry.lock` вручную.

## Коды возврата

- `0` - операция выполнена, пересечений нет (для `lock status` - блокировка свободна);
- `1` - найдено пересечение, расхождение баз/содержимого, изменён индекс или блокировка занята
  (нужно действие или согласование с разработчиком);
- `2` - ошибка аргументов, Git, файловой системы или структуры манифеста.

## Тесты

```bash
python3 -m unittest discover -s tools/parallel-work/tests -v
```
