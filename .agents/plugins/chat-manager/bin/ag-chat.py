#!/usr/bin/env python3
"""CLI для управления локальными чатами Antigravity через ConversationService."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any, Callable, Mapping, Sequence
from urllib import error as urllib_error
from urllib import request as urllib_request

SERVICE_PREFIX = "product.v1.ConversationService"
TASK_TITLE_RE = re.compile(r"^[a-z]{2,10}-\d+\.\s+\S")
DASH_TRANSLATION = str.maketrans({
    "\u2014": "-",
    "\u2013": "-",
    "\u2212": "-",
})
AUTO_TITLE_WAIT_ATTEMPTS = 6
AUTO_TITLE_WAIT_INTERVAL = 0.4
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100
DEFAULT_HTTP_TIMEOUT = 15

RpcCaller = Callable[[str, dict[str, Any]], dict[str, Any]]
SleepFn = Callable[[float], None]


class ChatCliError(Exception):
    """Ожидаемая ошибка аргументов, окружения или RPC-вызова."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class _OrderedPromptAction(argparse.Action):
    """Сохраняет исходный порядок аргументов --prompt и --prompt-file."""

    def __init__(self, option_strings: Sequence[str], dest: str, kind: str, **kwargs: Any) -> None:
        self._kind = kind
        super().__init__(option_strings, dest, **kwargs)

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        items = list(getattr(namespace, self.dest, None) or [])
        items.append((self._kind, values))
        setattr(namespace, self.dest, items)


def configure_utf8_streams() -> None:
    """Переключает стандартные потоки в UTF-8 с заменой битых символов."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def normalize_title(raw: str) -> str:
    """Нормализует тире, пробелы и одиночную завершающую точку в заголовке."""
    text = raw.translate(DASH_TRANSLATION)
    text = re.sub(r"\s+", " ", text).strip()
    if text.endswith(".") and not text.endswith(".."):
        text = text[:-1].rstrip()
    return text


def deduplicate(values: Sequence[str] | None) -> list[str]:
    """Удаляет повторы и пустые строки, сохраняя порядок."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or ():
        item = raw.strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def build_url(method: str, env: Mapping[str, str], *, allow_placeholder: bool = False) -> str:
    """Собирает URL вызова метода ConversationService."""
    address = env.get("ANTIGRAVITY_LS_ADDRESS", "").strip().rstrip("/")
    if not address:
        if allow_placeholder:
            address = "<ANTIGRAVITY_LS_ADDRESS>"
        else:
            raise ChatCliError("Не задана переменная окружения ANTIGRAVITY_LS_ADDRESS.", exit_code=2)
    if "://" not in address:
        address = f"http://{address}"
    return f"{address}/{SERVICE_PREFIX}/{method}"


