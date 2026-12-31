#!/usr/bin/env python3
"""Помощник параллельной работы с одним EDT-каталогом и worktree задач.

Ведёт манифесты активных параллельных задач в общем каталоге Git
(<git-common-dir>/parallel-work/<task>.json), атомарно проверяет пересечения с
основным каталогом и другими задачами, безопасно переносит файлы в worktree для
коммитов (с защитой от затирания правок в worktree, отставшей базы и потери прав
исполнения), откатывает файлы после доказанного слияния в целевую ветку (с учётом
CRLF и без потери индекса) и координирует блокировку общей рабочей ИБ по
уникальному токену.

Скрипт работает на стандартной библиотеке Python 3.9+ (macOS, Linux, Windows).
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator
import unicodedata
import uuid


MANIFEST_VERSION = 2
STATE_DIR_NAME = "parallel-work"
REGISTRY_LOCK_DIR_NAME = ".registry.lock"
IB_LOCK_DIR_NAME = "ib.lock"
DELETED_SENTINEL = "__DELETED__"
TASK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
SHARED_METADATA_PATTERNS = (
    re.compile(r"(^|/)Configuration\.mdo$", re.IGNORECASE),
    re.compile(r"(^|/)Subsystems/.+\.mdo$", re.IGNORECASE),
    re.compile(r"(^|/)Roles/.+\.mdo$", re.IGNORECASE),
)


class ParallelWorkError(RuntimeError):
    """Ошибка операции parallel-work с кодом возврата CLI."""

    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def fold_path(rel_path: str) -> str:
    """Нормализация пути для сравнения на регистронезависимых ФС и NFC/NFD."""
    return unicodedata.normalize("NFC", rel_path).casefold()


def run_git(
    cwd: Path,
    *args: str,
    check: bool = True,
    binary: bool = False,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[Any]:
    cmd = ["git", "--literal-pathspecs", *args]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        input=input_bytes,
        capture_output=True,
        text=not binary,
        encoding=None if binary else "utf-8",
        errors=None if binary else "replace",
    )
    if check and proc.returncode != 0:
        stderr = (
            proc.stderr.decode("utf-8", errors="replace")
            if binary
            else proc.stderr
        ).strip()
        raise ParallelWorkError(
            f"Команда git {' '.join(args)} завершилась с кодом {proc.returncode}: {stderr}"
        )
    return proc


def list_worktrees(repo_root: Path) -> list[dict[str, Any]]:
    """Возвращает список worktree репозитория: [{'path': Path, 'branch': str | None}]."""
    wt_proc = run_git(repo_root, "worktree", "list", "--porcelain")
    items: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in wt_proc.stdout.splitlines():
        if line.startswith("worktree "):
            if current is not None:
                items.append(current)
            current = {
                "path": Path(line[len("worktree "):].strip()).resolve(),
                "branch": None,
            }
        elif line.startswith("branch refs/heads/") and current is not None:
            current["branch"] = line[len("branch refs/heads/"):].strip()
    if current is not None:
        items.append(current)
    return items


def resolve_repo_context(cwd: Path) -> tuple[Path, Path, Path]:
    """Возвращает (current_root, main_repo, git_common_dir)."""
    top_proc = run_git(cwd, "rev-parse", "--show-toplevel")
    current_root = Path(top_proc.stdout.strip()).resolve()

    common_proc = run_git(current_root, "rev-parse", "--git-common-dir")
    common_raw = Path(common_proc.stdout.strip())
    if not common_raw.is_absolute():
        common_raw = (current_root / common_raw).resolve()
    else:
        common_raw = common_raw.resolve()

    worktrees = list_worktrees(current_root)
    main_repo = worktrees[0]["path"] if worktrees else current_root
    return current_root, main_repo, common_raw


def validate_task_id(task: str) -> str:
    cleaned = task.strip()
    if not TASK_RE.match(cleaned):
        raise ParallelWorkError(
            f"Некорректный идентификатор задачи '{task}': допустимы латиница, цифры, '.', '_' и '-'."
        )
    return cleaned


def state_dir(git_common_dir: Path) -> Path:
    return git_common_dir / STATE_DIR_NAME


def manifest_path(git_common_dir: Path, task: str) -> Path:
    return state_dir(git_common_dir) / f"{validate_task_id(task)}.json"


def ib_lock_dir(git_common_dir: Path) -> Path:
    return state_dir(git_common_dir) / IB_LOCK_DIR_NAME


@contextmanager
def registry_lock(
    git_common_dir: Path,
    operation: str = "registry",
    timeout_seconds: float = 5.0,
) -> Iterator[None]:
    """Межпроцессная блокировка реестра манифестов и операций с блокировкой ИБ."""
    directory = state_dir(git_common_dir)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / REGISTRY_LOCK_DIR_NAME
    deadline = time.monotonic() + timeout_seconds
    acquired = False
    while True:
        try:
            os.mkdir(lock_path)
            acquired = True
            owner_meta = {
                "pid": os.getpid(),
                "operation": operation,
                "started_at": utc_now_iso(),
            }
            try:
                (lock_path / "owner.json").write_text(
                    json.dumps(owner_meta, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            except OSError:
                pass
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                holder = ""
                owner_file = lock_path / "owner.json"
                if owner_file.is_file():
                    try:
                        info = json.loads(owner_file.read_text(encoding="utf-8"))
                        holder = (
                            f" (pid={info.get('pid', '?')}, операция={info.get('operation', '?')}, "
                            f"с={info.get('started_at', '?')})"
                        )
                    except (OSError, json.JSONDecodeError):
                        holder = ""
                raise ParallelWorkError(
                    f"Реестр parallel-work занят другим процессом{holder}: {lock_path}. "
                    "Повторите команду; если процесс аварийно завершился, убедитесь в его отсутствии "
                    "и удалите каталог блокировки вручную.",
                    exit_code=1,
                )
            time.sleep(0.05)
    try:
        yield
    finally:
        if acquired:
            shutil.rmtree(lock_path, ignore_errors=True)


def validate_canonical_rel_path(rel_path: str, context: str = "путь") -> None:
    """Проверяет, что относительный путь строго каноничен, не служебный и безопасен."""
    if not isinstance(rel_path, str) or not rel_path:
        raise ParallelWorkError(f"Пустой {context}.")
    if "\\" in rel_path or "\0" in rel_path or "\n" in rel_path or "\r" in rel_path:
        raise ParallelWorkError(f"Недопустимые символы в пути '{rel_path}' ({context}).")
    if rel_path.startswith("/") or rel_path.endswith("/") or "//" in rel_path:
        raise ParallelWorkError(f"Неканонический путь '{rel_path}' ({context}).")
    if WINDOWS_DRIVE_RE.match(rel_path):
        raise ParallelWorkError(f"Абсолютный путь Windows '{rel_path}' запрещён ({context}).")
    parts = rel_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ParallelWorkError(f"Недопустимые сегменты в пути '{rel_path}' ({context}).")
    if PurePosixPath(rel_path).as_posix() != rel_path:
        raise ParallelWorkError(f"Неканонический путь '{rel_path}' ({context}).")
    if any(fold_path(part) == ".git" for part in parts):
        raise ParallelWorkError(f"Служебный путь Git '{rel_path}' запрещён ({context}).")
    if any(WINDOWS_DRIVE_RE.match(part) or ":" in part for part in parts):
        raise ParallelWorkError(f"Недопустимый сегмент с диском/двоеточием в пути '{rel_path}' ({context}).")


def assert_no_symlinks_under(root: Path, rel_path: str, allow_missing: bool = True) -> Path:
    """Проверяет, что путь внутри root каноничен, не проходит через симлинки и не каталог."""
    validate_canonical_rel_path(rel_path, context=f"в {root}")
    parts = rel_path.split("/")
    current = root
    for idx, part in enumerate(parts):
        current = current / part
        if current.is_symlink():
            raise ParallelWorkError(
                f"Символьная ссылка на пути '{rel_path}' в {root} запрещена для операций parallel-work."
            )
        is_last = idx == len(parts) - 1
        if not current.exists():
            if not is_last or allow_missing:
                return root.joinpath(*parts)
            raise ParallelWorkError(f"Файл '{rel_path}' не найден в {root}.")
        if not is_last and not current.is_dir():
            raise ParallelWorkError(f"Компонент '{part}' в '{rel_path}' не является каталогом.")
        if is_last and current.exists() and not current.is_file():
            raise ParallelWorkError(
                f"Путь '{rel_path}' в {root} не является обычным файлом (каталоги и спецфайлы не поддерживаются)."
            )
    return current


def get_tracked_paths(repo_root: Path) -> list[str]:
    proc = run_git(repo_root, "ls-files", "-z", binary=True)
    return [
        item.decode("utf-8", errors="replace")
        for item in proc.stdout.split(b"\0")
        if item
    ]


def get_status_paths(repo_root: Path) -> dict[str, str]:
    """Возвращает {posix_path: xy_status} для всех изменённых и новых файлов дерева."""
    proc = run_git(repo_root, "status", "--porcelain=v1", "-z", "-uall", binary=True)
    entries = proc.stdout.split(b"\0")
    result: dict[str, str] = {}
    idx = 0
    while idx < len(entries):
        raw = entries[idx]
        idx += 1
        if not raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        if len(text) < 4:
            continue
        xy = text[:2]
        path = text[3:]
        result[path] = xy
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            if idx < len(entries) and entries[idx]:
                old_path = entries[idx].decode("utf-8", errors="replace")
                result[old_path] = xy
                idx += 1
    return result


def get_staged_paths(repo_root: Path) -> list[str]:
    proc = run_git(
        repo_root, "diff", "--cached", "--name-only", "--no-renames", "-z", binary=True
    )
    return sorted({
        item.decode("utf-8", errors="replace")
        for item in proc.stdout.split(b"\0")
        if item
    })


def build_canonical_map(main_repo: Path, git_common_dir: Path) -> dict[str, list[str]]:
    """Строит карту {fold_path: [canonical_paths...]} без потери различий регистра на Linux."""
    cmap: dict[str, list[str]] = {}

    def register(path_str: str) -> None:
        key = fold_path(path_str)
        bucket = cmap.setdefault(key, [])
        if path_str not in bucket:
            bucket.append(path_str)

    for p in get_tracked_paths(main_repo):
        register(p)
    for p in get_status_paths(main_repo):
        register(p)
    for m in load_all_manifests(git_common_dir, main_repo):
        for entry in m["files"]:
            register(entry["path"])
    return cmap


def resolve_canonical_path(rel_posix: str, canonical_map: dict[str, list[str]] | None) -> str:
    """Точное совпадение имеет приоритет; неоднозначность по регистру отклоняется."""
    if canonical_map is None:
        return rel_posix
    candidates = canonical_map.get(fold_path(rel_posix))
    if not candidates:
        return rel_posix
    if rel_posix in candidates:
        return rel_posix
    if len(candidates) == 1:
        return candidates[0]
    raise ParallelWorkError(
        f"Неоднозначный путь '{rel_posix}': в репозитории найдено несколько вариантов регистра: "
        f"{', '.join(sorted(candidates))}. Укажите точный путь."
    )


def normalize_rel_path(
    raw_path: str,
    main_repo: Path,
    cwd: Path,
    canonical_map: dict[str, list[str]] | None = None,
) -> str:
    """Нормализует путь к строго каноническому POSIX-формату внутри main_repo."""
    cleaned = raw_path.strip()
    if not cleaned:
        raise ParallelWorkError("Пустой путь файла.")

    posix_raw = cleaned.replace("\\", "/")
    if WINDOWS_DRIVE_RE.match(posix_raw) and os.name != "nt":
        raise ParallelWorkError(f"Абсолютный путь Windows '{raw_path}' лежит вне репозитория {main_repo}.")

    candidate_os = Path(cleaned)
    if candidate_os.is_absolute():
        abs_norm = Path(os.path.normpath(str(candidate_os)))
        try:
            rel = abs_norm.relative_to(main_repo)
        except ValueError:
            try:
                rel = abs_norm.resolve().relative_to(main_repo)
            except ValueError as exc:
                raise ParallelWorkError(
                    f"Путь '{raw_path}' лежит вне репозитория {main_repo}."
                ) from exc
        rel_posix = rel.as_posix()
    else:
        try:
            cwd_rel = cwd.relative_to(main_repo)
        except ValueError:
            cwd_rel = None
        if cwd_rel is not None and cwd_rel != Path("."):
            from_root_norm = Path(os.path.normpath(str(main_repo / posix_raw)))
            from_cwd_norm = Path(os.path.normpath(str(cwd / posix_raw)))
            chosen = (
                from_cwd_norm
                if (not from_root_norm.exists() and from_cwd_norm.exists())
                else from_root_norm
            )
            try:
                rel_posix = chosen.relative_to(main_repo).as_posix()
            except ValueError as exc:
                raise ParallelWorkError(
                    f"Путь '{raw_path}' выходит за пределы репозитория {main_repo}."
                ) from exc
        else:
            joined = Path(os.path.normpath(str(main_repo / posix_raw)))
            try:
                rel_posix = joined.relative_to(main_repo).as_posix()
            except ValueError as exc:
                raise ParallelWorkError(
                    f"Путь '{raw_path}' выходит за пределы репозитория {main_repo}."
                ) from exc

    while rel_posix.startswith("./"):
        rel_posix = rel_posix[2:]

    validate_canonical_rel_path(rel_posix, context=f"ввод '{raw_path}'")
    assert_no_symlinks_under(main_repo, rel_posix, allow_missing=True)
    rel_posix = resolve_canonical_path(rel_posix, canonical_map)
    validate_canonical_rel_path(rel_posix, context=f"канонический путь для '{raw_path}'")
    return rel_posix


def is_shared_metadata_path(rel_path: str) -> bool:
    norm = unicodedata.normalize("NFC", rel_path)
    return any(pattern.search(norm) for pattern in SHARED_METADATA_PATTERNS)


def validate_manifest_data(
    data: Any,
    source_path: Path,
    main_repo: Path | None = None,
) -> dict[str, Any]:
    """Строго валидирует структуру, типы, каноничность путей и соответствие имени файла."""
    if not isinstance(data, dict):
        raise ParallelWorkError(f"Повреждён манифест {source_path}: ожидается объект JSON.")
    version = data.get("version")
    if version not in (1, MANIFEST_VERSION):
        raise ParallelWorkError(
            f"Неподдерживаемая версия манифеста {source_path}: {version!r}."
        )

    for key in ("task", "mode", "branch", "base_branch", "main_repo", "worktree"):
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ParallelWorkError(
                f"В манифесте {source_path} отсутствует или некорректно поле '{key}'."
            )

    task_id = validate_task_id(data["task"])
    if source_path.stem != task_id:
        raise ParallelWorkError(
            f"Имя файла манифеста '{source_path.name}' не соответствует полю task '{task_id}'."
        )
    if data["mode"] not in ("edt", "isolated"):
        raise ParallelWorkError(
            f"Некорректный режим '{data['mode']}' в манифесте {source_path}."
        )
    if main_repo is not None:
        recorded_main = Path(data["main_repo"]).resolve()
        if recorded_main != main_repo:
            raise ParallelWorkError(
                f"Манифест {source_path} относится к другому основному каталогу ({recorded_main} != {main_repo})."
            )

    files = data.get("files")
    if not isinstance(files, list):
        raise ParallelWorkError(f"Поле 'files' в манифесте {source_path} должно быть списком.")

    seen_exact: set[str] = set()
    normalized_files: list[dict[str, Any]] = []
    for entry in files:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ParallelWorkError(f"Некорректная запись файла в манифесте {source_path}.")
        rel = entry["path"]
        validate_canonical_rel_path(rel, context=f"манифест {source_path}")
        if rel in seen_exact:
            raise ParallelWorkError(
                f"Дублирующийся путь '{rel}' в манифесте {source_path}."
            )
        seen_exact.add(rel)

        if "originally_in_head" in entry:
            orig_in_head = entry["originally_in_head"]
            if not isinstance(orig_in_head, bool):
                raise ParallelWorkError(
                    f"Поле 'originally_in_head' в {source_path} для '{rel}' должно быть bool."
                )
        else:
            orig_in_head = entry.get("kind", "modified") != "added"

        base_head_blob = entry.get("base_head_blob")
        if base_head_blob is not None and not isinstance(base_head_blob, str):
            raise ParallelWorkError(
                f"Поле 'base_head_blob' в {source_path} для '{rel}' должно быть строкой или null."
            )
        last_synced_blob = entry.get("last_synced_blob")
        if last_synced_blob is not None and not isinstance(last_synced_blob, str):
            raise ParallelWorkError(
                f"Поле 'last_synced_blob' в {source_path} для '{rel}' должно быть строкой или null."
            )
        rolled_back = entry.get("rolled_back", False)
        if not isinstance(rolled_back, bool):
            raise ParallelWorkError(
                f"Поле 'rolled_back' в {source_path} для '{rel}' должно быть bool."
            )
        normalized_files.append({
            "path": rel,
            "originally_in_head": orig_in_head,
            "base_head_blob": base_head_blob,
            "last_synced_blob": last_synced_blob,
            "rolled_back": rolled_back,
        })

    validated = dict(data)
    validated["version"] = MANIFEST_VERSION
    validated["files"] = normalized_files
    return validated


def load_manifest(
    git_common_dir: Path,
    task: str,
    main_repo: Path | None = None,
) -> dict[str, Any]:
    path = manifest_path(git_common_dir, task)
    if not path.is_file():
        raise ParallelWorkError(f"Манифест задачи '{task}' не найден ({path}).")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ParallelWorkError(f"Повреждён манифест {path}: {exc}") from exc
    return validate_manifest_data(raw, path, main_repo=main_repo)


def save_manifest(git_common_dir: Path, data: dict[str, Any]) -> Path:
    directory = state_dir(git_common_dir)
    directory.mkdir(parents=True, exist_ok=True)
    data["version"] = MANIFEST_VERSION
    data["updated_at"] = utc_now_iso()
    path = manifest_path(git_common_dir, data["task"])
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_bytes(path, payload, mode=0o600)
    return path


def load_all_manifests(
    git_common_dir: Path,
    main_repo: Path | None = None,
) -> list[dict[str, Any]]:
    directory = state_dir(git_common_dir)
    if not directory.is_dir():
        return []
    result: list[dict[str, Any]] = []
    for item in sorted(directory.glob("*.json")):
        try:
            raw = json.loads(item.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ParallelWorkError(f"Повреждён манифест {item}: {exc}") from exc
        result.append(validate_manifest_data(raw, item, main_repo=main_repo))
    return result


def ref_exists(repo_root: Path, ref: str) -> bool:
    proc = run_git(repo_root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return proc.returncode == 0


def resolve_commit_sha(repo_root: Path, ref: str) -> str:
    proc = run_git(repo_root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    if proc.returncode != 0:
        raise ParallelWorkError(f"Ревизия '{ref}' не найдена в git.")
    return proc.stdout.strip()


def current_branch(repo_root: Path) -> str:
    proc = run_git(repo_root, "branch", "--show-current", check=False)
    name = proc.stdout.strip()
    return name if name else "detached"


def format_file_state(sha: str, mode: str) -> str:
    """Формирует токен состояния файла: на POSIX учитывает бит исполнения (100755/100644)."""
    if os.name == "nt":
        return sha
    norm_mode = "100755" if mode == "100755" else "100644"
    return f"{norm_mode}:{sha}"


def states_equal(state_a: str | None, state_b: str | None) -> bool:
    """Сравнивает токены состояния (поддерживает и прежний формат без префикса mode)."""
    if state_a is None or state_b is None:
        return state_a is state_b
    if state_a == state_b:
        return True
    if os.name == "nt":
        return state_a.split(":")[-1] == state_b.split(":")[-1]
    return False


def git_blob_id_at_ref(repo_root: Path, ref: str, rel_path: str) -> str | None:
    """Возвращает состояние файла (mode:sha на POSIX, sha на Windows) в ref или None."""
    if not ref_exists(repo_root, ref):
        raise ParallelWorkError(f"Ревизия '{ref}' не найдена в git.")
    proc = run_git(repo_root, "ls-tree", "-z", ref, "--", rel_path, binary=True)
    raw = proc.stdout.strip(b"\0")
    if not raw:
        return None
    entry = raw.split(b"\0")[0].decode("utf-8", errors="replace")
    meta, _, _ = entry.partition("\t")
    parts = meta.split()
    if len(parts) < 3:
        raise ParallelWorkError(f"Неожиданный ответ git ls-tree для '{rel_path}' в '{ref}': {entry}")
    git_mode, obj_type, sha = parts[0], parts[1], parts[2]
    if obj_type != "blob":
        raise ParallelWorkError(
            f"Путь '{rel_path}' в '{ref}' имеет тип '{obj_type}', ожидался обычный файл (blob)."
        )
    return format_file_state(sha, git_mode)


def worktree_file_blob_id(repo_root: Path, rel_path: str) -> str | None:
    """Вычисляет состояние файла на диске (mode:sha с учётом core.autocrlf и .gitattributes)."""
    disk_file = assert_no_symlinks_under(repo_root, rel_path, allow_missing=True)
    if not disk_file.exists():
        return None
    data = disk_file.read_bytes()
    proc = run_git(
        repo_root,
        "hash-object",
        "--stdin",
        "--path",
        rel_path,
        binary=True,
        input_bytes=data,
    )
    sha = proc.stdout.decode("utf-8", errors="replace").strip()
    if os.name == "nt":
        return sha
    is_exec = bool(disk_file.stat().st_mode & stat.S_IXUSR)
    return format_file_state(sha, "100755" if is_exec else "100644")


def staged_blob_id(repo_root: Path, rel_path: str) -> str | None:
    """Возвращает состояние файла в индексе (mode:sha) или None, если его нет в индексе."""
    proc = run_git(repo_root, "ls-files", "--stage", "-z", "--", rel_path, binary=True)
    raw = proc.stdout.strip(b"\0")
    if not raw:
        return None
    entry = raw.split(b"\0")[0].decode("utf-8", errors="replace")
    meta, _, _ = entry.partition("\t")
    parts = meta.split()
    if len(parts) < 2:
        raise ParallelWorkError(f"Неожиданный ответ git ls-files --stage для '{rel_path}': {entry}")
    git_mode, sha = parts[0], parts[1]
    return format_file_state(sha, git_mode)


def get_branch_commit_paths(repo_root: Path, base_branch: str) -> list[str]:
    """Возвращает файлы, затронутые в коммитах текущей ветки относительно base_branch."""
    if ref_exists(repo_root, base_branch):
        base_ref = base_branch
    elif ref_exists(repo_root, f"origin/{base_branch}"):
        base_ref = f"origin/{base_branch}"
    else:
        raise ParallelWorkError(
            f"Базовая ветка '{base_branch}' не найдена (ни локально, ни origin/{base_branch})."
        )
    mb_proc = run_git(repo_root, "merge-base", base_ref, "HEAD", check=False)
    if mb_proc.returncode != 0 or not mb_proc.stdout.strip():
        raise ParallelWorkError(
            f"Не удалось определить общий коммит (merge-base) между '{base_ref}' и HEAD."
        )
    merge_base = mb_proc.stdout.strip()
    diff_proc = run_git(
        repo_root,
        "diff",
        "--name-only",
        "--no-renames",
        "-z",
        f"{merge_base}..HEAD",
        binary=True,
    )
    paths = [
        item.decode("utf-8", errors="replace")
        for item in diff_proc.stdout.split(b"\0")
        if item
    ]
    return sorted(set(paths))


def assert_registered_worktree(
    main_repo: Path,
    wt_path: Path,
    expected_branch: str | None = None,
) -> None:
    resolved_wt = wt_path.resolve()
    registered = list_worktrees(main_repo)
    match = next((item for item in registered if item["path"] == resolved_wt), None)
    if match is None:
        raise ParallelWorkError(
            f"Каталог {resolved_wt} не зарегистрирован как worktree репозитория {main_repo}."
        )
    if resolved_wt == main_repo:
        raise ParallelWorkError("Worktree параллельной задачи не может совпадать с основным каталогом.")
    if expected_branch is not None and match["branch"] != expected_branch:
        actual = match["branch"] or "detached"
        raise ParallelWorkError(
            f"В worktree {resolved_wt} открыта ветка '{actual}', ожидалась '{expected_branch}'."
        )


def collect_conflicts(
    main_repo: Path,
    git_common_dir: Path,
    task: str,
    base_branch: str,
    target_paths: list[str],
    own_exact: set[str],
) -> dict[str, list[dict[str, str]]]:
    """Ищет пересечения target_paths с деревом, веткой, другими манифестами и общими .mdo."""
    status_map = get_status_paths(main_repo)
    status_by_fold: dict[str, list[tuple[str, str]]] = {}
    for p, st in status_map.items():
        status_by_fold.setdefault(fold_path(p), []).append((p, st))

    branch_paths = get_branch_commit_paths(main_repo, base_branch)
    branch_by_fold: dict[str, list[str]] = {}
    for p in branch_paths:
        branch_by_fold.setdefault(fold_path(p), []).append(p)

    other_owners: dict[str, list[str]] = {}
    for other in load_all_manifests(git_common_dir, main_repo):
        if other["task"] == task:
            continue
        for entry in other["files"]:
            other_owners.setdefault(fold_path(entry["path"]), []).append(other["task"])

    conflicts: dict[str, list[dict[str, str]]] = {
        "uncommitted_main": [],
        "main_branch_commits": [],
        "other_manifests": [],
        "shared_metadata": [],
    }

    seen: set[str] = set()
    for path in sorted(target_paths):
        if path in seen:
            continue
        seen.add(path)
        folded = fold_path(path)

        if folded in other_owners:
            conflicts["other_manifests"].append({
                "path": path,
                "owners": ", ".join(sorted(set(other_owners[folded]))),
            })
        elif folded in status_by_fold and path not in own_exact:
            matches = status_by_fold[folded]
            exact = [m for m in matches if m[0] == path]
            chosen = exact[0] if exact else matches[0]
            if chosen[0] not in own_exact:
                conflicts["uncommitted_main"].append({
                    "path": chosen[0],
                    "status": chosen[1],
                })
        if folded in branch_by_fold:
            bmatches = branch_by_fold[folded]
            chosen_b = path if path in bmatches else bmatches[0]
            conflicts["main_branch_commits"].append({
                "path": chosen_b,
                "branch": current_branch(main_repo),
            })
        if is_shared_metadata_path(path):
            conflicts["shared_metadata"].append({
                "path": path,
                "reason": "Общий файл метаданных 1С - примените правило «пустышки» или согласуйте перенос.",
            })
    return conflicts


def has_any_conflicts(conflicts: dict[str, list[dict[str, str]]]) -> bool:
    return any(bool(items) for items in conflicts.values())


def print_conflicts(conflicts: dict[str, list[dict[str, str]]]) -> None:
    if conflicts["uncommitted_main"]:
        print("Пересечение с незакоммиченными правками основного каталога:")
        for item in conflicts["uncommitted_main"]:
            print(f"  [{item['status']}] {item['path']}")
    if conflicts["main_branch_commits"]:
        print("Пересечение с коммитами основной ветки (относительно ветки разработки):")
        for item in conflicts["main_branch_commits"]:
            print(f"  ({item['branch']}) {item['path']}")
    if conflicts["other_manifests"]:
        print("Пересечение с другой активной параллельной задачей:")
        for item in conflicts["other_manifests"]:
            print(f"  ({item['owners']}) {item['path']}")
    if conflicts["shared_metadata"]:
        print("Общие файлы метаданных (требуется правило «пустышки» или согласование):")
        for item in conflicts["shared_metadata"]:
            print(f"  [shared] {item['path']}")


def read_ib_lock_info(git_common_dir: Path) -> dict[str, Any] | None:
    ldir = ib_lock_dir(git_common_dir)
    if not ldir.exists():
        return None
    owner_file = ldir / "owner.json"
    if owner_file.is_file():
        try:
            data = json.loads(owner_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("task"), str) or not data.get("task"):
                return {"corrupted": True, "error": "некорректная или неполная структура owner.json"}
            return data
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return {"corrupted": True, "error": "не удалось разобрать owner.json"}
    return {"corrupted": True, "error": "отсутствует owner.json"}


PUBLIC_LOCK_FIELDS = ("task", "operation", "session", "pid", "started_at", "corrupted", "error")


def public_lock_info(info: dict[str, Any] | None) -> dict[str, Any] | None:
    """Возвращает только разрешённые публичные поля владельца блокировки (без token и raw)."""
    if info is None:
        return None
    cleaned = {k: info[k] for k in PUBLIC_LOCK_FIELDS if k in info}
    if not cleaned:
        return {"corrupted": True, "error": "пустые метаданные блокировки"}
    return cleaned


def current_session_label(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    for env_key in ("ANTIGRAVITY_CONVERSATION_ID", "CODEX_THREAD_ID", "CLAUDE_SESSION_ID"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return f"{env_key}={val}"
    return f"ppid={os.getppid()}"


def effective_file_kind(main_repo: Path, entry: dict[str, Any]) -> str:
    exists_now = (main_repo / entry["path"]).exists()
    if not entry["originally_in_head"]:
        return "added" if exists_now else "removed_untracked"
    return "modified" if exists_now else "deleted"


def atomic_write_bytes(dst: Path, content: bytes, mode: int | None = None) -> None:
    """Атомарно записывает файл с сохранением прав (решает проблему 0600 у NamedTemporaryFile)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(dst.parent),
            prefix=f".{dst.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(content)
            tmp_path = Path(handle.name)
        if mode is not None and os.name != "nt":
            os.chmod(tmp_path, stat.S_IMODE(mode))
        os.replace(tmp_path, dst)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def prune_empty_parents(path: Path, stop_at: Path) -> None:
    parent = path.parent
    while parent != stop_at and stop_at in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def cmd_status(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    manifests = load_all_manifests(git_common_dir, main_repo)
    status_map = get_status_paths(main_repo)
    lock_public = public_lock_info(read_ib_lock_info(git_common_dir))

    owned_by_parallel_exact: dict[str, list[str]] = {}
    for manifest in manifests:
        for entry in manifest["files"]:
            owned_by_parallel_exact.setdefault(entry["path"], []).append(manifest["task"])

    main_only: dict[str, str] = {}
    parallel_dirty: dict[str, dict[str, Any]] = {}
    for p, st in status_map.items():
        if p in owned_by_parallel_exact:
            parallel_dirty[p] = {"status": st, "tasks": sorted(set(owned_by_parallel_exact[p]))}
        else:
            main_only[p] = st

    registered_wt = {item["path"]: item["branch"] for item in list_worktrees(main_repo)}
    payload = {
        "main_repo": str(main_repo),
        "main_branch": current_branch(main_repo),
        "ib_lock": lock_public,
        "tasks": [
            {
                "task": m["task"],
                "mode": m["mode"],
                "branch": m["branch"],
                "base_branch": m["base_branch"],
                "worktree": m["worktree"],
                "worktree_exists": (
                    Path(m["worktree"]).resolve() in registered_wt
                    and registered_wt[Path(m["worktree"]).resolve()] == m["branch"]
                    and Path(m["worktree"]).is_dir()
                ),
                "rolled_back_at": m.get("rolled_back_at"),
                "files_count": len(m["files"]),
                "files": [
                    {
                        **entry,
                        "kind": effective_file_kind(main_repo, entry),
                    }
                    for entry in m["files"]
                ],
            }
            for m in manifests
        ],
        "main_uncommitted_own": main_only,
        "main_uncommitted_parallel": parallel_dirty,
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Основной каталог: {main_repo} (ветка: {payload['main_branch']})")
    if lock_public is not None:
        if lock_public.get("corrupted"):
            print(f"Блокировка ИБ: ЗАНЯТА (повреждена: {lock_public.get('error', '?')})")
        else:
            print(
                f"Блокировка ИБ: ЗАНЯТА задачей {lock_public.get('task', '?')} "
                f"({lock_public.get('operation', '?')}, сессия {lock_public.get('session', '?')}, "
                f"с {lock_public.get('started_at', '?')})"
            )
    else:
        print("Блокировка ИБ: свободна")

    if not manifests:
        print("Активные параллельные задачи: нет")
    else:
        print(f"Активные параллельные задачи ({len(manifests)}):")
        for item in payload["tasks"]:
            wt_state = "есть" if item["worktree_exists"] else "НЕТ НА ДИСКЕ / ДРУГАЯ ВЕТКА"
            rb_note = f", откачена {item['rolled_back_at']}" if item["rolled_back_at"] else ""
            print(
                f"  - {item['task']} [{item['mode']}]: ветка {item['branch']} "
                f"(база {item['base_branch']}), worktree {item['worktree']} ({wt_state}), "
                f"файлов в манифесте: {item['files_count']}{rb_note}"
            )

    if main_only:
        print(f"Незакоммиченные файлы основной ветки ({len(main_only)}):")
        for p, st in sorted(main_only.items()):
            print(f"  [{st}] {p}")
    if parallel_dirty:
        print(f"Незакоммиченные файлы параллельных задач в основном каталоге ({len(parallel_dirty)}):")
        for p, info in sorted(parallel_dirty.items()):
            tasks_str = ", ".join(info["tasks"])
            print(f"  [{info['status']}] {p}  <- {tasks_str}")
    return 0


def cmd_foreign_files(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    exclude = validate_task_id(args.exclude_task) if args.exclude_task else None
    paths: set[str] = set()
    for manifest in load_all_manifests(git_common_dir, main_repo):
        if exclude and manifest["task"] == exclude:
            continue
        for entry in manifest["files"]:
            paths.add(entry["path"])
    for rel_path in sorted(paths):
        print(rel_path)
    return 0


def cmd_init(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    task = validate_task_id(args.task)
    base_branch = args.base.strip()
    branch_name = args.branch.strip() if args.branch else f"feature/{task}"

    with registry_lock(git_common_dir, operation=f"init:{task}"):
        mpath = manifest_path(git_common_dir, task)
        if mpath.exists():
            raise ParallelWorkError(
                f"Задача '{task}' уже зарегистрирована ({mpath}). "
                f"Посмотрите состояние командой status или удалите старый манифест через cleanup."
            )

        wt_path = (
            Path(args.worktree).resolve()
            if args.worktree
            else (main_repo.parent / f"wt-{task}").resolve()
        )
        if wt_path == main_repo:
            raise ParallelWorkError("Worktree параллельной задачи не может совпадать с основным каталогом.")
        if wt_path.exists():
            raise ParallelWorkError(f"Каталог worktree уже существует: {wt_path}")

        if args.from_ref:
            base_ref = args.from_ref.strip()
            if not ref_exists(main_repo, base_ref):
                raise ParallelWorkError(f"Стартовая ревизия '{base_ref}' не найдена в git.")
        elif ref_exists(main_repo, f"origin/{base_branch}"):
            base_ref = f"origin/{base_branch}"
        elif ref_exists(main_repo, base_branch):
            base_ref = base_branch
        else:
            raise ParallelWorkError(
                f"Не найдена базовая ветка '{base_branch}' (ни локально, ни origin/{base_branch})."
            )

        divergence_note = ""
        if ref_exists(main_repo, f"refs/heads/{branch_name}"):
            rev_proc = run_git(
                main_repo,
                "rev-list",
                "--left-right",
                "--count",
                f"{base_ref}...refs/heads/{branch_name}",
                check=False,
            )
            if rev_proc.returncode == 0:
                parts = rev_proc.stdout.strip().split()
                if len(parts) == 2:
                    behind, ahead = parts
                    divergence_note = f" (ahead {ahead}, behind {behind} относительно {base_ref})"
            run_git(main_repo, "worktree", "add", str(wt_path), branch_name)
            start_desc = f"существующая ветка {branch_name}{divergence_note}"
        else:
            run_git(main_repo, "worktree", "add", "--no-track", "-b", branch_name, str(wt_path), base_ref)
            start_desc = f"новая ветка {branch_name} от {base_ref}"

        data = {
            "version": MANIFEST_VERSION,
            "task": task,
            "mode": args.mode,
            "branch": branch_name,
            "base_branch": base_branch,
            "main_repo": str(main_repo),
            "worktree": str(wt_path),
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
            "rolled_back_at": None,
            "final_commit": None,
            "files": [],
        }
        saved = save_manifest(git_common_dir, data)

    print(f"Создан worktree: {wt_path} ({start_desc})")
    print(f"Режим: {args.mode}")
    print(f"Манифест: {saved}")
    if args.mode == "isolated":
        print("Режим isolated: работайте целиком внутри worktree, основной каталог не трогайте.")
    else:
        print(
            "Режим edt: перед правкой регистрируйте файлы через 'track', "
            "переносите в worktree через 'sync', откатывайте только после мержа в "
            f"{base_branch} через 'rollback'."
        )
    return 0


def cmd_check(
    args: argparse.Namespace,
    cwd: Path,
    main_repo: Path,
    git_common_dir: Path,
) -> int:
    task = validate_task_id(args.task)
    mpath = manifest_path(git_common_dir, task)
    manifest = load_manifest(git_common_dir, task, main_repo) if mpath.is_file() else None
    base_branch = args.base or (manifest["base_branch"] if manifest else None)
    if not base_branch:
        raise ParallelWorkError(
            "Укажите --base <ветка-разработки> (или сначала инициализируйте задачу через init)."
        )

    own_entries = manifest["files"] if manifest else []
    own_exact = {e["path"] for e in own_entries}

    if args.paths:
        cmap = build_canonical_map(main_repo, git_common_dir)
        target_paths = [normalize_rel_path(p, main_repo, cwd, cmap) for p in args.paths]
    else:
        target_paths = sorted(e["path"] for e in own_entries)

    if not target_paths:
        status_map = get_status_paths(main_repo)
        branch_paths = get_branch_commit_paths(main_repo, base_branch)
        other_files: dict[str, list[str]] = {}
        for other in load_all_manifests(git_common_dir, main_repo):
            if other["task"] == task:
                continue
            for entry in other["files"]:
                other_files.setdefault(entry["path"], []).append(other["task"])
        summary = {
            "task": task,
            "base_branch": base_branch,
            "main_branch": current_branch(main_repo),
            "uncommitted_main": sorted(status_map.keys()),
            "main_branch_commits": branch_paths,
            "other_manifests": other_files,
        }
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(
                f"Обзор занятых путей для задачи {task} "
                f"(основная ветка: {summary['main_branch']}, база: {base_branch}):"
            )
            print(f"  Незакоммиченных в основном каталоге: {len(summary['uncommitted_main'])}")
            for p in summary["uncommitted_main"]:
                print(f"    [{status_map[p]}] {p}")
            print(
                f"  Изменено в коммитах {summary['main_branch']} относительно {base_branch}: "
                f"{len(branch_paths)}"
            )
            for p in branch_paths:
                print(f"    {p}")
            if other_files:
                print(f"  В других параллельных манифестах: {len(other_files)}")
                for p, owners in sorted(other_files.items()):
                    print(f"    ({', '.join(owners)}) {p}")
        return 0

    conflicts = collect_conflicts(
        main_repo=main_repo,
        git_common_dir=git_common_dir,
        task=task,
        base_branch=base_branch,
        target_paths=target_paths,
        own_exact=own_exact,
    )
    if args.json:
        print(json.dumps({"task": task, "paths": target_paths, "conflicts": conflicts}, ensure_ascii=False, indent=2))
    elif has_any_conflicts(conflicts):
        print_conflicts(conflicts)
    else:
        print(f"Пересечений не найдено ({len(target_paths)} путей).")
    return 1 if has_any_conflicts(conflicts) else 0


def cmd_track(
    args: argparse.Namespace,
    cwd: Path,
    main_repo: Path,
    git_common_dir: Path,
) -> int:
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"track:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        if manifest["mode"] == "isolated":
            raise ParallelWorkError(
                f"Задача '{task}' создана в режиме isolated - основной каталог для неё не используется."
            )
        if manifest.get("rolled_back_at"):
            raise ParallelWorkError(
                f"Задача '{task}' уже откачена ({manifest['rolled_back_at']}). "
                "Создайте новую задачу или выполните cleanup."
            )

        cmap = build_canonical_map(main_repo, git_common_dir)
        rel_paths = [normalize_rel_path(p, main_repo, cwd, cmap) for p in args.paths]
        existing_exact = {e["path"]: e for e in manifest["files"]}

        conflicts = collect_conflicts(
            main_repo=main_repo,
            git_common_dir=git_common_dir,
            task=task,
            base_branch=manifest["base_branch"],
            target_paths=rel_paths,
            own_exact=set(existing_exact.keys()),
        )
        if has_any_conflicts(conflicts) and not args.force:
            print_conflicts(conflicts)
            print(
                "Регистрация остановлена. Обсудите пересечение с разработчиком "
                "или повторите с --force после согласования."
            )
            return 1

        added_now: list[tuple[str, str]] = []
        for rel_path in rel_paths:
            if rel_path in existing_exact:
                continue
            base_blob = git_blob_id_at_ref(main_repo, "HEAD", rel_path)
            entry = {
                "path": rel_path,
                "originally_in_head": base_blob is not None,
                "base_head_blob": base_blob,
                "last_synced_blob": None,
            }
            existing_exact[rel_path] = entry
            added_now.append((rel_path, effective_file_kind(main_repo, entry)))

        manifest["files"] = sorted(existing_exact.values(), key=lambda x: x["path"])
        save_manifest(git_common_dir, manifest)

    if added_now:
        print(f"Добавлено в манифест {task} ({len(added_now)}):")
        for rel_path, kind in added_now:
            print(f"  [{kind}] {rel_path}")
    else:
        print(f"Все указанные пути уже есть в манифесте {task}.")
    return 0


def cmd_untrack(
    args: argparse.Namespace,
    cwd: Path,
    main_repo: Path,
    git_common_dir: Path,
) -> int:
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"untrack:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        cmap = build_canonical_map(main_repo, git_common_dir)
        rel_paths = [normalize_rel_path(p, main_repo, cwd, cmap) for p in args.paths]
        existing_exact = {e["path"]: e for e in manifest["files"]}
        removed: list[str] = []
        for rel_path in rel_paths:
            if rel_path in existing_exact:
                removed.append(rel_path)
                del existing_exact[rel_path]
        manifest["files"] = sorted(existing_exact.values(), key=lambda x: x["path"])
        save_manifest(git_common_dir, manifest)

    if removed:
        print(f"Удалено из манифеста {task}: {', '.join(sorted(removed))}")
    else:
        print("Указанных путей в манифесте не было.")
    return 0


def cmd_sync(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"sync:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        if manifest["mode"] == "isolated":
            raise ParallelWorkError(
                f"Задача '{task}' в режиме isolated - перенос из основного каталога не требуется."
            )
        if manifest.get("rolled_back_at"):
            raise ParallelWorkError(
                f"Задача '{task}' уже откачена ({manifest['rolled_back_at']})."
            )

        wt_path = Path(manifest["worktree"]).resolve()
        assert_registered_worktree(main_repo, wt_path, expected_branch=manifest["branch"])

        entries = manifest["files"]
        if not entries:
            print(f"Манифест задачи {task} пуст - переносить нечего.")
            return 0

        own_exact = {e["path"] for e in entries}
        conflicts = collect_conflicts(
            main_repo=main_repo,
            git_common_dir=git_common_dir,
            task=task,
            base_branch=manifest["base_branch"],
            target_paths=[e["path"] for e in entries],
            own_exact=own_exact,
        )
        blocking = {
            "uncommitted_main": conflicts["uncommitted_main"],
            "main_branch_commits": conflicts["main_branch_commits"],
            "other_manifests": conflicts["other_manifests"],
            "shared_metadata": [] if args.allow_shared else conflicts["shared_metadata"],
        }
        if has_any_conflicts(blocking) and not args.force:
            print_conflicts(blocking)
            print(
                "Перенос остановлен. Для общих метаданных примените правило «пустышки» "
                "(или --allow-shared после согласования); для остальных пересечений обсудите с разработчиком."
            )
            return 1

        # Фаза 1: проверка ВСЕХ файлов без изменения диска.
        wt_staged_folded = {fold_path(p) for p in get_staged_paths(wt_path)}
        sync_issues: list[str] = []
        plan: list[dict[str, Any]] = []

        for entry in entries:
            rel_path = entry["path"]
            assert_no_symlinks_under(main_repo, rel_path, allow_missing=True)
            assert_no_symlinks_under(wt_path, rel_path, allow_missing=True)

            src_blob = worktree_file_blob_id(main_repo, rel_path)
            wt_disk_blob = worktree_file_blob_id(wt_path, rel_path)
            wt_head_blob = git_blob_id_at_ref(wt_path, "HEAD", rel_path)
            current_main_head_blob = git_blob_id_at_ref(main_repo, "HEAD", rel_path)
            base_head_blob = entry["base_head_blob"]
            last_synced = entry["last_synced_blob"]
            refreshed_base_blob = base_head_blob

            if not args.force:
                if fold_path(rel_path) in wt_staged_folded:
                    wt_idx_blob = staged_blob_id(wt_path, rel_path)
                    expected_idx = (
                        current_main_head_blob
                        if last_synced is None
                        else (None if last_synced == DELETED_SENTINEL else last_synced)
                    )
                    if not states_equal(wt_idx_blob, expected_idx):
                        sync_issues.append(
                            f"{rel_path}: в индексе worktree есть незафиксированные изменения (не из последнего sync)"
                        )
                        continue

                if last_synced is None:
                    if states_equal(wt_head_blob, current_main_head_blob):
                        refreshed_base_blob = current_main_head_blob
                    elif not states_equal(wt_head_blob, base_head_blob):
                        sync_issues.append(
                            f"{rel_path}: версия в HEAD worktree отличается от базы основного каталога "
                            "(основная ветка отстала от ветки разработки или файл уже изменён в worktree)"
                        )
                        continue
                    if not states_equal(wt_disk_blob, wt_head_blob):
                        sync_issues.append(
                            f"{rel_path}: в worktree есть независимые незакоммиченные правки (содержимое или права)"
                        )
                        continue
                else:
                    expected_wt = None if last_synced == DELETED_SENTINEL else last_synced
                    if not states_equal(wt_disk_blob, expected_wt):
                        sync_issues.append(
                            f"{rel_path}: файл в worktree был изменён независимо после последнего sync (содержимое или права)"
                        )
                        continue

            if src_blob is not None:
                action = "unchanged" if states_equal(src_blob, wt_disk_blob) else "copy"
            else:
                action = "delete" if wt_disk_blob is not None else "unchanged"

            plan.append({
                "entry": entry,
                "path": rel_path,
                "action": action,
                "src_blob": src_blob,
                "wt_disk_blob": wt_disk_blob,
                "refreshed_base_blob": refreshed_base_blob,
            })

        if sync_issues:
            print("Перенос остановлен - обнаружены независимые изменения или расхождение баз в worktree:")
            for issue in sync_issues:
                print(f"  ! {issue}")
            print(
                "Сверьте изменения в worktree и основной ветке (при отставании подтяните ветку разработки "
                "в основной каталог), либо повторите с --force после согласования."
            )
            return 1

        # Фаза 2: применение переноса с повторной проверкой прямо перед записью/удалением (Б1),
        # сохранением прав файла (Б13) и сохранением подтверждённого прогресса при прерывании.
        copied: list[str] = []
        deleted: list[str] = []
        unchanged: list[str] = []
        manifest_dirty = False

        try:
            for step in plan:
                rel_path = step["path"]
                action = step["action"]
                expected_src = step["src_blob"]
                expected_wt = step["wt_disk_blob"]
                entry = step["entry"]
                src_file = main_repo / rel_path
                dst_file = wt_path / rel_path

                if not args.dry_run and action in ("copy", "delete"):
                    now_src = worktree_file_blob_id(main_repo, rel_path)
                    now_wt = worktree_file_blob_id(wt_path, rel_path)
                    if now_src != expected_src or now_wt != expected_wt:
                        raise ParallelWorkError(
                            f"Файл '{rel_path}' изменился во время переноса sync. Повторите команду.",
                            exit_code=1,
                        )

                if action == "copy":
                    if not args.dry_run:
                        src_mode = src_file.stat().st_mode
                        atomic_write_bytes(dst_file, src_file.read_bytes(), mode=src_mode)
                        entry["base_head_blob"] = step["refreshed_base_blob"]
                        entry["originally_in_head"] = step["refreshed_base_blob"] is not None
                        entry["last_synced_blob"] = expected_src
                        manifest_dirty = True
                    copied.append(rel_path)
                elif action == "delete":
                    if not args.dry_run:
                        dst_file.unlink()
                        prune_empty_parents(dst_file, wt_path)
                        entry["base_head_blob"] = step["refreshed_base_blob"]
                        entry["originally_in_head"] = step["refreshed_base_blob"] is not None
                        entry["last_synced_blob"] = DELETED_SENTINEL
                        manifest_dirty = True
                    deleted.append(rel_path)
                else:
                    if not args.dry_run:
                        entry["base_head_blob"] = step["refreshed_base_blob"]
                        entry["originally_in_head"] = step["refreshed_base_blob"] is not None
                        entry["last_synced_blob"] = (
                            expected_src if expected_src is not None else DELETED_SENTINEL
                        )
                        manifest_dirty = True
                    unchanged.append(rel_path)
        finally:
            if not args.dry_run and manifest_dirty:
                save_manifest(git_common_dir, manifest)

    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}Синхронизация {task} -> {wt_path}:")
    print(f"  Скопировано: {len(copied)}")
    for p in copied:
        print(f"    + {p}")
    if deleted:
        print(f"  Удалено в worktree: {len(deleted)}")
        for p in deleted:
            print(f"    - {p}")
    print(f"  Без изменений: {len(unchanged)}")
    return 0


def cmd_record_commit(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    """Фиксирует финальный SHA ветки задачи в манифесте (для восстановления после удаления ветки)."""
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"record-commit:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        branch_name = manifest["branch"]
        if not ref_exists(main_repo, f"refs/heads/{branch_name}"):
            raise ParallelWorkError(
                f"Локальная ветка '{branch_name}' не найдена - невозможно зафиксировать финальный коммит.",
                exit_code=1,
            )
        sha = resolve_commit_sha(main_repo, f"refs/heads/{branch_name}")
        manifest["final_commit"] = sha
        save_manifest(git_common_dir, manifest)
    print(f"Зафиксирован финальный коммит задачи {task} ({branch_name}): {sha}")
    return 0


def cmd_rollback(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"rollback:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        if manifest.get("rolled_back_at") and not args.force:
            print(
                f"Откат для задачи {task} уже выполнен ({manifest['rolled_back_at']}). "
                "Повторное действие не требуется."
            )
            return 0

        target_ref = args.target or manifest["base_branch"]
        target_sha = resolve_commit_sha(main_repo, target_ref)
        branch_name = manifest["branch"]

        proof_sha: str | None = None
        if not args.force:
            # Б6: при существующей ветке всегда проверяется её фактическая вершина;
            # при удалённой - только заранее сохранённый final_commit задачи.
            if ref_exists(main_repo, f"refs/heads/{branch_name}"):
                branch_sha = resolve_commit_sha(main_repo, f"refs/heads/{branch_name}")
                if args.commit:
                    given_sha = resolve_commit_sha(main_repo, args.commit)
                    if given_sha != branch_sha:
                        raise ParallelWorkError(
                            f"Переданный --commit {given_sha[:10]} не совпадает с вершиной ветки "
                            f"'{branch_name}' ({branch_sha[:10]}).",
                            exit_code=1,
                        )
                proof_sha = branch_sha
            elif manifest.get("final_commit"):
                saved_sha = resolve_commit_sha(main_repo, manifest["final_commit"])
                if args.commit:
                    given_sha = resolve_commit_sha(main_repo, args.commit)
                    if given_sha != saved_sha:
                        raise ParallelWorkError(
                            f"Переданный --commit {given_sha[:10]} не совпадает с сохранённым "
                            f"финальным коммитом задачи ({saved_sha[:10]}).",
                            exit_code=1,
                        )
                proof_sha = saved_sha
            else:
                raise ParallelWorkError(
                    f"Ветка '{branch_name}' уже удалена, а финальный коммит задачи не зафиксирован "
                    "(выполняйте rollback до удаления ветки или фиксируйте SHA через record-commit). "
                    "Для отката без доказательства слияния используйте --force после проверки владельца.",
                    exit_code=1,
                )

            anc = run_git(
                main_repo, "merge-base", "--is-ancestor", proof_sha, target_sha, check=False
            )
            if anc.returncode != 0:
                raise ParallelWorkError(
                    f"Коммит задачи {proof_sha[:10]} ('{branch_name}') не входит в '{target_ref}'. "
                    f"Сначала слейте задачу в '{target_ref}' (или передайте --force при отмене задачи).",
                    exit_code=1,
                )

            wt_path = Path(manifest["worktree"]).resolve()
            if wt_path.is_dir():
                wt_status_folded = {fold_path(p): p for p in get_status_paths(wt_path)}
                dirty_in_wt = [
                    wt_status_folded[fold_path(e["path"])]
                    for e in manifest["files"]
                    if fold_path(e["path"]) in wt_status_folded
                ]
                if dirty_in_wt:
                    print("Откат остановлен - в worktree задачи есть незакоммиченные изменения:")
                    for p in sorted(dirty_in_wt):
                        print(f"  ! {p}")
                    print("Закоммитьте их и влейте в целевую ветку до отката.")
                    return 1

        entries = manifest["files"]
        if not entries:
            print(f"Манифест {task} пуст - откатывать нечего.")
            return 0

        # Защита индекса основного каталога (Б5).
        main_staged_folded = {fold_path(p): p for p in get_staged_paths(main_repo)}
        staged_conflicts = [
            main_staged_folded[fold_path(e["path"])]
            for e in entries
            if fold_path(e["path"]) in main_staged_folded
        ]
        if staged_conflicts and not args.force:
            print("Откат остановлен - файлы манифеста находятся в индексе (git add) основного каталога:")
            for p in sorted(staged_conflicts):
                print(f"  ! {p}")
            print("Снимите их из индекса (git restore --staged) и повторите откат.")
            return 1

        expected_disk_blobs: dict[str, str | None] = {}
        mismatches: list[str] = []
        for entry in entries:
            rel_path = entry["path"]
            if entry.get("rolled_back") and not args.force:
                continue
            disk_blob = worktree_file_blob_id(main_repo, rel_path)
            expected_disk_blobs[rel_path] = disk_blob
            if args.force:
                continue
            target_blob = git_blob_id_at_ref(main_repo, target_sha, rel_path)
            if not states_equal(disk_blob, target_blob):
                if disk_blob is not None and target_blob is None:
                    mismatches.append(f"{rel_path}: файл есть в основном каталоге, но отсутствует в {target_ref}")
                elif disk_blob is None and target_blob is not None:
                    mismatches.append(f"{rel_path}: файл удалён в основном каталоге, но существует в {target_ref}")
                else:
                    mismatches.append(f"{rel_path}: содержимое или права в основном каталоге отличаются от {target_ref}")

        if mismatches:
            print("Откат остановлен - найдены расхождения основного каталога с целевой веткой:")
            for line in mismatches:
                print(f"  ! {line}")
            print(
                "Перенесите недостающие правки в worktree и влейте их в целевую ветку, "
                "либо повторите с --force после подтверждения разработчика."
            )
            return 1

        restored: list[str] = []
        removed: list[str] = []
        skipped: list[str] = []
        main_head_sha = resolve_commit_sha(main_repo, "HEAD")
        manifest_dirty = False

        try:
            for entry in entries:
                rel_path = entry["path"]
                if entry.get("rolled_back") and not args.force:
                    skipped.append(f"{rel_path} (уже откачен ранее)")
                    continue

                current_disk_blob = worktree_file_blob_id(main_repo, rel_path)
                if not states_equal(current_disk_blob, expected_disk_blobs[rel_path]):
                    raise ParallelWorkError(
                        f"Файл '{rel_path}' изменился во время отката. "
                        "Убедитесь, что EDT и соседние сессии не пишут в этот файл, и повторите.",
                        exit_code=1,
                    )

                in_current_head = git_blob_id_at_ref(main_repo, "HEAD", rel_path) is not None
                disk_file = main_repo / rel_path

                if not entry["originally_in_head"]:
                    if in_current_head:
                        skipped.append(f"{rel_path} (уже в текущем HEAD)")
                    elif disk_file.exists():
                        if not args.dry_run:
                            disk_file.unlink()
                            prune_empty_parents(disk_file, main_repo)
                        removed.append(rel_path)
                    else:
                        skipped.append(rel_path)
                else:
                    if in_current_head:
                        if not args.dry_run:
                            run_git(
                                main_repo,
                                "restore",
                                "--source=HEAD",
                                "--worktree",
                                "--",
                                rel_path,
                            )
                        restored.append(rel_path)
                    else:
                        skipped.append(rel_path)

                if not args.dry_run:
                    entry["rolled_back"] = True
                    manifest_dirty = True

            if not args.dry_run:
                manifest["rolled_back_at"] = utc_now_iso()
                manifest["rolled_back_target"] = target_ref
                manifest["rolled_back_main_head"] = main_head_sha
                if proof_sha is not None:
                    manifest["final_commit"] = proof_sha
                manifest_dirty = True
        finally:
            if not args.dry_run and manifest_dirty:
                save_manifest(git_common_dir, manifest)

    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}Откат файлов задачи {task} в основном каталоге {main_repo}:")
    if restored:
        print(f"  Восстановлено из HEAD ({len(restored)}):")
        for p in restored:
            print(f"    <- {p}")
    if removed:
        print(f"  Удалено новых файлов ({len(removed)}):")
        for p in removed:
            print(f"    x  {p}")
    if skipped:
        print(f"  Пропущено ({len(skipped)}):")
        for p in skipped:
            print(f"    =  {p}")

    if not args.dry_run:
        print("\nСледующие шаги:")
        print(
            f"  1. В основном каталоге подтяните {target_ref} в ветку {current_branch(main_repo)}: "
            f"git merge {target_ref}"
        )
        print("  2. Выполните revalidate_objects в EDT по затронутым объектам.")
        print(
            f"  3. Удалите worktree и манифест: "
            f"python3 tools/parallel-work/parallel-work.py cleanup {task} --remove-worktree"
        )
        print(f"  4. Удалите локальную ветку задачи: git branch -d {branch_name}")
    return 0


def cmd_cleanup(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    task = validate_task_id(args.task)
    with registry_lock(git_common_dir, operation=f"cleanup:{task}"):
        manifest = load_manifest(git_common_dir, task, main_repo)
        entries = manifest["files"]

        if entries and not args.force and not manifest.get("rolled_back_at"):
            status_folded = {fold_path(p): (p, st) for p, st in get_status_paths(main_repo).items()}
            leftovers = [
                status_folded[fold_path(e["path"])]
                for e in entries
                if fold_path(e["path"]) in status_folded
            ]
            if leftovers:
                print("Очистка остановлена - в основном каталоге остались незакоммиченные файлы из манифеста:")
                for p, st in sorted(leftovers):
                    print(f"  [{st}] {p}")
                print("Сначала выполните rollback (или передайте --force после подтверждения разработчика).")
                return 1

        wt_path = Path(manifest["worktree"]).resolve()
        registered = {item["path"]: item["branch"] for item in list_worktrees(main_repo)}
        if args.remove_worktree and wt_path in registered:
            # Б4: проверяем, что в удаляемом worktree открыта именно ветка этой задачи!
            assert_registered_worktree(main_repo, wt_path, expected_branch=manifest["branch"])
            run_git(main_repo, "worktree", "remove", str(wt_path))
            print(f"Удалён worktree: {wt_path}")
        elif args.remove_worktree and wt_path.exists():
            raise ParallelWorkError(
                f"Каталог {wt_path} существует, но не зарегистрирован как worktree этого репозитория."
            )
        elif wt_path.exists():
            print(f"Worktree оставлен на диске: {wt_path} (для удаления передайте --remove-worktree)")

        mpath = manifest_path(git_common_dir, task)
        mpath.unlink()
        print(f"Удалён манифест: {mpath}")
    return 0


def cmd_lock(args: argparse.Namespace, main_repo: Path, git_common_dir: Path) -> int:
    del main_repo
    ldir = ib_lock_dir(git_common_dir)
    action = args.lock_action

    if action == "status":
        info_public = public_lock_info(read_ib_lock_info(git_common_dir))
        is_locked = info_public is not None
        if args.json:
            print(json.dumps({"locked": is_locked, "owner": info_public}, ensure_ascii=False, indent=2))
            return 1 if is_locked else 0
        if not is_locked:
            print("Блокировка ИБ свободна.")
            return 0
        if info_public.get("corrupted"):
            print(f"Блокировка ИБ занята (повреждена: {info_public.get('error', '?')}).")
            return 1
        print(
            f"Блокировка ИБ занята: задача={info_public.get('task', '?')}, "
            f"операция={info_public.get('operation', '?')}, "
            f"сессия={info_public.get('session', '?')}, с={info_public.get('started_at', '?')}"
        )
        return 1

    with registry_lock(git_common_dir, operation=f"lock:{action}"):
        if action == "acquire":
            task = validate_task_id(args.task) if args.task else "main"
            operation = args.operation or "update_database/tests"
            session = current_session_label(args.session)
            state_dir(git_common_dir).mkdir(parents=True, exist_ok=True)
            try:
                os.mkdir(ldir)
            except FileExistsError:
                info_public = public_lock_info(read_ib_lock_info(git_common_dir)) or {}
                if args.json:
                    print(json.dumps({"acquired": False, "owner": info_public}, ensure_ascii=False, indent=2))
                else:
                    print(
                        f"Блокировка ИБ уже занята задачей {info_public.get('task', '?')} "
                        f"({info_public.get('operation', '?')}, сессия {info_public.get('session', '?')}, "
                        f"с {info_public.get('started_at', '?')})."
                    )
                return 1

            token = uuid.uuid4().hex
            owner_data = {
                "token": token,
                "task": task,
                "operation": operation,
                "session": session,
                "pid": os.getpid(),
                "started_at": utc_now_iso(),
            }
            atomic_write_bytes(
                ldir / "owner.json",
                (json.dumps(owner_data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                mode=0o600,
            )
            if args.json:
                print(json.dumps({"acquired": True, **owner_data}, ensure_ascii=False, indent=2))
            else:
                print(f"Блокировка ИБ получена: задача={task}, операция={operation}")
                print(f"Токен: {token}")
            return 0

        if action == "release":
            if not ldir.exists():
                print("Блокировка ИБ уже свободна.")
                return 0
            info = read_ib_lock_info(git_common_dir) or {}
            holder_task = info.get("task")
            holder_token = info.get("token")

            if not args.force:
                if not args.token:
                    print(
                        "Снятие блокировки отклонено: укажите --token <токен>, полученный при acquire "
                        "(или --force для снятия осиротевшей блокировки после проверки процессов)."
                    )
                    return 1
                if holder_token != args.token:
                    print(
                        f"Снятие блокировки отклонено: неверный токен (блокировку держит задача '{holder_task or '?'}')."
                    )
                    return 1
                if args.task and holder_task and validate_task_id(args.task) != holder_task:
                    print(
                        f"Снятие блокировки отклонено: блокировку держит задача '{holder_task}', "
                        f"а не '{args.task}'."
                    )
                    return 1

            shutil.rmtree(ldir)
            print(f"Блокировка ИБ снята (была у задачи {holder_task or '?'}).")
            return 0

    raise ParallelWorkError(f"Неизвестное действие lock: {action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Координация параллельной работы через основной EDT-каталог и worktree задач."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Показать активные параллельные задачи, блокировку ИБ и статус дерева")
    p_status.add_argument("--json", action="store_true", help="Вывод в формате JSON")

    p_foreign = sub.add_parser("foreign-files", help="Вывести пути файлов, занятых активными параллельными задачами")
    p_foreign.add_argument("--exclude-task", help="Исключить из списка указанную задачу")

    p_init = sub.add_parser("init", help="Создать worktree рядом с репозиторием и зарегистрировать манифест задачи")
    p_init.add_argument("task", help="Идентификатор задачи (например, prj-42)")
    p_init.add_argument("--base", required=True, help="Имя основной ветки разработки (например, develop)")
    p_init.add_argument(
        "--mode",
        choices=("edt", "isolated"),
        default="edt",
        help="Режим: edt (правки в основном каталоге + коммиты в worktree) или isolated (всё в worktree)",
    )
    p_init.add_argument("--branch", help="Имя feature-ветки (по умолчанию feature/<task>)")
    p_init.add_argument("--worktree", help="Путь к worktree (по умолчанию ../wt-<task>)")
    p_init.add_argument("--from-ref", help="Стартовая ревизия (по умолчанию origin/<base>, иначе <base>)")

    p_check = sub.add_parser("check", help="Проверить пересечения путей с основным каталогом, веткой и другими задачами")
    p_check.add_argument("task", help="Идентификатор задачи")
    p_check.add_argument("paths", nargs="*", help="Пути для проверки (если пусто - файлы из манифеста или обзор)")
    p_check.add_argument("--base", help="Ветка разработки (по умолчанию из манифеста)")
    p_check.add_argument("--json", action="store_true", help="Вывод в формате JSON")

    p_track = sub.add_parser("track", help="Зарегистрировать файлы в манифесте задачи с проверкой пересечений")
    p_track.add_argument("task", help="Идентификатор задачи")
    p_track.add_argument("paths", nargs="+", help="Пути файлов относительно корня репозитория")
    p_track.add_argument("--force", action="store_true", help="Добавить несмотря на пересечение (только после согласования)")

    p_untrack = sub.add_parser("untrack", help="Убрать файлы из манифеста задачи")
    p_untrack.add_argument("task", help="Идентификатор задачи")
    p_untrack.add_argument("paths", nargs="+", help="Пути файлов")

    p_sync = sub.add_parser("sync", help="Перенести файлы из манифеста основного каталога в worktree задачи")
    p_sync.add_argument("task", help="Идентификатор задачи")
    p_sync.add_argument("--dry-run", action="store_true", help="Показать план без копирования")
    p_sync.add_argument("--allow-shared", action="store_true", help="Разрешить перенос общих .mdo после согласования")
    p_sync.add_argument("--force", action="store_true", help="Игнорировать пересечения и защиту worktree (после согласования)")

    p_record = sub.add_parser("record-commit", help="Зафиксировать текущий SHA ветки задачи в манифесте")
    p_record.add_argument("task", help="Идентификатор задачи")

    p_rollback = sub.add_parser(
        "rollback",
        help="Сверить файлы задачи с целевой веткой и откатить их в основном каталоге",
    )
    p_rollback.add_argument("task", help="Идентификатор задачи")
    p_rollback.add_argument("--target", help="Целевая ветка для сверки (по умолчанию base_branch из манифеста)")
    p_rollback.add_argument("--commit", help="SHA влитого коммита задачи (должен совпадать с веткой или сохранённым final_commit)")
    p_rollback.add_argument("--dry-run", action="store_true", help="Показать план без изменения файлов")
    p_rollback.add_argument("--force", action="store_true", help="Откатить без сверки с целевой веткой (например, при отмене задачи)")

    p_cleanup = sub.add_parser("cleanup", help="Удалить манифест задачи и (опционально) каталог worktree")
    p_cleanup.add_argument("task", help="Идентификатор задачи")
    p_cleanup.add_argument("--remove-worktree", action="store_true", help="Удалить каталог worktree штатным git worktree remove")
    p_cleanup.add_argument("--force", action="store_true", help="Удалить манифест даже при наличии незакоммиченных файлов")

    p_lock = sub.add_parser("lock", help="Атомарная блокировка общей рабочей ИБ (update_database / тесты)")
    p_lock.add_argument("lock_action", choices=("acquire", "release", "status"), help="Действие с блокировкой")
    p_lock.add_argument("--task", help="Идентификатор задачи-владельца блокировки")
    p_lock.add_argument("--operation", help="Описание операции (для acquire)")
    p_lock.add_argument("--session", help="Идентификатор сессии для диагностики (для acquire)")
    p_lock.add_argument("--token", help="Токен, полученный при acquire (обязателен для release без --force)")
    p_lock.add_argument("--force", action="store_true", help="Принудительно снять осиротевшую блокировку (для release)")
    p_lock.add_argument("--json", action="store_true", help="Вывод в формате JSON (для acquire и status)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cwd = Path.cwd().resolve()
    try:
        _, main_repo, git_common_dir = resolve_repo_context(cwd)
        if args.command == "status":
            return cmd_status(args, main_repo, git_common_dir)
        if args.command == "foreign-files":
            return cmd_foreign_files(args, main_repo, git_common_dir)
        if args.command == "init":
            return cmd_init(args, main_repo, git_common_dir)
        if args.command == "check":
            return cmd_check(args, cwd, main_repo, git_common_dir)
        if args.command == "track":
            return cmd_track(args, cwd, main_repo, git_common_dir)
        if args.command == "untrack":
            return cmd_untrack(args, cwd, main_repo, git_common_dir)
        if args.command == "sync":
            return cmd_sync(args, main_repo, git_common_dir)
        if args.command == "record-commit":
            return cmd_record_commit(args, main_repo, git_common_dir)
        if args.command == "rollback":
            return cmd_rollback(args, main_repo, git_common_dir)
        if args.command == "cleanup":
            return cmd_cleanup(args, main_repo, git_common_dir)
        if args.command == "lock":
            return cmd_lock(args, main_repo, git_common_dir)
        raise ParallelWorkError(f"Неизвестная команда: {args.command}")
    except ParallelWorkError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return exc.exit_code
    except OSError as exc:
        print(f"Ошибка файловой системы: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
