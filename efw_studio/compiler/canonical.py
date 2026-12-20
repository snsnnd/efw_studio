"""规范化摘要：RFC 8785 JCS + 语义规范化 + input_fingerprint（§17.5、§23.8）。

三个摘要的边界：
- ``request_hash``：直接对请求模型做 JCS，不重排数组，用于让 UI 丢弃过期结果。
- ``semantic_hash``：先做语义规范化（schema 默认值、ID 集合排序、剔除 extensions），
  再做 JCS；数组重排不改变它。
- ``input_fingerprint``：semantic_hash + 源码/注册表/profile/编译器/runtime 与选项。

禁止用 ``json.dumps(sort_keys=True)`` 的 float 格式冒充 JCS。
"""
from __future__ import annotations

import hashlib
from typing import Mapping

import rfc8785

from efw_studio.compiler.api import COMPILER_VERSION, CompileOptions, RUNTIME_ABI

MAX_SAFE_INTEGER = 2**53 - 1


class CanonicalError(ValueError):
    """输入无法按 JCS 规范化（非有限数、超安全整数、非法 JSON 值）。"""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_value(value: object, path: str) -> None:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise CanonicalError(f"{path or '/'}: 整数超出安全范围 ±(2^53-1)")
        return
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise CanonicalError(f"{path or '/'}: 数字必须 finite")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError(f"{path or '/'}: 对象键必须是字符串")
            _check_value(item, f"{path}/{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _check_value(item, f"{path}/{index}")
        return
    raise CanonicalError(f"{path or '/'}: 不支持的值类型 {type(value).__name__}")


def jcs(value: object) -> bytes:
    """RFC 8785 规范化字节；拒绝非有限数与不安全整数。"""
    _check_value(value, "")
    try:
        return rfc8785.dumps(value)
    except Exception as error:  # rfc8785 只抛 CanonicalizationError
        raise CanonicalError(f"JCS 规范化失败：{error}") from error


def digest(value: object) -> str:
    return sha256_hex(jcs(value))


def request_hash(model: object) -> str:
    """原始请求字节摘要：不做语义规范化，数组顺序参与摘要。"""
    return digest(model)


def _sort_by_key(items: object, key) -> object:
    if not isinstance(items, list):
        return items
    return sorted(items, key=key)


def _node_sort_key(entry: object) -> tuple:
    if isinstance(entry, Mapping):
        owner = entry.get("owner")
        if isinstance(owner, Mapping):
            return (str(owner.get("node", "")), str(owner.get("port", "")))
        return (str(entry.get("id", "")), "")
    return ("", "")


def normalize_model(model: Mapping[str, object]) -> dict[str, object]:
    """语义规范化：只做 schema 规定默认值、ID 集合排序与 extensions 剔除。

    不补推导端口、不删除非法字段、不改写类型；非法模型仍可计算出
    request_hash，但 semantic_hash 只有在规范化后仍然合法时才有意义。
    """
    normalized = {key: value for key, value in model.items() if key != "extensions"}
    components = []
    for component in model.get("components") or []:
        if isinstance(component, Mapping):
            # 显示名称只属于 Studio，不参与生成语义或输入指纹。
            entry = {key: value for key, value in component.items() if key != "label"}
            components.append(entry)
        else:
            components.append(component)
    normalized["components"] = _sort_by_key(components, lambda item: str(item.get("id", "")) if isinstance(item, Mapping) else "")
    links = []
    for link in model.get("links") or []:
        if not isinstance(link, Mapping):
            links.append(link)
            continue
        entry = dict(link)
        if entry.get("kind") == "connection" and entry.get("channel") == "data" and "read" not in entry:
            entry["read"] = "current"
        links.append(entry)
    normalized["links"] = _sort_by_key(links, lambda item: str(item.get("id", "")) if isinstance(item, Mapping) else "")
    if "slots" in model:
        normalized["slots"] = _sort_by_key(model.get("slots"), _node_sort_key)
    if "types" in model:
        normalized["types"] = _sort_by_key(model.get("types"), lambda item: str(item.get("id", "")) if isinstance(item, Mapping) else "")
    return normalized


def semantic_hash(model: Mapping[str, object]) -> str:
    return digest(normalize_model(model))


def sources_hash(sources: tuple[object, ...]) -> str:
    """源码快照摘要：只依赖项目相对路径与内容摘要，与读取顺序无关。"""
    entries = []
    for source in sources:
        path = getattr(source, "path", None)
        sha = getattr(source, "sha256", None)
        if not isinstance(path, str) or not isinstance(sha, str):
            raise CanonicalError("源码快照条目必须提供 path/sha256")
        entries.append({"path": path, "sha256": sha})
    entries.sort(key=lambda item: item["path"])
    return digest(entries)


def input_fingerprint(
    semantic: str,
    *,
    sources_sha256: str,
    registry_hash: str,
    profile_hash: str,
    runtime_source_hash: str,
    effective_build_hash: str,
    build_hash: str = "",
    options: CompileOptions | None = None,
    compiler_version: str = COMPILER_VERSION,
    runtime_abi: str = RUNTIME_ABI,
) -> str:
    """规范化编译输入摘要（§17.5）：不含模型原始 revision 与 layout。"""
    chosen = options or CompileOptions()
    return digest(
        {
            "semantic_hash": semantic,
            "sources_hash": sources_sha256,
            "registry_hash": registry_hash,
            "profile_hash": profile_hash,
            "runtime_source_hash": runtime_source_hash,
            "effective_build_hash": effective_build_hash,
            "build_hash": build_hash,
            "compiler_version": compiler_version,
            "runtime_abi": runtime_abi,
            "options": chosen.as_dict(),
        }
    )