def call_rpc(
    method: str,
    payload: dict[str, Any],
    env: Mapping[str, str],
    *,
    timeout: int = DEFAULT_HTTP_TIMEOUT,
) -> dict[str, Any]:
    """Отправляет JSON POST-запрос в ConversationService."""
    url = build_url(method, env)
    token = env.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not token:
        raise ChatCliError("Не задана переменная окружения ANTIGRAVITY_CSRF_TOKEN.", exit_code=2)

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib_request.Request(
        url=url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return {}
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
    except urllib_error.HTTPError as exc:
        error_body = ""
        try:
            error_body = exc.read().decode("utf-8", errors="replace").strip()
        except OSError:
            pass
        details = f": {error_body}" if error_body else ""
        raise ChatCliError(f"Ошибка HTTP {exc.code} при вызове {method}{details}", exit_code=1) from exc
    except urllib_error.URLError as exc:
        raise ChatCliError(f"Ошибка соединения при вызове {method}: {exc.reason}", exit_code=1) from exc
    except TimeoutError as exc:
        raise ChatCliError(f"Превышено время ожидания при вызове {method}: {exc}", exit_code=1) from exc
    except json.JSONDecodeError as exc:
        raise ChatCliError(f"Некорректный JSON в ответе {method}: {exc}", exit_code=1) from exc


def _unwrap_conversation(response: dict[str, Any]) -> dict[str, Any]:
    """Извлекает объект беседы из ответа Get/Create/UpdateConversation."""
    nested = response.get("conversation")
    if isinstance(nested, dict):
        return nested
    return response


def _get_title(conversation: Mapping[str, Any]) -> str:
    annotations = conversation.get("annotations")
    if not isinstance(annotations, Mapping):
        return ""
    value = annotations.get("title")
    return value.strip() if isinstance(value, str) else ""


def _get_parent_id(conversation: Mapping[str, Any]) -> str:
    metadata = conversation.get("metadata")
    if not isinstance(metadata, Mapping):
        return ""
    value = metadata.get("parentConversationId")
    return value.strip() if isinstance(value, str) else ""


def _get_summary(conversation: Mapping[str, Any]) -> str:
    state = conversation.get("state")
    if not isinstance(state, Mapping):
        return ""
    value = state.get("summary")
    return value.strip() if isinstance(value, str) else ""


def _get_run_state(conversation: Mapping[str, Any]) -> str:
    state = conversation.get("state")
    if not isinstance(state, Mapping):
        return ""
    value = state.get("runState")
    return value.strip() if isinstance(value, str) else ""


def _is_archived(conversation: Mapping[str, Any]) -> bool:
    annotations = conversation.get("annotations")
    if not isinstance(annotations, Mapping):
        return False
    return bool(annotations.get("archived", False))


def _read_prompt_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            content = handle.read()
    except FileNotFoundError as exc:
        raise ChatCliError(f"Файл промпта не найден: {path}", exit_code=2) from exc
    except OSError as exc:
        raise ChatCliError(f"Не удалось прочитать файл промпта {path}: {exc}", exit_code=2) from exc
    if not content.strip():
        raise ChatCliError(f"Файл промпта пуст: {path}", exit_code=2)
    return content


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_new(
    args: argparse.Namespace,
    env: Mapping[str, str],
    rpc: RpcCaller,
) -> int:
    if args.project is not None and args.no_project:
        raise ChatCliError("Нельзя указывать одновременно --project и --no-project.", exit_code=2)

    if args.no_project:
        effective_project: str | None = None
    elif args.project is not None:
        effective_project = args.project.strip()
        if not effective_project:
            raise ChatCliError("Параметр --project не может быть пустым.", exit_code=2)
    else:
        effective_project = env.get("ANTIGRAVITY_PROJECT_ID", "").strip() or None

    if args.environment is not None:
        environment_id = args.environment.strip()
        if not environment_id:
            raise ChatCliError("Параметр --environment не может быть пустым.", exit_code=2)
        if not effective_project:
            raise ChatCliError(
                "Параметр --environment требует указанного --project или переменной ANTIGRAVITY_PROJECT_ID.",
                exit_code=2,
            )
    else:
        environment_id = ""

    payload: dict[str, Any] = {}
    if effective_project:
        payload["projectId"] = effective_project
    if environment_id:
        payload["environmentId"] = environment_id
    if args.title is not None:
        normalized_title = normalize_title(args.title)
        if not normalized_title:
            raise ChatCliError("Заголовок --title не может быть пустым.", exit_code=2)
        payload["title"] = normalized_title
    if args.model is not None:
        model_value = args.model.strip()
        if not model_value:
            raise ChatCliError("Параметр --model не может быть пустым.", exit_code=2)
        payload["model"] = model_value

    tags = deduplicate(args.tag)
    if tags:
        payload["tags"] = tags

    prompt_items: list[dict[str, str]] = []
    for kind, value in args.prompt_items or ():
        if kind == "text":
            if not value.strip():
                raise ChatCliError("Текст --prompt не может быть пустым.", exit_code=2)
            prompt_items.append({"text": value})
        elif kind == "file":
            prompt_items.append({"text": _read_prompt_file(value)})
    if prompt_items:
        payload["prompt"] = prompt_items

    if args.dry_run:
        _print_json({
            "url": build_url("CreateConversation", env, allow_placeholder=True),
            "payload": payload,
        })
        return 0

    response = rpc("CreateConversation", payload)
    if args.json:
        _print_json(response)
        return 0

    conversation = _unwrap_conversation(response)
    cid = str(conversation.get("id", "")).strip()
    metadata = conversation.get("metadata") if isinstance(conversation.get("metadata"), Mapping) else {}
    title = _get_title(conversation) or _get_summary(conversation) or payload.get("title", "")
    project_id = str(metadata.get("projectId", "")).strip() or payload.get("projectId", "")
    model = payload.get("model", "")

    parts: list[str] = []
    if cid:
        parts.append(f"id={cid}")
    if title:
        parts.append(f"title={title}")
    if project_id:
        parts.append(f"project={project_id}")
    if model:
        parts.append(f"model={model}")
    print("Создан чат: " + ", ".join(parts) if parts else "Создан чат.")
    if cid:
        print(f"conversation://{cid}")
    return 0


def cmd_title(
    args: argparse.Namespace,
    env: Mapping[str, str],
    rpc: RpcCaller,
    sleep_fn: SleepFn = time.sleep,
) -> int:
    target_title = normalize_title(" ".join(args.title))
    if not target_title:
        raise ChatCliError("Новый заголовок не может быть пустым.", exit_code=2)

    explicit_id = args.conversation_id is not None
    conversation_id = (
        args.conversation_id.strip()
        if explicit_id
        else env.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    )

    if args.dry_run:
        dry_id = conversation_id or "<ANTIGRAVITY_CONVERSATION_ID>"
        _print_json({
            "url": build_url("UpdateConversation", env, allow_placeholder=True),
            "payload": {
                "conversationId": dry_id,
                "annotations": {"title": target_title},
            },
        })
        return 0

    if not conversation_id:
        raise ChatCliError(
            "Не задан --conversation-id и отсутствует переменная окружения ANTIGRAVITY_CONVERSATION_ID.",
            exit_code=2,
        )

    conversation = _unwrap_conversation(rpc("GetConversation", {"conversationId": conversation_id}))
    if _get_parent_id(conversation) and not explicit_id:
        if args.json:
            _print_json({
                "status": "skipped",
                "reason": "subagent",
                "conversationId": conversation_id,
            })
        else:
            print("ag-chat title: skipped (subagent conversation)")
        return 0

    current_title = _get_title(conversation)
    if not current_title:
        for _ in range(AUTO_TITLE_WAIT_ATTEMPTS):
            sleep_fn(AUTO_TITLE_WAIT_INTERVAL)
            conversation = _unwrap_conversation(rpc("GetConversation", {"conversationId": conversation_id}))
            current_title = _get_title(conversation)
            if current_title:
                break

    if current_title == target_title:
        if args.json:
            _print_json({
                "status": "unchanged",
                "conversationId": conversation_id,
                "title": current_title,
            })
        else:
            print(f"ag-chat title: unchanged ({current_title})")
        return 0

    if TASK_TITLE_RE.match(current_title) and not args.force:
        if args.json:
            _print_json({
                "status": "preserved",
                "conversationId": conversation_id,
                "title": current_title,
                "requestedTitle": target_title,
            })
        else:
            print(
                f"ag-chat title: preserved existing task title ({current_title}); "
                "pass --force to overwrite"
            )
        return 0

    response = rpc(
        "UpdateConversation",
        {
            "conversationId": conversation_id,
            "annotations": {"title": target_title},
        },
    )
    if args.json:
        _print_json(response)
        return 0

    print(f"ag-chat title: '{current_title}' -> '{target_title}'")
    return 0


def _order_archive_ids(ids: list[str], current_id: str, archived: bool) -> list[str]:
    """При архивации переносит текущий чат в конец списка."""
    if archived and current_id and current_id in ids and len(ids) > 1:
        return [cid for cid in ids if cid != current_id] + [current_id]
    return ids


def cmd_set_archived(
    args: argparse.Namespace,
    env: Mapping[str, str],
    rpc: RpcCaller,
    *,
    archived: bool,
) -> int:
    current_id = env.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    explicit_ids = args.conversation_id is not None
    ids = deduplicate(args.conversation_id)
    if explicit_ids and not ids:
        raise ChatCliError("Передан пустой --conversation-id.", exit_code=2)
    if not ids:
        if current_id:
            ids = [current_id]
        elif args.dry_run:
            ids = ["<ANTIGRAVITY_CONVERSATION_ID>"]
        else:
            raise ChatCliError(
                "Не задан --conversation-id и отсутствует переменная окружения ANTIGRAVITY_CONVERSATION_ID.",
                exit_code=2,
            )

    ordered_ids = _order_archive_ids(ids, current_id, archived)
    payloads = [
        {"conversationId": cid, "annotations": {"archived": archived}}
        for cid in ordered_ids
    ]

    if args.dry_run:
        output: dict[str, Any] = {
            "url": build_url("UpdateConversation", env, allow_placeholder=True),
        }
        if len(payloads) == 1:
            output["payload"] = payloads[0]
        else:
            output["payloads"] = payloads
        _print_json(output)
        return 0

    responses: list[dict[str, Any]] = []
    for payload in payloads:
        responses.append(rpc("UpdateConversation", payload))

    if args.json:
        _print_json(responses[0] if len(responses) == 1 else {"conversations": responses})
        return 0

    action_label = "Архивирован" if archived else "Разархивирован"
    for cid in ordered_ids:
        suffix = " [current]" if cid == current_id else ""
        print(f"{action_label}: {cid}{suffix}")
    return 0


def cmd_list(
    args: argparse.Namespace,
    env: Mapping[str, str],
    rpc: RpcCaller,
) -> int:
    if args.project is not None and args.current_project:
        raise ChatCliError("Нельзя указывать одновременно --project и --current-project.", exit_code=2)
    if args.limit < 1 or args.limit > MAX_LIST_LIMIT:
        raise ChatCliError(f"Параметр --limit должен быть в диапазоне 1..{MAX_LIST_LIMIT}.", exit_code=2)

    payload: dict[str, Any] = {
        "pageSize": args.limit,
        "includeArchived": bool(args.include_archived),
    }
    if args.current_project:
        current_project = env.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        if not current_project:
            raise ChatCliError("Не задана переменная окружения ANTIGRAVITY_PROJECT_ID.", exit_code=2)
        payload["projectId"] = current_project
    elif args.project is not None:
        project_id = args.project.strip()
        if not project_id:
            raise ChatCliError("Параметр --project не может быть пустым.", exit_code=2)
        payload["projectId"] = project_id

    tags = deduplicate(args.tag)
    if tags:
        payload["tags"] = tags

    response = rpc("ListConversations", payload)
    raw_conversations = response.get("conversations")
    conversations = [item for item in raw_conversations if isinstance(item, dict)] if isinstance(raw_conversations, list) else []

    prefix = args.prefix.strip().casefold() if args.prefix else ""
    if prefix:
        conversations = [
            item for item in conversations
            if prefix in _get_title(item).casefold() or prefix in _get_summary(item).casefold()
        ]

    if args.json:
        result = dict(response)
        result["conversations"] = conversations
        _print_json(result)
        return 0

    current_id = env.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not conversations:
        print("Чаты не найдены.")
        return 0

    for item in conversations:
        cid = str(item.get("id", "")).strip()
        markers: list[str] = []
        if cid and cid == current_id:
            markers.append("[current]")
        if _is_archived(item):
            markers.append("[archived]")
        title = _get_title(item) or _get_summary(item) or "(без заголовка)"
        run_state = _get_run_state(item)
        marker_text = (" " + " ".join(markers)) if markers else ""
        state_text = f" ({run_state})" if run_state else ""
        print(f"{cid}{marker_text} - {title}{state_text}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов CLI ag-chat."""
    parser = argparse.ArgumentParser(
        prog="ag-chat",
        description="Управление локальными чатами Antigravity через ConversationService.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_new = subparsers.add_parser("new", help="Создать новый чат (CreateConversation).")
    p_new.add_argument("--title", help="Заголовок нового чата.")
    p_new.add_argument(
        "--prompt",
        dest="prompt_items",
        action=_OrderedPromptAction,
        kind="text",
        help="Стартовый текст промпта (можно указывать несколько раз).",
    )
    p_new.add_argument(
        "--prompt-file",
        dest="prompt_items",
        action=_OrderedPromptAction,
        kind="file",
        help="Путь к UTF-8 файлу со стартовым промптом (можно указывать несколько раз).",
    )
    p_new.add_argument("--model", help="Алиас модели (flash_lite, flash, pro) или её ID.")
    p_new.add_argument("--tag", action="append", help="Тег беседы (можно указывать несколько раз).")
    p_new.add_argument("--project", help="Явный projectId для нового чата.")
    p_new.add_argument("--no-project", action="store_true", help="Создать чат вне проекта.")
    p_new.add_argument("--environment", help="Идентификатор environmentId внутри проекта.")
    p_new.add_argument("--json", action="store_true", help="Вывести сырой JSON-ответ сервера.")
    p_new.add_argument("--dry-run", action="store_true", help="Показать URL и payload без запроса.")

    p_title = subparsers.add_parser("title", help="Переименовать чат (GetConversation + UpdateConversation).")
    p_title.add_argument("title", nargs="+", help="Новый заголовок чата.")
    p_title.add_argument("--force", action="store_true", help="Перезаписать существующий заголовок задачи.")
    p_title.add_argument("--conversation-id", help="ID чата (по умолчанию ANTIGRAVITY_CONVERSATION_ID).")
    p_title.add_argument("--json", action="store_true", help="Вывести JSON-ответ или статус.")
    p_title.add_argument("--dry-run", action="store_true", help="Показать URL и payload без запроса.")

    p_archive = subparsers.add_parser("archive", help="Архивировать чат(ы) (UpdateConversation).")
    p_archive.add_argument(
        "--conversation-id",
        action="append",
        help="ID чата (можно указывать несколько раз; по умолчанию текущий чат).",
    )
    p_archive.add_argument("--json", action="store_true", help="Вывести сырой JSON-ответ сервера.")
    p_archive.add_argument("--dry-run", action="store_true", help="Показать URL и payload без запроса.")

    p_unarchive = subparsers.add_parser("unarchive", help="Разархивировать чат(ы) (UpdateConversation).")
    p_unarchive.add_argument(
        "--conversation-id",
        action="append",
        help="ID чата (можно указывать несколько раз; по умолчанию текущий чат).",
    )
    p_unarchive.add_argument("--json", action="store_true", help="Вывести сырой JSON-ответ сервера.")
    p_unarchive.add_argument("--dry-run", action="store_true", help="Показать URL и payload без запроса.")

    p_list = subparsers.add_parser("list", help="Показать список локальных чатов (ListConversations).")
    p_list.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIST_LIMIT,
        help=f"Максимальное число записей (по умолчанию {DEFAULT_LIST_LIMIT}, макс {MAX_LIST_LIMIT}).",
    )
    p_list.add_argument("--project", help="Фильтр по projectId.")
    p_list.add_argument("--current-project", action="store_true", help="Фильтр по ANTIGRAVITY_PROJECT_ID.")
    p_list.add_argument("--tag", action="append", help="Фильтр по тегам metadata.tags (можно несколько раз).")
    p_list.add_argument(
        "--prefix",
        help="Локальный фильтр по вхождению строки в title или state.summary без учёта регистра.",
    )
    p_list.add_argument("--include-archived", action="store_true", help="Включать архивированные чаты.")
    p_list.add_argument("--json", action="store_true", help="Вывести JSON-ответ.")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    rpc: RpcCaller | None = None,
    sleep_fn: SleepFn = time.sleep,
) -> int:
    """Точка входа CLI."""
    configure_utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    effective_env = os.environ if env is None else env
    effective_rpc: RpcCaller = rpc if rpc is not None else (lambda method, payload: call_rpc(method, payload, effective_env))

    try:
        if args.command == "new":
            return cmd_new(args, effective_env, effective_rpc)
        if args.command == "title":
            return cmd_title(args, effective_env, effective_rpc, sleep_fn=sleep_fn)
        if args.command == "archive":
            return cmd_set_archived(args, effective_env, effective_rpc, archived=True)
        if args.command == "unarchive":
            return cmd_set_archived(args, effective_env, effective_rpc, archived=False)
        if args.command == "list":
            return cmd_list(args, effective_env, effective_rpc)
        raise ChatCliError(f"Неизвестная команда: {args.command}", exit_code=2)
    except ChatCliError as exc:
        print(f"ag-chat: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
