"""C 签名提供者：可信工具链优先，pycparser 逐文件降级。

只有编译器 ``-fsyntax-only -aux-info`` 成功时事实才是 verified；工具链缺失或
单个 TU 失败时退回 pycparser，并在索引中留下 warn，不伪造证明。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from efw_studio.c_parser import scan_source
from efw_studio.compiler.api import EFW0212, Diagnostic, DiagnosticLocation, sort_diagnostics
from efw_studio.source.snapshot import FunctionFact
from efw_studio.source.toolchain import BuildContext, Toolchain, index_header_unit, index_unit

_CONDITIONAL = re.compile(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b", re.M)
_SOURCE_FILE = "source"


def collect_facts(
    files: tuple[object, ...],
    context: BuildContext | None = None,
    project_root: Path | None = None,
    toolchain: Toolchain | None = None,
    *,
    timeout: float = 20.0,
) -> tuple[tuple[FunctionFact, ...], tuple[Diagnostic, ...]]:
    """收集函数事实；返回 ``(facts, warnings)``，不把工具链问题升级为 error。"""
    if context is None or project_root is None:
        return _legacy_all(files), ()

    tool = toolchain
    diagnostics: list[Diagnostic] = []
    if tool is None:
        diagnostics.append(_warning("缺少可用 C 工具链，源码索引降级为 discovery", "tooling-missing", "", ""))
        return _legacy_all(files), tuple(sort_diagnostics(diagnostics))

    paths = {str(getattr(source, "path", "")) for source in files}
    facts: list[FunctionFact] = []
    for source in files:
        path = str(getattr(source, "path", ""))
        if not path.endswith(".c"):
            continue
        result = index_unit(project_root, path, context, tool, known_paths=paths, timeout=timeout)
        if result.ok:
            facts.extend(result.facts)
            continue
        diagnostics.append(_warning(f"TU 无法用工具链索引：{path}", result.reason, path, result.detail))
        facts.extend(_legacy_facts(source))
    return _dedupe(facts), tuple(sort_diagnostics(diagnostics))


def collect_header_facts(
    headers: Iterable[tuple[str, str]],
    context: BuildContext | None = None,
    project_root: Path | None = None,
    toolchain: Toolchain | None = None,
    *,
    known_paths: Iterable[str] = (),
    timeout: float = 20.0,
) -> tuple[tuple[FunctionFact, ...], tuple[Diagnostic, ...]]:
    """索引模型引用的头文件，补足未被任何 TU 包含的 static inline 函数。"""
    if context is None or project_root is None or toolchain is None:
        return (), ()
    paths = set(known_paths)
    facts: list[FunctionFact] = []
    diagnostics: list[Diagnostic] = []
    for path, _content in headers:
        result = index_header_unit(
            project_root,
            path,
            context,
            toolchain,
            known_paths=paths,
            timeout=timeout,
        )
        if result.ok:
            facts.extend(result.facts)
            continue
        diagnostics.append(_warning(f"头文件无法用工具链索引：{path}", result.reason, path, result.detail))
    return _dedupe(facts), tuple(sort_diagnostics(diagnostics))


def _legacy_all(files: Iterable[object]) -> tuple[FunctionFact, ...]:
    facts: list[FunctionFact] = []
    for source in files:
        facts.extend(_legacy_facts(source))
    return _dedupe(facts)


def _legacy_facts(source: object) -> list[FunctionFact]:
    content = getattr(source, "content", "")
    path = getattr(source, "path", "")
    scanned = scan_source(content)
    if not isinstance(scanned, dict):
        return []
    confidence = "discovery" if _CONDITIONAL.search(content) else "verified"
    facts = [_fact(item, path, confidence, definition=False) for item in scanned.get("decls", ())]
    facts.extend(_fact(item, path, confidence, definition=True) for item in scanned.get("defs", ()))
    return facts


def _warning(message: str, reason: str, path: str, detail: str) -> Diagnostic:
    if detail:
        message = f"{message}（{detail}）"
    return Diagnostic(
        code=EFW0212,
        level="warn",
        phase="resolve",
        message=message,
        hint="补齐工具链/头文件后重新索引；未 verified 的函数不会生成",
        location=DiagnosticLocation(file=f"{_SOURCE_FILE}/{path}" if path else _SOURCE_FILE, json_pointer=None),
        subject=f"source:{path}" if path else "source",
        reason=reason,
    )


def _dedupe(facts: Iterable[FunctionFact]) -> tuple[FunctionFact, ...]:
    seen: dict[tuple, FunctionFact] = {}
    for fact in facts:
        key = (fact.name, fact.path, fact.line, fact.return_type, fact.params, fact.definition, fact.confidence)
        seen.setdefault(key, fact)
    return tuple(sorted(seen.values(), key=lambda item: (item.path, item.line, item.name)))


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
