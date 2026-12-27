"""Локальная грамматика BSL. Сборка только явным запуском из виртуального окружения."""
import ctypes
from functools import cache
import hashlib
import io
from importlib.metadata import version
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

VERSION = "0.1.7"
ARCHIVE = "26b0fc6e3f76689d01096f6fa3eb1ac096c731c65db68ff6a812a3d6c3845ce1"
HOME = Path(sys.prefix) / ("bsl-audit-" + VERSION)
LIB = HOME / ("bsl.dll" if sys.platform == "win32" else "bsl.so")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(archive):
    if sys.prefix == sys.base_prefix:
        raise ValueError("Для сборки используйте отдельное окружение venv")
    content = archive.read_bytes()
    if hashlib.sha256(content).hexdigest() != ARCHIVE:
        raise ValueError("Не совпадает SHA-256 архива tree-sitter-bsl")
    # Не исполняем setup.py и не извлекаем архив целиком.
    HOME.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as tmp, tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as src:
        base = Path(tmp)
        for name in ("parser.c", "tree_sitter/parser.h"):
            target = base / name
            target.parent.mkdir(exist_ok=True)
            data = src.extractfile(f"tree-sitter-bsl-{VERSION}/grammars/bsl/src/{name}")
            target.write_bytes(data.read())
        if sys.platform == "win32":
            cmd = ["cl", "/LD", "/std:c11", "/utf-8", "/I.", "parser.c", "/Fe:" + LIB.name]
        else:
            flag = "-dynamiclib" if sys.platform == "darwin" else "-shared"
            cmd = ["cc", "-std=c11", flag, "-fPIC", "-I.", "parser.c", "-o", LIB.name]
        subprocess.run(cmd, check=True, cwd=base)
        (base / LIB.name).replace(LIB)
        (HOME / "LICENSE").write_bytes(src.extractfile(f"tree-sitter-bsl-{VERSION}/LICENSE").read())
        (HOME / "sha256").write_text(sha(LIB), encoding="ascii")


@cache
def _language():
    import tree_sitter
    if version("tree-sitter") != "0.27.0":
        raise ValueError("Установите tree-sitter из requirements.txt")
    if not LIB.is_file() or sha(LIB) != (HOME / "sha256").read_text(encoding="ascii"):
        raise ValueError("Соберите грамматику в текущем venv по docs/bsl-audit.md")
    lib = ctypes.CDLL(str(LIB))
    lib.tree_sitter_bsl.restype = ctypes.c_void_p
    lib.tree_sitter_bsl.argtypes = []
    capsule = ctypes.pythonapi.PyCapsule_New
    capsule.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    capsule.restype = ctypes.py_object
    # Язык ссылается на статические таблицы библиотеки до завершения процесса.
    return lib, tree_sitter.Language(capsule(lib.tree_sitter_bsl(), b"tree_sitter.Language", None))


def make_parser():
    from tree_sitter import Parser
    return Parser(_language()[1])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Укажите путь к архиву исходников tree-sitter-bsl v0.1.7")
    build(Path(sys.argv[1]))
    if make_parser().parse(b"Procedure Example()\nEndProcedure").root_node.has_error:
        sys.exit("Ошибка контрольного разбора")
    print("Грамматика BSL", VERSION, "готова")
