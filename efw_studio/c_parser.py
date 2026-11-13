"""Small C source index built on pycparser.

This module extracts declarations and explicit component-context field access.
It deliberately does not infer EFW component semantics from arbitrary C code;
the registry and explicit model metadata remain authoritative.
"""
from __future__ import annotations

import re
import shlex
from typing import Any

from pycparser import c_ast, c_generator, c_parser


_VALUE_TYPES = {
    "bool": "bool", "_Bool": "bool", "char": "i8", "signed char": "i8", "int8_t": "i8",
    "unsigned char": "u8", "uint8_t": "u8", "short": "i16", "short int": "i16",
    "int16_t": "i16", "unsigned short": "u16", "unsigned short int": "u16", "uint16_t": "u16",
    "int": "i32", "signed int": "i32", "int32_t": "i32", "unsigned int": "u32", "uint32_t": "u32",
    "float": "f32", "void": "void",
}
_QUALIFIERS = {"const", "volatile", "restrict"}
_SCALAR_NAMES = set(_VALUE_TYPES) | {"signed", "unsigned", "short", "long", "double"}


def _normalise_type(value: str) -> str:
    return re.sub(r"\s*\*\s*", "*", re.sub(r"\s+", " ", value.strip()))


def _value_type(value: str) -> str:
    normalized = _normalise_type(value).removeprefix("const ").removeprefix("volatile ")
    if normalized in _VALUE_TYPES:
        return _VALUE_TYPES[normalized]
    if normalized.startswith("struct ") and "*" not in normalized and normalized[7:].strip():
        return f"struct:{normalized[7:].strip()}"
    return "unknown"


def _without_directives(source: str) -> str:
    """Blank preprocessor directives while preserving source line numbers."""
    lines = source.splitlines(keepends=True)
    output: list[str] = []
    continuation = False
    for line in lines:
        directive = continuation or re.match(r"^[ \t]*#", line) is not None
        if directive:
            output.append("".join("\n" if char == "\n" else "\r" if char == "\r" else " " for char in line))
            continuation = line.rstrip("\r\n").endswith("\\")
        else:
            output.append(line)
            continuation = False
    return re.sub(
        r"/\*.*?\*/|//[^\n]*",
        lambda match: "".join("\n" if char == "\n" else " " for char in match.group(0)),
        "".join(output),
        flags=re.S,
    )


