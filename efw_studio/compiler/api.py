"""编译核心公共 DTO 与诊断错误码（§17.2、§21）。

本模块只定义不可变数据结构与常量，不含图语义、不含 I/O，也不导入项目写盘、
RPC、subprocess 或前端代码。诊断 DTO 与 RPC JSON 共用同一份字段定义。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Mapping

COMPILER_VERSION = "0.1.0"
RUNTIME_ABI = "efw-blueprint/2"
MODEL_VERSION = 2
IR_VERSION = 1

# §21.2 编译诊断目录
EFW0100 = "EFW0100"  # 模型版本不支持
EFW0101 = "EFW0101"  # schema 字段/范围/必填错误
EFW0102 = "EFW0102"  # 未知执行字段
EFW0103 = "EFW0103"  # ID、观测名或继承定义冲突
EFW0200 = "EFW0200"  # 未知组件/基类或非法覆盖
EFW0210 = "EFW0210"  # 绑定必填或函数定义缺失
EFW0211 = "EFW0211"  # 参数/返回/context 类型不匹配
EFW0212 = "EFW0212"  # 源码解析/条件编译不确定
EFW0300 = "EFW0300"  # 端点缺失、方向或 channel 错误
EFW0301 = "EFW0301"  # data/record 类型不匹配
EFW0302 = "EFW0302"  # 重复连线或非法 fan-in/out
EFW0303 = "EFW0303"  # 必需输入缺失/激活不可达
EFW0310 = "EFW0310"  # 跨层级/跨模块直接连接
EFW0311 = "EFW0311"  # topic 路由、引用或载荷不一致
EFW0320 = "EFW0320"  # 即时依赖环
EFW0321 = "EFW0321"  # 状态组/迁移/优先级非法
EFW0322 = "EFW0322"  # task 所有权、周期或执行计划冲突
EFW0330 = "EFW0330"  # 运行时预算/截止期违规
EFW0340 = "EFW0340"  # 节点、读取模式、通道或目标能力未实现
EFW0500 = "EFW0500"  # 目标资源门禁或容量约束

# §21.3 应用层错误（不是业务诊断）
INDEX_NOT_READY = "INDEX_NOT_READY"
STALE_GENERATED = "STALE_GENERATED"
TRANSACTION_PENDING = "TRANSACTION_PENDING"
TOO_LARGE = "TOO_LARGE"

DiagnosticLevel = Literal["error", "warn", "info"]
DiagnosticPhase = Literal["schema", "resolve", "validate", "schedule", "generate", "runtime"]
BindingPhase = Literal["init", "run", "stop"]


@dataclass(frozen=True)
class SourceFile:
    """项目相对 POSIX 路径 + 原始字节摘要 + 解码后的内容。"""

    path: str
    sha256: str
    content: str


@dataclass(frozen=True)
class CompileOptions:
    """check/compile 共用选项；首版 optimize_slots=true 报 EFW0340。"""

    optimize_slots: bool = False

    def as_dict(self) -> dict[str, object]:
        return {"optimize_slots": self.optimize_slots}


@dataclass(frozen=True)
class BuildInputs:
    """生成构建入口所需的、与机器无关的项目信息。"""

    project_name: str
    platform_kind: str
    backend: str
    configuration: str
    tick_ms: int
    user_sources: tuple[str, ...] = ()
    include_roots: tuple[str, ...] = ()
    defines: tuple[tuple[str, str], ...] = ()
    has_user_main: bool = False
    target_id: str = ""
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectSnapshot:
    """单次检查/生成使用的不可变输入（§17.2）。

    ``source_index``/``profile``/``build_context``/``registry`` 是 §17.3 的
    结构化契约，由各自子系统提供；编译器只读取，不回写共享缓存。
    """

    model: Mapping[str, object]
    model_revision: str
    sources: tuple[SourceFile, ...] = ()
    source_index: object | None = None
    profile: object | None = None
    target_profile: object | None = None
    target_resources: object | None = None
    build_context: object | None = None
    runtime_source_hash: str = ""
    registry: object | None = None
    registry_diagnostics: tuple[Diagnostic, ...] = ()
    source_map: object | None = None
    build_inputs: BuildInputs | None = None


@dataclass(frozen=True)
class DiagnosticLocation:
    file: str
    json_pointer: str | None = None
    node_id: str | None = None
    link_id: str | None = None
    port: str | None = None
    line: int | None = None
    col: int | None = None


@dataclass(frozen=True)
class RelatedDiagnostic:
    message: str
    location: DiagnosticLocation


@dataclass(frozen=True)
class Diagnostic:
    """统一诊断 DTO（§21.1）。

    ``id`` 由 ``code + 稳定 subject + 原因键``组成，不含中文文案与数组下标，
    因此数组重排不会改变错误身份。``fixes`` 首版留空。
    """

    code: str
    level: DiagnosticLevel
    phase: DiagnosticPhase
    message: str
    hint: str
    location: DiagnosticLocation
    subject: str = ""
    reason: str = ""
    related: tuple[RelatedDiagnostic, ...] = field(default_factory=tuple)
    fixes: tuple[object, ...] = field(default_factory=tuple)

    @property
    def id(self) -> str:
        parts = [self.code, self.subject or "-", self.reason or "-"]
        return ":".join(parts)

    @property
    def sort_key(self) -> tuple[str, str, str, str]:
        return (self.location.file, self.location.json_pointer or "", self.code, self.id)


def sort_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return sorted(diagnostics, key=lambda item: item.sort_key)


def has_error(diagnostics: tuple[Diagnostic, ...]) -> bool:
    return any(item.level == "error" for item in diagnostics)


@dataclass(frozen=True)
class Artifact:
    name: str
    content: str
    sha256: str


@dataclass(frozen=True)
class ResolveResult:
    diagnostics: tuple[Diagnostic, ...]
    graph: object | None


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    diagnostics: tuple[Diagnostic, ...]
    graph: object | None = None
    plan: Mapping[str, object] | None = None
    semantic_hash: str | None = None
    input_fingerprint: str | None = None
    request_hash: str | None = None


@dataclass(frozen=True)
class CompileResult:
    ok: bool
    diagnostics: tuple[Diagnostic, ...]
    plan: Mapping[str, object] | None = None
    artifacts: tuple[Artifact, ...] = ()
    lock: Mapping[str, object] | None = None
    input_fingerprint: str | None = None
