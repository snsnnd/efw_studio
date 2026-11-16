#!/usr/bin/env python3
"""把 efw/catalog/components/ 下的单条组件源文件聚合为 components.json。

用法（在仓库根目录执行）：
    python tools/build_catalog.py           # 重新生成聚合文件
    python tools/build_catalog.py --check   # 只校验聚合文件是否最新

约束：
- 源文件路径固定为 efw/catalog/components/<kind>/<id>.json，一条组件一个文件。
- 文件名必须等于组件 id，父目录名必须等于组件 kind，id 全项目唯一。
- components.json 是生成物，入库但不要手改；schema 与 efw_version 来自 manifest.json。
- 输出按组件 id 排序，保证数组重排不会改变聚合结果。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "efw" / "catalog"
SOURCES = CATALOG / "components"
MANIFEST = CATALOG / "manifest.json"
OUTPUT = CATALOG / "components.json"
ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


class CatalogError(Exception):
    pass


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest() -> dict:
    if not MANIFEST.is_file():
        raise CatalogError(f"缺少 {MANIFEST.relative_to(REPO)}")
    manifest = _read_json(MANIFEST)
    if not isinstance(manifest, dict):
        raise CatalogError("manifest.json 顶层必须是对象")
    if not isinstance(manifest.get("schema"), int) or isinstance(manifest.get("schema"), bool):
        raise CatalogError("manifest.schema 必须是整数")
    version = manifest.get("efw_version")
    if not isinstance(version, str) or not version:
        raise CatalogError("manifest.efw_version 必须是非空字符串")
    return manifest


def load_entries() -> list[dict]:
    if not SOURCES.is_dir():
        raise CatalogError(f"缺少源目录 {SOURCES.relative_to(REPO)}")
    entries: list[dict] = []
    seen: dict[str, Path] = {}
    for path in sorted(SOURCES.rglob("*.json")):
        relative = path.relative_to(REPO).as_posix()
        data = _read_json(path)
        if not isinstance(data, dict):
            raise CatalogError(f"{relative} 顶层必须是组件对象")
        identifier = data.get("id")
        kind = data.get("kind")
        if not isinstance(identifier, str) or not ID_RE.match(identifier):
            raise CatalogError(f"{relative} 的 id 不合法：{identifier!r}")
        if not isinstance(kind, str) or not kind:
            raise CatalogError(f"{relative} 缺少 kind")
        if path.stem != identifier:
            raise CatalogError(f"{relative} 的文件名必须等于组件 id {identifier}")
        if path.parent.name != kind:
            raise CatalogError(f"{relative} 的目录必须等于组件 kind {kind}")
        if identifier in seen:
            raise CatalogError(
                f"组件 id {identifier} 重复：{seen[identifier].relative_to(REPO)} 与 {relative}"
            )
        seen[identifier] = path
        entries.append(data)
    return sorted(entries, key=lambda item: item["id"])


def render() -> str:
    manifest = load_manifest()
    payload = {
        "schema": manifest["schema"],
        "efw_version": manifest["efw_version"],
        "components": load_entries(),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="聚合 efw/catalog/components.json")
    parser.add_argument("--check", action="store_true", help="只校验聚合文件是否与源文件一致")
    args = parser.parse_args(argv)

    try:
        content = render()
    except CatalogError as error:
        print(f"catalog 源文件无效：{error}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as error:
        print(f"catalog 源文件不是合法 JSON：{error}", file=sys.stderr)
        return 2

    count = len(json.loads(content)["components"])
    if args.check:
        try:
            current = OUTPUT.read_text(encoding="utf-8")
        except OSError:
            print(f"缺少聚合文件 {OUTPUT.relative_to(REPO)}", file=sys.stderr)
            return 1
        if _normalize(current) != _normalize(content):
            print(
                "catalog 聚合文件已过期，请运行 python tools/build_catalog.py",
                file=sys.stderr,
            )
            return 1
        print(f"[catalog] {count} 个组件与源文件一致")
        return 0

    OUTPUT.write_text(content, encoding="utf-8", newline="\n")
    print(f"[catalog] 已生成 {OUTPUT.relative_to(REPO)}（{count} 个组件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
