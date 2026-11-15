"""错误码、异常与 JSON Pointer 工具。"""

from __future__ import annotations

# 退出码
EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_ENV = 3
EXIT_INTERNAL = 4

# 结构层
SCHEMA_INVALID = "SCHEMA_INVALID"
SCHEMA_VERSION = "SCHEMA_VERSION"
BAD_ID = "BAD_ID"
DUPLICATE_ID = "DUPLICATE_ID"

# 引用层
UNKNOWN_COMPONENT = "UNKNOWN_COMPONENT"
UNKNOWN_IO = "UNKNOWN_IO"
IO_REQUIRED = "IO_REQUIRED"
TOO_MANY_EXTRA = "TOO_MANY_EXTRA"
KIND_REJECTED = "KIND_REJECTED"

# 语义层
UNKNOWN_PARAM = "UNKNOWN_PARAM"
SCOPE_MISMATCH = "SCOPE_MISMATCH"
PARAM_TYPE = "PARAM_TYPE"
PARAM_RANGE = "PARAM_RANGE"
MODULE_DISABLED = "MODULE_DISABLED"
CAPACITY_EXCEEDED = "CAPACITY_EXCEEDED"
TARGET_UNSUPPORTED = "TARGET_UNSUPPORTED"
SOURCE_MISSING = "SOURCE_MISSING"
IMPL_NAME_INVALID = "IMPL_NAME_INVALID"
IMPL_NAME_DUPLICATE = "IMPL_NAME_DUPLICATE"
PATH_INVALID = "PATH_INVALID"
PATH_DUPLICATE = "PATH_DUPLICATE"
RESOURCE_CONFLICT = "RESOURCE_CONFLICT"

# 生成层
GENERATED_MODIFIED = "GENERATED_MODIFIED"
USER_REGION_BROKEN = "USER_REGION_BROKEN"
USER_REGION_DROPPED = "USER_REGION_DROPPED"
BUILD_FAILED = "BUILD_FAILED"

# Keil 集成层
KEIL_PROJECT_MISSING = "KEIL_PROJECT_MISSING"
KEIL_PROJECT_INVALID = "KEIL_PROJECT_INVALID"
KEIL_TARGET_MISSING = "KEIL_TARGET_MISSING"
KEIL_UNSUPPORTED = "KEIL_UNSUPPORTED"

# 环境层
TOOLING = "TOOLING"
LIB_NOT_FOUND = "LIB_NOT_FOUND"

# 提示层
PARAM_IS_DEFAULT = "PARAM_IS_DEFAULT"
UNUSED_COMPONENT = "UNUSED_COMPONENT"
GENERATED_EXTRA_FILE = "GENERATED_EXTRA_FILE"
HARDWARE_UNMAPPED = "HARDWARE_UNMAPPED"
HARDWARE_DRIFT = "HARDWARE_DRIFT"

# CLI 自身
BAD_USAGE = "BAD_USAGE"
INTERNAL = "INTERNAL"


def pointer(*parts) -> str:
    """把路径片段拼成 JSON Pointer。"""
    if not parts:
        return ""
    escaped = []
    for part in parts:
        text = str(part).replace("~", "~0").replace("/", "~1")
        escaped.append(text)
    return "/" + "/".join(escaped)


def issue(code: str, path: str | None, message: str, hint: str | None = None) -> dict:
    """构造一条错误/警告记录。"""
    item = {"code": code, "message": message}
    if path is not None:
        item["path"] = path
    if hint is not None:
        item["hint"] = hint
    return item


def sort_issues(items: list[dict]) -> list[dict]:
    """按 path 字典序排序，无 path 的排最后；同 path 按 code。"""
    return sorted(items, key=lambda item: (item.get("path") is None, item.get("path", ""), item.get("code", "")))


ENV_ISSUES = frozenset({SCHEMA_VERSION})


def exit_code_for(issues: list[dict]) -> int:
    """校验问题里混有环境类错误时，整批按环境错误返回。"""
    return EXIT_ENV if any(item.get("code") in ENV_ISSUES for item in issues) else EXIT_FAIL


class StudioError(Exception):
    """可预期的业务错误，携带错误码、JSON Pointer 与修复建议。"""

    def __init__(
        self,
        code: str,
        message: str,
        path: str | None = None,
        hint: str | None = None,
        exit_code: int = EXIT_FAIL,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.hint = hint
        self.exit_code = exit_code

    def as_issue(self) -> dict:
        return issue(self.code, self.path, self.message, self.hint)


class ValidationFailed(StudioError):
    """校验未通过：携带全部问题，供 CLI 一次输出。"""

    def __init__(self, issues: list[dict], exit_code: int | None = None):
        first = issues[0]
        super().__init__(
            first.get("code", INTERNAL),
            first.get("message", "校验未通过"),
            first.get("path"),
            first.get("hint"),
            exit_code_for(issues) if exit_code is None else exit_code,
        )
        self.issues = issues
