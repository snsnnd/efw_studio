"""方法白名单调度表：界面（Electron/浏览器）与命令行共用这一个入口。

Service 实例持有事件回调（notify）与构建会话；模块级 dispatch() 用默认实例，
供测试/命令行直接调用。"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import uuid
from typing import Callable

from . import project
from .fsutil import ServiceError
from .studio import v2 as studio_v2, v2_generate

VERSION = "0.2.0"


class Service:
    def __init__(self, notify: Callable[[dict], None] | None = None):
        self.notify = notify or (lambda event: None)
        self.build: dict | None = None
        self._index_jobs: dict[str, threading.Thread] = {}
        self._index_jobs_lock = threading.Lock()

    def dispatch(self, method: str, params: dict | None = None) -> object:
        params = params or {}
        table: dict[str, Callable[..., object]] = {
            "project.create": project.create_project,
            "project.import": project.import_stm32_project,
            "project.open": self.project_open,
            "project.ensure_dir": project.ensure_directory,
            "project.analyze": project.analyze,
            "project.search": project.search,
            "source.property.set": project.set_source_property,
            "file.read": project.read_file,
            "file.write": self.file_write,
            "generate.preview": project.generate_preview,
            "generate.commit": project.generate_commit,
            "service.capabilities": studio_v2.capabilities,
            "project.migrate.preview": studio_v2.migrate_preview,
            "project.migrate.commit": studio_v2.migrate_commit,
            "blueprint.check": studio_v2.blueprint_check,
            "blueprint.save": studio_v2.blueprint_save,
            "generate.v2.preview": v2_generate.preview,
            "generate.v2.commit": v2_generate.commit,
            "build.run": self.build_run,
        }
        if method not in table:
            raise ServiceError("BAD_METHOD", f"未知方法：{method}")
        try:
            return table[method](**params)
        except TypeError as exc:
            raise ServiceError("BAD_PARAMS", f"参数不正确：{exc}") from exc

    def project_open(self, path: str) -> dict:
        result = project.open_project(path)
        index = result.get("index") if isinstance(result, dict) else None
        if isinstance(index, dict) and not index.get("fresh", True):
            self._schedule_index(path)
        return result

    def file_write(self, path: str, name: str, content: str, rev: str) -> dict:
        result = project.write_file(path, name, content, rev)
        self._schedule_index(path)
        return result

    def _schedule_index(self, path: str) -> None:
        root = project.project_root(path)
        key = str(root)
        with self._index_jobs_lock:
            current = self._index_jobs.get(key)
            if current and current.is_alive():
                return
            worker = threading.Thread(target=self._index_worker, args=(path, key), daemon=True)
            self._index_jobs[key] = worker
            worker.start()

    def wait_for_index(self, path: str, timeout: float = 10.0) -> None:
        key = str(project.project_root(path))
        with self._index_jobs_lock:
            worker = self._index_jobs.get(key)
        if worker:
            worker.join(timeout)

    def _index_worker(self, path: str, key: str) -> None:
        self.notify({"event": "index.start", "path": str(project.project_root(path))})
        try:
            result = project.rebuild_index(path)
            self.notify({
                "event": "index.updated",
                "path": str(project.project_root(path)),
                "files": len(result.get("files", {})),
                "functions": sum(len(items) for items in result.get("defs", {}).values()),
            })
        except Exception as exc:  # noqa: BLE001 - background indexing must not kill the service
            self.notify({"event": "index.error", "path": str(project.project_root(path)), "message": str(exc)})
        finally:
            with self._index_jobs_lock:
                self._index_jobs.pop(key, None)

    # ---- 构建：cmake 子进程，日志经事件流实时推送（虚拟调试将复用同一条通道）----

    def build_run(self, path: str) -> dict:
        root = project.project_root(path)
        if not (root / "generated" / "CMakeLists.txt").is_file():
            raise ServiceError("NOT_FOUND", "还没有 generated/CMakeLists.txt：请先执行“生成”")
        if shutil.which("cmake") is None:
            raise ServiceError("TOOLING", "未找到 cmake。请先安装 cmake 与 C 编译器（例如 sudo apt install cmake build-essential）")
        if self.build and self.build["proc"].poll() is None:
            raise ServiceError("CONFLICT", "已有构建在进行中，请等它结束")
        sid = uuid.uuid4().hex[:8]
        proc = self._spawn(["cmake", "-S", str(root / "generated"), "-B", str(root / "build"), "-DCMAKE_BUILD_TYPE=Release"])
        self.build = {"session": sid, "proc": proc}
        self.notify({"event": "build.start", "session": sid, "path": str(root)})
        threading.Thread(target=self._pump, args=(proc, sid, ["cmake", "--build", str(root / "build")]), daemon=True).start()
        return {"session": sid}

    def _spawn(self, cmd: list[str]) -> subprocess.Popen:
        kwargs: dict = {}
        if os.name == "nt":  # windowsHide 仅 Windows 支持
            kwargs["windowsHide"] = True
        return subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", **kwargs,
        )

    def _pump(self, proc: subprocess.Popen, sid: str, next_cmd: list[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self.notify({"event": "build.log", "session": sid, "text": line.rstrip("\n")})
        code = proc.wait()
        if code == 0:
            build_proc = self._spawn(next_cmd)
            if self.build and self.build["session"] == sid:
                self.build["proc"] = build_proc
            for line in build_proc.stdout or []:
                self.notify({"event": "build.log", "session": sid, "text": line.rstrip("\n")})
            code = build_proc.wait()
        self.notify({"event": "build.done", "session": sid, "ok": code == 0, "code": code})
        if self.build and self.build["session"] == sid:
            self.build = None


_default_service = Service()


def dispatch(method: str, params: dict | None = None) -> object:
    return _default_service.dispatch(method, params)


def wait_for_index(path: str, timeout: float = 10.0) -> None:
    _default_service.wait_for_index(path, timeout)
