"""标识符规则与符号派生。"""

from __future__ import annotations

import re

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
C_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
C_KEYWORDS = {
    "auto", "break", "case", "char", "const", "continue", "default", "do", "double",
    "else", "enum", "extern", "float", "for", "goto", "if", "inline", "int", "long",
    "register", "restrict", "return", "short", "signed", "sizeof", "static", "struct",
    "switch", "typedef", "union", "unsigned", "void", "volatile", "while",
}


def is_valid_id(value: str) -> bool:
    return bool(ID_RE.match(value)) and value not in C_KEYWORDS


def is_valid_type_id(value: str) -> bool:
    return bool(TYPE_RE.match(value))


def is_valid_c_identifier(value: str) -> bool:
    """C 标识符：字母或下划线开头，允许大写；关键字不算。"""
    return bool(C_NAME_RE.match(value)) and value not in C_KEYWORDS


def symbol_for(component_id: str, suffix: str | None = None) -> str:
    """把组件实例 id 转成 C 符号，可附加后缀。"""
    symbol = component_id
    if suffix:
        symbol = f"{component_id}_{suffix}"
    if symbol in C_KEYWORDS:
        symbol = f"efw_{symbol}"
    return symbol


def macro_symbol(value: str) -> str:
    """把配置键转成宏名体（不含 EFW_ 前缀）。"""
    return re.sub(r"[^A-Za-z0-9_]", "_", value).upper()
