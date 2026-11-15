"""C 签名提供者：pycparser AST → FunctionFact（供 ProjectSnapshot 装配）。

只有无条件编译、解析成功的翻译单元才标记为 verified；含 #if/#ifdef 或解析
失败时不伪造证明，confidence 保持 discovery，由编译器按 EFW0212 拒绝生成。
"""
from __future__ import annotations

import re

from efw_studio.c_parser import scan_source
from efw_studio.source.snapshot import FunctionFact

_CONDITIONAL = re.compile(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b", re.M)


def collect_facts(files: tuple[object, ...]) -> tuple[FunctionFact, ...]:
    facts: list[FunctionFact] = []
    for source in files:
        content = getattr(source, "content", "")
        path = getattr(source, "path", "")
        scanned = scan_source(content)
        if not isinstance(scanned, dict):
            continue
        confidence = "discovery" if _CONDITIONAL.search(content) else "verified"
        for item in scanned.get("decls", ()):
            facts.append(_fact(item, path, confidence, definition=False))
        for item in scanned.get("defs", ()):
            facts.append(_fact(item, path, confidence, definition=True))
    return tuple(sorted(facts, key=lambda item: (item.path, item.line, item.name)))


def _fact(item: dict, path: str, confidence: str, *, definition: bool) -> FunctionFact:
    return FunctionFact(
        name=str(item["name"]),
        path=path,
        line=int(item.get("line", 1)),
        return_type=str(item.get("ret", "void")),
        params=tuple(str(param) for param in item.get("params", ())),
        confidence=confidence,
        definition=definition,
    )
