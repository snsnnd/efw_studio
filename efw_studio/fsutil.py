"""文件系统边界：安全路径、原子写入、内容摘要。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path


class ServiceError(Exception):
    """服务层错误：code 供前端分支，message 必须中文、可读、可行动。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def digest(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def revision_of(data: bytes | str) -> str:
    """文件修订号：内容 sha256 前 12 位。"""
    return digest(data)[:12]


def canonical_hash(value: object) -> str:
    """模型 hash：canonical JSON（键排序、紧凑）sha256 前 12 位。"""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return digest(text)[:12]


def json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def safe_path(root: Path, name: str) -> Path:
    """项目内相对路径 → 绝对路径。

    拒绝空路径、反斜杠、绝对路径、空段、`.`/`..`；逐段拒绝符号链接；
    resolve 后必须仍在项目根内（防符号链接逃逸）。
    """
    if not isinstance(name, str) or not name:
        raise ServiceError("BAD_PATH", "路径不能为空")
    if "\\" in name or ":" in name or name.startswith("/"):
        raise ServiceError("BAD_PATH", f"非法的项目内路径：{name}")
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ServiceError("BAD_PATH", f"路径必须位于项目内：{name}")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ServiceError("BAD_PATH", f"不接受符号链接：{name}")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ServiceError("BAD_PATH", f"路径越界：{name}")
    return current


def atomic_write(path: Path, content: str) -> None:
    """tempfile + os.replace：中断也不留半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".efw-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ServiceError("NOT_FOUND", f"文件不存在：{path.name}") from exc
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ServiceError("BAD_MODEL", f"JSON 无法解析：{path.name}") from exc
