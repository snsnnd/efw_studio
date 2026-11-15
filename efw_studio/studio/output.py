"""双呈现输出：默认面向人，--json 面向程序。"""

from __future__ import annotations

import json
import sys

from .errors import EXIT_OK, exit_code_for, sort_issues


def dumps(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


class Reporter:
    """统一 stdout/stderr 分工：结果进 stdout，进度与警告进 stderr。"""

    def __init__(self, json_mode: bool = False, out=None, err=None):
        self.json_mode = json_mode
        self.out = out or sys.stdout
        self.err = err or sys.stderr

    def _write(self, stream, text: str) -> None:
        stream.write(text if text.endswith("\n") else text + "\n")

    def ok(self, data, text=None, warnings=None) -> int:
        """成功：data 进 JSON，text 进人读输出。"""
        if self.json_mode:
            payload = {"ok": True, "data": data}
            if warnings:
                payload["warnings"] = sort_issues(list(warnings))
            self._write(self.out, dumps(payload))
            return EXIT_OK
        lines = text if isinstance(text, (list, tuple)) else [text]
        for line in lines:
            if line is None:
                continue
            self._write(self.out, line if line.startswith(("✓", "✗", "!", " ")) else f"✓ {line}")
        return EXIT_OK

    def fail(self, errors, warnings=None, headline: str | None = None, exit_code: int | None = None) -> int:
        """失败：errors 必填，warnings 附在 JSON 里、文本模式走 stderr。"""
        errors = sort_issues(list(errors))
        warnings = sort_issues(list(warnings or []))
        code = exit_code_for(errors) if exit_code is None else exit_code
        if self.json_mode:
            payload = {"ok": False, "errors": errors}
            if warnings:
                payload["warnings"] = warnings
            self._write(self.out, dumps(payload))
            return code

        first = errors[0]["message"] if errors else (headline or "操作失败")
        if len(errors) == 1:
            item = errors[0]
            self._write(self.out, f"✗ {headline or item['message']}")
            meta = []
            if item.get("path"):
                meta.append(f"位置 {item['path']}")
            if item.get("code"):
                meta.append(f"代码 {item['code']}")
            if meta:
                self._write(self.out, "  " + "，".join(meta))
            if item.get("hint"):
                self._write(self.out, f"  修复：{item['hint']}")
        else:
            self._write(self.out, f"✗ {headline or first}")
            for item in errors:
                self._write(self.out, "  " + self._detail(item))
        for item in warnings:
            self._write(self.err, "! " + self._detail(item))
        return code

    def notice(self, text: str) -> None:
        """非结果性提示，始终走 stderr。"""
        self._write(self.err, text)

    def json(self, payload) -> None:
        self._write(self.out, dumps(payload))

    @staticmethod
    def _detail(item: dict) -> str:
        parts = [item["message"]]
        meta = []
        if item.get("path"):
            meta.append(f"位置 {item['path']}")
        if item.get("code"):
            meta.append(f"代码 {item['code']}")
        if meta:
            parts.append("（" + "，".join(meta) + "）")
        detail = "".join(parts)
        if item.get("hint"):
            detail += f"\n    修复：{item['hint']}"
        return detail
