"""源码快照与索引事实（§17.3、§23.2）。

边界：
- 纯函数：只读文件、只计算摘要；不写缓存、不启动编译器/预处理进程。
- 事实与置信度分离：regex/fallback 记录只能是 discovery，只有 verified 可用于生成。
- 声明与定义、不同 TU 的矛盾签名、同名多定义都报 EFW0212，不"猜一个能用的"。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Literal, Mapping, Protocol

from efw_studio.compiler.api import (
    EFW0212,
    Diagnostic,
    DiagnosticLocation,
    RelatedDiagnostic,
    SourceFile,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import sha256_hex, sources_hash

MAX_FILE_BYTES = 1_048_576
SOURCE_FILE = "source"

Confidence = Literal["verified", "discovery", "ambiguous"]
CONFIDENCE_LEVELS = frozenset({"verified", "discovery", "ambiguous"})


@dataclass(frozen=True)
class FunctionFact:
    """单个 TU 观察到的事实；不判断端口与执行顺序。"""

    name: str
    path: str
    line: int
    return_type: str
    params: tuple[str, ...]
    confidence: Confidence = "discovery"
    definition: bool = True
    reason: str = ""

    @property
    def signature(self) -> tuple[str, tuple[str, ...]]:
        return (self.return_type, self.params)


@dataclass(frozen=True)
class FieldFact:
    """记录字段事实：只描述文本类型与标量映射，不判断组件语义。"""

    name: str
    type: str
    value_type: str


@dataclass(frozen=True)
class RecordFact:
    name: str
    kind: str
    path: str
    line: int
    fields: tuple[FieldFact, ...]
    confidence: Confidence = "discovery"

    @property
    def signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple((field.name, field.type, field.value_type) for field in self.fields)


@dataclass(frozen=True)
class TranslationUnitSpec:
    source: str
    compiler_id: str
    defines: tuple[tuple[str, str], ...] = ()
    include_roots: tuple[str, ...] = ()
    language: str = "c11"
    target_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceIndexRequest:
    files: tuple[SourceFile, ...]
    units: tuple[TranslationUnitSpec, ...]
    effective_build_hash: str


@dataclass(frozen=True)
class SourceIndexSnapshot:
    files: tuple[SourceFile, ...]
    effective_build_hash: str
    functions: tuple[FunctionFact, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    records: tuple[RecordFact, ...] = ()
    _index: Mapping[str, FunctionFact] = field(default_factory=dict, repr=False, compare=False)
    _definitions: Mapping[str, FunctionFact] = field(default_factory=dict, repr=False, compare=False)
    _records: Mapping[str, RecordFact] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        index: dict[str, FunctionFact] = {}
        definitions: dict[str, FunctionFact] = {}
        for fact in self.functions:
            if fact.confidence != "verified":
                continue
            current = index.get(fact.name)
            if current is None or (fact.definition and not current.definition):
                index[fact.name] = fact
            if fact.definition:
                definitions.setdefault(fact.name, fact)
        object.__setattr__(self, "_index", index)
        object.__setattr__(self, "_definitions", definitions)
        records: dict[str, RecordFact] = {}
        for record in self.records:
            if record.confidence == "verified":
                records.setdefault(record.name, record)
        object.__setattr__(self, "_records", records)

    @property
    def digest(self) -> str:
        return sources_hash(self.files)

    def find(self, name: str) -> FunctionFact | None:
        """只返回 verified 事实；discovery/ambiguous 仅供 UI 展示候选。"""
        return self._index.get(name)

    def find_definition(self, name: str) -> FunctionFact | None:
        """只返回 verified 且有定义的函数事实；绑定/钩子不能用声明代替实现。"""
        return self._definitions.get(name)

    def candidates(self, name: str) -> tuple[FunctionFact, ...]:
        return tuple(sorted((fact for fact in self.functions if fact.name == name), key=lambda item: (item.path, item.line)))

    def find_record(self, name: str) -> RecordFact | None:
        """只返回 verified 记录；字段事实不足时由 resolve 拒绝 context.initial。"""
        return self._records.get(name)


class SourceIndexProvider(Protocol):
    def index(self, request: SourceIndexRequest) -> SourceIndexSnapshot: ...


def _diagnostic(message: str, hint: str, reason: str, path: str, subject: str, line: int | None = None) -> Diagnostic:
    return Diagnostic(
        code=EFW0212,
        level="error",
        phase="resolve",
        message=message,
        hint=hint,
        location=DiagnosticLocation(file=f"{SOURCE_FILE}/{path}", json_pointer=None, line=line),
        subject=subject,
        reason=reason,
    )


def read_source_files(
    root: Path, paths: Iterable[str]
) -> tuple[tuple[SourceFile, ...], tuple[Diagnostic, ...]]:
    """读取显式列出的源码文件；不递归扫描目录，不跟随逃出根目录的路径。"""
    files: list[SourceFile] = []
    diagnostics: list[Diagnostic] = []
    base = root.resolve()
    for relative in sorted(set(paths)):
        if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
            diagnostics.append(
                _diagnostic(f"非法源码路径：{relative}", "只接受项目内相对 POSIX 路径", "path-invalid", relative or "-", f"source:{relative or '-'}")
            )
            continue
        target = (base / relative).resolve()
        if base not in target.parents and target != base:
            diagnostics.append(
                _diagnostic(f"源码路径越界：{relative}", "源码必须位于项目目录内", "path-outside-project", relative, f"source:{relative}")
            )
            continue
        if not target.is_file():
            diagnostics.append(
                _diagnostic(f"源码文件不存在：{relative}", "修正 scan_roots/source_dir 或补齐文件", "source-missing", relative, f"source:{relative}")
            )
            continue
        data = target.read_bytes()
        if len(data) > MAX_FILE_BYTES:
            diagnostics.append(
                _diagnostic(f"源码文件过大：{relative}", "拆分文件；单文件上限 1 MiB", "source-too-large", relative, f"source:{relative}")
            )
            continue
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            diagnostics.append(
                _diagnostic(f"源码不是 UTF-8：{relative}", "统一源码编码后重新索引", "source-not-utf8", relative, f"source:{relative}")
            )
            continue
        # 摘要仍按原始字节计算；解析与展示统一为 LF，避免 Windows CRLF 让 AST 解析失败。
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        files.append(SourceFile(path=relative, sha256=sha256_hex(data), content=content))
    return tuple(files), tuple(sort_diagnostics(diagnostics))


def build_index(
    files: tuple[SourceFile, ...],
    facts: Iterable[FunctionFact],
    effective_build_hash: str,
    records: Iterable[RecordFact] = (),
) -> SourceIndexSnapshot:
    """把事实合并成不可变索引快照；矛盾签名、重复定义与字段矛盾报 EFW0212。"""
    file_paths = {item.path for item in files}
    diagnostics: list[Diagnostic] = []
    grouped: dict[str, list[FunctionFact]] = {}
    for fact in facts:
        if fact.path not in file_paths:
            diagnostics.append(
                _diagnostic(
                    f"函数 {fact.name} 的来源不在快照中：{fact.path}",
                    "索引事实必须来自本次读取的 sources",
                    "fact-source-missing",
                    fact.path,
                    f"function:{fact.name}",
                    fact.line,
                )
            )
            continue
        if fact.confidence not in CONFIDENCE_LEVELS:
            diagnostics.append(
                _diagnostic(
                    f"未知置信度：{fact.confidence}",
                    "只接受 verified/discovery/ambiguous",
                    "unknown-confidence",
                    fact.path,
                    f"function:{fact.name}",
                    fact.line,
                )
            )
            continue
        grouped.setdefault(fact.name, []).append(fact)

    blocked: set[str] = set()
    record_groups: dict[str, list[RecordFact]] = {}
    for record in records:
        if record.path not in file_paths:
            diagnostics.append(
                _diagnostic(
                    f"记录 {record.name} 的来源不在快照中：{record.path}",
                    "索引事实必须来自本次读取的 sources",
                    "record-source-missing",
                    record.path,
                    f"record:{record.name}",
                    record.line,
                )
            )
            continue
        record_groups.setdefault(record.name, []).append(record)

    blocked_records: set[str] = set()
    for name in sorted(record_groups):
        items = record_groups[name]
        signatures = {item.signature for item in items}
        if len(signatures) > 1:
            blocked_records.add(name)
            diagnostics.append(
                Diagnostic(
                    code=EFW0212,
                    level="error",
                    phase="resolve",
                    message=f"记录 {name} 的字段在不同头文件中矛盾",
                    hint="移除条件编译歧义或同名 struct；索引不接受任选一个定义",
                    location=DiagnosticLocation(
                        file=f"{SOURCE_FILE}/{items[0].path}",
                        line=items[0].line,
                    ),
                    subject=f"record:{name}",
                    reason="ambiguous-record",
                    related=tuple(_record_related(item) for item in items),
                )
            )
    for name in sorted(grouped):
        items = grouped[name]
        signatures = {item.signature for item in items}
        definitions = [item for item in items if item.definition]
        if len(signatures) > 1:
            blocked.add(name)
            diagnostics.append(
                Diagnostic(
                    code=EFW0212,
                    level="error",
                    phase="resolve",
                    message=f"函数 {name} 在不同 TU 中签名矛盾",
                    hint="移除条件编译歧义或同名 static；索引不接受任选一个签名",
                    location=DiagnosticLocation(
                        file=f"{SOURCE_FILE}/{items[0].path}",
                        line=items[0].line,
                    ),
                    subject=f"function:{name}",
                    reason="ambiguous-signature",
                    related=tuple(
                        _related(item) for item in items
                    ),
                )
            )
            continue
        if len(definitions) > 1:
            blocked.add(name)
            diagnostics.append(
                Diagnostic(
                    code=EFW0212,
                    level="error",
                    phase="resolve",
                    message=f"函数 {name} 有多个定义",
                    hint="删除重复实现；声明与定义必须相容且唯一",
                    location=DiagnosticLocation(
                        file=f"{SOURCE_FILE}/{definitions[0].path}",
                        line=definitions[0].line,
                    ),
                    subject=f"function:{name}",
                    reason="duplicate-definition",
                    related=tuple(_related(item) for item in definitions[1:]),
                )
            )
    return SourceIndexSnapshot(
        files=files,
        effective_build_hash=effective_build_hash,
        functions=tuple(
            sorted(
                (
                    replace(fact, confidence="ambiguous") if fact.name in blocked else fact
                    for items in grouped.values()
                    for fact in items
                ),
                key=lambda item: (item.name, item.path, item.line),
            )
        ),
        diagnostics=tuple(sort_diagnostics(diagnostics)),
        records=tuple(
            sorted(
                (
                    replace(record, confidence="ambiguous") if record.name in blocked_records else record
                    for items in record_groups.values()
                    for record in items
                ),
                key=lambda item: (item.name, item.path, item.line),
            )
        ),
    )


def _record_related(record: RecordFact) -> RelatedDiagnostic:
    return RelatedDiagnostic(
        message=f"{record.path}:{record.line} {record.kind} {record.name}",
        location=DiagnosticLocation(file=f"{SOURCE_FILE}/{record.path}", line=record.line),
    )


def _related(fact: FunctionFact) -> RelatedDiagnostic:
    return RelatedDiagnostic(
        message=f"{fact.path}:{fact.line} {'定义' if fact.definition else '声明'} {fact.return_type}",
        location=DiagnosticLocation(file=f"{SOURCE_FILE}/{fact.path}", line=fact.line),
    )
