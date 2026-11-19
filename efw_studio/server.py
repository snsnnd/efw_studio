"""stdio JSON Lines 服务入口：stdout 只输出协议行，日志一律 stderr。"""
from __future__ import annotations

import json
import sys
import threading
import traceback

from .fsutil import ServiceError
from .service import Service

# 索引线程与主循环都会写 stdout；锁住整行写入，避免协议行交错导致响应丢失。
_EMIT_LOCK = threading.Lock()


def emit(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n"
    with _EMIT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def _req_id(request: object) -> object:
    return request.get("id") if isinstance(request, dict) else None


def main() -> None:
    # Windows GBK 环境下防止协议乱码
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    service = Service(emit)
    print("efw studio service ready", file=sys.stderr)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request: object = {}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(request.get("method"), str) or not isinstance(request.get("params", {}), dict):
                raise ServiceError("BAD_PARAMS", "请求必须是包含字符串 method 与对象 params 的 JSON")
            emit({"id": _req_id(request), "result": service.dispatch(request["method"], request.get("params"))})
        except ServiceError as exc:
            emit({"id": _req_id(request), "error": {"code": exc.code, "message": str(exc)}})
        except json.JSONDecodeError as exc:
            emit({"id": None, "error": {"code": "BAD_PARAMS", "message": f"请求不是合法 JSON：{exc.msg}"}})
        except Exception as exc:  # noqa: BLE001 - 服务不能因单个请求崩溃
            traceback.print_exc(file=sys.stderr)
            emit({"id": _req_id(request), "error": {"code": "INTERNAL", "message": f"服务内部错误：{exc}"}})


if __name__ == "__main__":
    main()
