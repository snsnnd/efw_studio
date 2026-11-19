"""方法白名单调度表：界面（Electron/浏览器）与命令行共用这一个入口。

Service 实例持有事件回调（notify）与构建会话；模块级 dispatch() 用默认实例，
供测试/命令行直接调用。"""
from __future__ import annotations

import json
import locale
import os
import shutil
import subprocess
import threading
import time
import uuid
from typing import Callable

from . import project
from .build import doctor as build_doctor, efw_root, parse_build_diagnostics, summarize
from .fsutil import ServiceError
from .protocol import METHODS, validate_params
from .studio import v2 as studio_v2, v2_generate

VERSION = "0.2.0"


class Service:
    def __init__(self, notify: Callable[[dict], None] | None = None):
        self.notify = notify or (lambda event: None)
        self.build: dict | None = None
        self._index_jobs: dict[str, threading.Thread] = {}
        self._index_jobs_lock = threading.Lock()

    def dispatch(self, method: str, params: dict | None = None) -> object:
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ServiceError("BAD_PARAMS", "params 必须是对象")
        table: dict[str, Callable[..., object]] = {
            "project.create": project.create_project,
            "project.import": project.import_stm32_project,
            "project.open": self.project_open,
            "project.ensure_dir": project.ensure_directory,
            "project.search": project.search,
            "file.read": project.read_file,
            "file.write": self.file_write,
            "service.capabilities": studio_v2.capabilities,
            "project.migrate.preview": studio_v2.migrate_preview,
            "project.migrate.commit": studio_v2.migrate_commit,
            "blueprint.check": studio_v2.blueprint_check,
            "blueprint.save": studio_v2.blueprint_save,
            "blueprint.connection.check": studio_v2.connection_check,
            "generate.v2.preview": v2_generate.preview,
            "generate.v2.commit": v2_generate.commit,
            "build.run": self.build_run,
            "build.doctor": build_doctor,
        }
        if set(table) != set(METHODS):
            raise RuntimeError("Service 方法表与 protocol.METHODS 不一致")
        if method not in table:
            raise ServiceError("BAD_METHOD", f"未知方法：{method}")
        problems = validate_params(method, params)
        if problems:
            raise ServiceError("BAD_PARAMS", "；".join(problems))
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
        manifest = root / "efw.json"
        if not manifest.is_file():
            raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json")
        try:
            model = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
        if not isinstance(model, dict):
            raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
        version = model.get("version")
        platform = model.get("platform") if isinstance(model.get("platform"), dict) else {}
        build = model.get("build") if isinstance(model.get("build"), dict) else {}
        kind = str(platform.get("kind") or "host")
        backend = str(build.get("backend") or ("keil" if kind == "stm32" else "host_cmake"))
        if version != 2:
            raise ServiceError("NEEDS_MIGRATION", "v1 工程不能再用当前生成器构建；请先迁移到 v2")
        if kind == "stm32" or backend == "keil":
            raise ServiceError("UNSUPPORTED", "STM32/Keil 工程请在 Keil 中构建；Studio 不调用 Keil 工具链")
        if backend != "host_cmake":
            raise ServiceError("UNSUPPORTED", f"不支持的构建后端：{backend}")
        generated = root / "generated"
        required = ["CMakeLists.txt", "efw_app.c", "efw_slots.c", "efw_generated.h", "efw_slots.h"]
        missing = [name for name in required if not (generated / name).is_file()]
        if not missing:
            cmake_text = (generated / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
            if "efw_host_main.c" in cmake_text and not (generated / "efw_host_main.c").is_file():
                missing.append("efw_host_main.c")
        if missing:
            raise ServiceError("NOT_FOUND", f"缺少 generated/{missing[0]}：请先执行“生成”")
        manifest = v2_generate.read_manifest(root)
        if manifest:
            current = v2_generate.current_fingerprint(root)
            if current and manifest.get("input_fingerprint") != current:
                raise ServiceError(
                    "STALE_GENERATED",
                    "generated/ 与当前模型或源码不一致：请重新执行生成提交后再构建",
                )
        if shutil.which("cmake") is None:
            raise ServiceError("TOOLING", "未找到 cmake。请先安装 cmake 与 C 编译器（例如 sudo apt install cmake build-essential）")
        efw = efw_root()
        if not (efw / "include" / "efw" / "efw.h").is_file():
            raise ServiceError("TOOLING", f"找不到 EFW 运行时：{efw}")
        if self.build and self.build["proc"].poll() is None:
            raise ServiceError("CONFLICT", "已有构建在进行中，请等它结束")
        sid = uuid.uuid4().hex[:8]
        configuration = str(build.get("configuration") or "Debug")
        configure = [
            "cmake",
            "-S", str(generated),
            "-B", str(root / "build"),
            f"-DCMAKE_BUILD_TYPE={configuration}",
            f"-DEFW_ROOT={efw}",
        ]
        started = time.monotonic()
        proc = self._spawn(configure)
        self.build = {"session": sid, "proc": proc}
        self.notify({
            "event": "build.start", "session": sid, "path": str(root),
            "platform": kind, "backend": backend, "stage": "configure",
        })
        threading.Thread(
            target=self._pump,
            args=(proc, sid, ["cmake", "--build", str(root / "build")], root, backend, started),
            daemon=True,
        ).start()
        return {"session": sid}

    def build_doctor(self, path: str) -> dict:
        return build_doctor(path)

    def _spawn(self, cmd: list[str]) -> subprocess.Popen:
        kwargs: dict = {}
        if os.name == "nt":  # 隐藏子进程的控制台窗口（Popen 没有 windowsHide 参数）
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        encoding = locale.getpreferredencoding(False) or "utf-8"
        return subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding=encoding, errors="replace", **kwargs,
        )

    def _pump(self, proc: subprocess.Popen, sid: str, next_cmd: list[str], root,
              backend: str, started: float) -> None:
        assert proc.stdout is not None
        diagnostics: list[dict] = []

        def collect(line: str) -> None:
            text = line.rstrip("\r\n")
            self.notify({"event": "build.log", "session": sid, "path": str(root), "text": text})
            diagnostics.extend(parse_build_diagnostics([text], root))

        for line in proc.stdout:
            collect(line)
        code = proc.wait()
        if code == 0:
            self.notify({"event": "build.stage", "session": sid, "path": str(root), "stage": "build"})
            build_proc = self._spawn(next_cmd)
            if self.build and self.build["session"] == sid:
                self.build["proc"] = build_proc
            for line in build_proc.stdout or []:
                collect(line)
            code = build_proc.wait()
        unique: list[dict] = []
        seen: set[tuple] = set()
        for item in diagnostics:
            key = (item["file"], item["line"], item["column"], item["severity"], item["message"])
            if key not in seen:
                seen.add(key)
                unique.append(item)
        summary = summarize(unique)
        duration_ms = int((time.monotonic() - started) * 1000)
        payload = {
            "path": str(root), "backend": backend, "diagnostics": unique, "summary": summary,
        }
        self.notify({"event": "build.diagnostics", "session": sid, **payload})
        self.notify({
            "event": "build.done", "session": sid, "ok": code == 0, "code": code,
            "duration_ms": duration_ms, **payload,
        })
        if self.build and self.build["session"] == sid:
            self.build = None


_default_service = Service()


def dispatch(method: str, params: dict | None = None) -> object:
    return _default_service.dispatch(method, params)


def wait_for_index(path: str, timeout: float = 10.0) -> None:
    _default_service.wait_for_index(path, timeout)