def _annotation_values(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        return values
    for token in tokens:
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            values[key] = value
    return values


def _efw_annotations(source: str, signatures: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Parse strict @efw.* comments and attach each block to the next function."""
    blocks: list[tuple[int, int, dict[str, str], list[dict[str, str]], bool]] = []
    for match in re.finditer(r"/\*(.*?)\*/", source, flags=re.S):
        function: dict[str, str] = {}
        properties: list[dict[str, str]] = []
        exposed = False
        for raw in match.group(1).splitlines():
            line = raw.strip().lstrip("*").strip()
            if not line.startswith("@efw."):
                continue
            directive, _, rest = line.partition(" ")
            if directive == "@efw.function":
                exposed = True
                function.update(_annotation_values(rest))
            elif directive == "@efw.property":
                values = _annotation_values(rest)
                if values.get("name"):
                    properties.append(values)
        if function or properties:
            start_line = source.count("\n", 0, match.start()) + 1
            end_line = source.count("\n", 0, match.end()) + 1
            blocks.append((start_line, end_line, function, properties, exposed))

    result: dict[str, dict[str, Any]] = {}
    for start_line, end_line, function, properties, exposed in blocks:
        candidates = [item for item in signatures if int(item.get("line", 0)) > end_line]
        if not candidates:
            continue
        target = min(candidates, key=lambda item: int(item.get("line", 0)))
        result[str(target["name"])] = {
            "function": function,
            "properties": properties,
            "exposed": exposed,
            "line": start_line,
        }
    return result


def _type_text(generator: Any, node: Any) -> str:
    return _normalise_type(generator.visit(node))


def _context_record_name(type_node: Any) -> str | None:
    """Recognize a pointer to a named record/typedef used as component context."""
    if not isinstance(type_node, c_ast.PtrDecl):
        return None
    target = type_node.type
    if not isinstance(target, c_ast.TypeDecl):
        return None
    if isinstance(target.type, (c_ast.Struct, c_ast.Union)):
        return target.type.name
    if not isinstance(target.type, c_ast.IdentifierType):
        return None
    names = [name for name in target.type.names if name not in _QUALIFIERS]
    if not names or all(name in _SCALAR_NAMES for name in names):
        return None
    return " ".join(names)


def _function_signature(generator: Any, decl: Any, kind: str, line: int | None) -> dict[str, Any] | None:
    if not isinstance(decl.type, c_ast.FuncDecl):
        return None
    function = decl.type
    ret = _type_text(generator, function.type)
    params: list[str] = []
    param_specs: list[dict[str, Any]] = []
    variadic = False
    raw_params = function.args.params if function.args else []
    if len(raw_params) == 1 and isinstance(raw_params[0], c_ast.Typename) and _type_text(generator, raw_params[0].type) == "void":
        raw_params = []
    for index, param in enumerate(raw_params):
        if isinstance(param, c_ast.EllipsisParam):
            variadic = True
            continue
        param_type = _type_text(generator, param.type)
        name = getattr(param, "name", None) or f"arg{index}"
        params.append(param_type)
        context_type = _context_record_name(param.type)
        spec: dict[str, Any] = {"name": name, "type": param_type, "value_type": _value_type(param_type)}
        if context_type:
            spec["context"] = True
            spec["context_type"] = context_type
        param_specs.append(spec)
    return {
        "name": decl.name,
        "ret": ret,
        "value_type": _value_type(ret),
        "params": params,
        "param_specs": param_specs,
        "kind": kind,
        "line": line or 1,
        "variadic": variadic,
    }


class _RecordVisitor(c_ast.NodeVisitor):
    def __init__(self, generator: Any) -> None:
        self.generator = generator
        self.records: list[dict[str, Any]] = []
        self.seen: set[tuple[str, str]] = set()

    def _add(self, kind: str, name: str | None, fields: list[Any] | None, line: int | None) -> None:
        if not name or not fields:
            return
        key = (kind, name)
        if key in self.seen:
            return
        self.seen.add(key)
        result_fields: list[dict[str, str]] = []
        for field in fields:
            if not getattr(field, "name", None):
                continue
            field_type = _type_text(self.generator, field.type)
            result_fields.append({
                "name": field.name,
                "type": field_type,
                "value_type": _value_type(field_type),
            })
        if result_fields:
            self.records.append({"name": name, "kind": kind, "line": line or 1, "fields": result_fields})

    def visit_Struct(self, node: Any) -> None:
        self._add("struct", node.name, node.decls, getattr(node.coord, "line", None))
        self.generic_visit(node)

    def visit_Union(self, node: Any) -> None:
        self._add("union", node.name, node.decls, getattr(node.coord, "line", None))
        self.generic_visit(node)

    def visit_Typedef(self, node: Any) -> None:
        target = node.type
        while hasattr(target, "type") and not isinstance(target, (c_ast.Struct, c_ast.Union)):
            target = target.type
        if isinstance(target, c_ast.Struct):
            self._add("struct", node.name, target.decls, getattr(node.coord, "line", None))
        elif isinstance(target, c_ast.Union):
            self._add("union", node.name, target.decls, getattr(node.coord, "line", None))
        self.generic_visit(node)


class _ContextAccessVisitor(c_ast.NodeVisitor):
    def __init__(self, generator: Any, context_name: str, context_type: str, fields: dict[tuple[str, str], dict[str, str]]) -> None:
        self.generator = generator
        self.context_name = context_name
        self.context_type = context_type
        self.fields = fields
        self.accesses: dict[str, dict[str, Any]] = {}

    def _context_field(self, node: Any) -> str | None:
        if not isinstance(node, c_ast.StructRef) or not node.type == "->":
            return None
        if not isinstance(node.name, c_ast.ID) or node.name.name != self.context_name:
            return None
        if not isinstance(node.field, c_ast.ID):
            return None
        return node.field.name

    def _add(self, field: str, mode: str, node: Any) -> None:
        entry = self.accesses.get(field)
        field_info = self.fields.get((self.context_type, field), {})
        if entry is None:
            self.accesses[field] = {
                "name": field,
                "type": field_info.get("type", "unknown"),
                "value_type": field_info.get("value_type", "unknown"),
                "mode": mode,
                "line": getattr(getattr(node, "coord", None), "line", 1),
            }
            return
        if entry["mode"] != mode:
            entry["mode"] = "read_write"

    def visit_Assignment(self, node: Any) -> None:
        field = self._context_field(node.lvalue)
        if field:
            self._add(field, "write" if node.op == "=" else "read_write", node.lvalue)
            self.visit(node.rvalue)
            return
        self.generic_visit(node)

    def visit_UnaryOp(self, node: Any) -> None:
        field = self._context_field(node.expr)
        if field and node.op in {"p++", "p--", "++", "--"}:
            self._add(field, "read_write", node.expr)
            return
        self.generic_visit(node)

    def visit_StructRef(self, node: Any) -> None:
        field = self._context_field(node)
        if field:
            self._add(field, "read", node)
        self.generic_visit(node)


def _record_fields(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, str]]:
    return {
        (record["name"], field["name"]): field
        for record in records
        for field in record["fields"]
    }


def _record_prelude(records: list[dict[str, Any]]) -> str:
    declarations = sorted({(record.get("kind", "struct"), record["name"]) for record in records if record.get("name")})
    standard_types = (
        "typedef signed char int8_t; typedef unsigned char uint8_t; "
        "typedef signed short int16_t; typedef unsigned short uint16_t; "
        "typedef signed int int32_t; typedef unsigned int uint32_t; "
        "typedef unsigned int size_t; typedef unsigned char bool;"
    )
    named_records = " ".join(f"typedef {kind} {name} {name};" for kind, name in declarations)
    return standard_types + (" " + named_records if named_records else "") + " "


def scan_source(source: str, known_records: list[dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]] | None:
    """Return AST declarations/accesses, or None outside the supported subset."""
    cleaned = _without_directives(source)
    try:
        ast = c_parser.CParser().parse(cleaned)
    except Exception:
        try:
            # Includes are blanked for the browser-safe parser. A one-line
            # forward-declaration prelude restores typedef names without
            # shifting the original source line numbers.
            ast = c_parser.CParser().parse(_record_prelude(known_records or []) + cleaned)
        except Exception:
            return None
    try:
        generator = c_generator.CGenerator()
        visitor = _RecordVisitor(generator)
        visitor.visit(ast)
        fields = _record_fields([*(known_records or []), *visitor.records])
        declarations: list[dict[str, Any]] = []
        definitions: list[dict[str, Any]] = []
        for node in ast.ext:
            if isinstance(node, c_ast.FuncDef):
                signature = _function_signature(generator, node.decl, "def", getattr(node.coord, "line", None))
                if signature:
                    signature["storage"] = list(node.decl.storage)
                    context = next((param for param in signature["param_specs"] if param.get("context")), None)
                    if context:
                        access_visitor = _ContextAccessVisitor(generator, context["name"], context["context_type"], fields)
                        access_visitor.visit(node.body)
                        signature["property_accesses"] = sorted(access_visitor.accesses.values(), key=lambda item: (item["line"], item["name"]))
                    definitions.append(signature)
            elif isinstance(node, c_ast.Decl):
                signature = _function_signature(generator, node, "decl", getattr(node.coord, "line", None))
                if signature:
                    signature["storage"] = list(node.storage)
                    declarations.append(signature)
        annotations = _efw_annotations(source, [*declarations, *definitions])
        for signature in [*declarations, *definitions]:
            metadata = annotations.get(str(signature["name"]))
            if metadata:
                signature["efw"] = metadata
        return {"decls": declarations, "defs": definitions, "types": visitor.records}
    except Exception:
        # Projects may use compiler extensions or generated headers that this
        # lightweight parser cannot represent. The caller keeps the old scanner.
        return None
