"""组件目录读取、查找与默认值展开。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import errors as E
from .errors import StudioError

CATALOG_SCHEMA = 1
# catalog 只收可注册到运行时的对象；蓝图原语（logic.* / state.*）不在此列。
REJECTED_KINDS = {
    "state_machine": "状态机是蓝图原语，由 state region 生成 C，不注册进运行时表",
}
DEFAULT_DEFINE_RE = re.compile(
    r"^\s*#\s*define\s+(EFW_(?:ENABLE|MAX)_[A-Z0-9_]+)\s+([0-9]+)\s*$", re.M
)
COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def find_efw_root(start: Path | None = None) -> Path:
    """依次尝试：start/efw → start 的上级/efw → 仓库内 efw。"""
    base = (start or Path.cwd()).resolve()
    for candidate in (base / "efw", base.parent / "efw", repo_root() / "efw"):
        if (candidate / "catalog" / "components.json").is_file():
            return candidate
    raise StudioError(
        E.LIB_NOT_FOUND,
        "找不到 EFW 库（efw/catalog/components.json）",
        path=errors_pointer("efw", "path"),
        hint="确认在工程目录执行，或检查 efw.project.json 的 efw.path",
        exit_code=E.EXIT_ENV,
    )


def errors_pointer(*parts) -> str:
    from .errors import pointer

    return pointer(*parts)


class Catalog:
    def __init__(self, data: dict, efw_root: Path):
        self.data = data
        self.efw_root = efw_root
        self.entries = {entry["id"]: entry for entry in data.get("components", [])}
        self.version = str(data.get("efw_version", ""))

    @classmethod
    def load(cls, efw_root: Path | None = None) -> "Catalog":
        root = efw_root or find_efw_root()
        path = root / "catalog" / "components.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise StudioError(E.LIB_NOT_FOUND, f"组件目录不存在：{path}", exit_code=E.EXIT_ENV)
        except json.JSONDecodeError as exc:
            raise StudioError(E.SCHEMA_INVALID, f"组件目录无法解析：{exc}", path=str(path))
        schema = data.get("schema")
        if schema != CATALOG_SCHEMA:
            raise StudioError(
                E.SCHEMA_VERSION,
                f"组件目录 schema={schema}，当前只支持 {CATALOG_SCHEMA}",
                path=errors_pointer("schema"),
            )
        for index, entry in enumerate(data.get("components", [])):
            kind = entry.get("kind") if isinstance(entry, dict) else None
            if kind in REJECTED_KINDS:
                raise StudioError(
                    E.KIND_REJECTED,
                    f"catalog 不接受 kind={kind!r}（{entry.get('id')!r}）：{REJECTED_KINDS[kind]}",
                    path=errors_pointer("components", index, "kind"),
                    hint="逻辑能力归蓝图 IR，见 docs/contracts/studio-catalog-schema.md §5.7",
                )
        return cls(data, root)

    def get(self, type_id: str) -> dict:
        entry = self.entries.get(type_id)
        if entry is None:
            raise StudioError(
                E.UNKNOWN_COMPONENT,
                f"组件类型 {type_id} 不在 catalog 中",
                hint="efw catalog list",
            )
        return entry

    def has(self, type_id: str) -> bool:
        return type_id in self.entries

    def by_kind(self, kind: str | None = None) -> list[dict]:
        items = [entry for entry in self.entries.values() if kind is None or entry["kind"] == kind]
        return sorted(items, key=lambda entry: entry["id"])

    def types_of_kind(self, kind: str) -> list[str]:
        return [entry["id"] for entry in self.by_kind(kind)]

    @staticmethod
    def instance_defaults(entry: dict) -> dict:
        return {
            param["key"]: param["default"]
            for param in entry.get("params", [])
            if param.get("scope") == "instance"
        }

    @staticmethod
    def config_params(entry: dict) -> list[dict]:
        return [param for param in entry.get("params", []) if param.get("scope") == "config"]

    @staticmethod
    def instance_params(entry: dict) -> dict:
        return {
            param["key"]: param
            for param in entry.get("params", [])
            if param.get("scope") == "instance"
        }

    def config_defaults(self) -> dict[str, int]:
        """解析库 config.h 的默认宏值（只取 ENABLE/MAX 数字定义）。"""
        config_h = self.efw_root / "include" / "efw" / "core" / "config.h"
        if not config_h.is_file():
            raise StudioError(
                E.LIB_NOT_FOUND,
                f"EFW 配置头不存在：{config_h}",
                hint="检查 efw.path",
                exit_code=E.EXIT_ENV,
            )
        text = COMMENT_RE.sub("", config_h.read_text(encoding="utf-8"))
        defaults = {}
        for macro, value in DEFAULT_DEFINE_RE.findall(text):
            defaults[macro] = int(value)
        return defaults

    def catalog_hash_input(self) -> list[dict]:
        """参与生成哈希的 catalog 条目（去掉展示字段）。"""
        keep = ("id", "kind", "version", "requires", "io", "params", "emit")
        return [
            {key: entry.get(key) for key in keep}
            for entry in sorted(self.entries.values(), key=lambda entry: entry["id"])
        ]
