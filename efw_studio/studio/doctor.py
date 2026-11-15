"""环境检查：定位 Python、工具链、EFW 库与工程状态。"""

from __future__ import annotations

import sys
from pathlib import Path

from . import builder
from .catalog import Catalog, find_efw_root
from .errors import StudioError
from .model import PROJECT_NAME

MIN_PYTHON = (3, 9)


def run(project_root: Path | None = None) -> dict:
    """返回 {"ok": bool, "checks": [...]}；required 为假的项目不影响结论。"""
    root = Path(project_root or Path.cwd())
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, hint: str | None = None, required: bool = True) -> None:
        item = {"name": name, "ok": bool(ok), "detail": detail, "required": required}
        if hint:
            item["hint"] = hint
        checks.append(item)

    version = sys.version_info
    add(
        "python",
        version >= MIN_PYTHON,
        f"{version.major}.{version.minor}.{version.micro}",
        f"需要 Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+",
    )

    cmake = builder.find_tool("cmake")
    add("cmake", bool(cmake), cmake or "未找到", "安装 CMake 3.16+ 并加入 PATH")

    compiler = builder.find_compiler()
    add("compiler", bool(compiler), compiler or "未找到", "安装 GCC 或 Clang 并加入 PATH")

    target_compiler = builder.find_target_compiler()
    add(
        "target",
        bool(target_compiler),
        target_compiler or "未找到（仅 arm-none-eabi 目标构建需要）",
        "安装 ARM GNU Toolchain 并加入 PATH",
        required=False,
    )

    try:
        efw_root = find_efw_root(root)
        add("efw", True, str(efw_root))
        try:
            catalog = Catalog.load(efw_root)
            add("catalog", True, f"{len(catalog.entries)} 个组件，schema={catalog.data.get('schema')}")
        except StudioError as exc:
            add("catalog", False, exc.message, exc.hint)
    except StudioError as exc:
        add("efw", False, exc.message, exc.hint)

    project_file = root / PROJECT_NAME
    add(
        "project",
        project_file.is_file(),
        project_file.name if project_file.is_file() else "未创建（efw new ...）",
        required=False,
    )

    ok = all(item["ok"] for item in checks if item["required"])
    return {"ok": ok, "checks": checks}
