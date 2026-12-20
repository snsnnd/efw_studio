"""方法白名单调度表：界面（Electron/浏览器）与命令行共用这一个入口。

Service 实例持有事件回调（notify）与构建会话；模块级 dispatch() 用默认实例，
供测试/命令行直接调用。"""
from __future__ import annotations

import json
import locale
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Callable

from . import project
from .build import build_variant_metadata, doctor as build_doctor, efw_root, parse_build_diagnostics, summarize
from .fsutil import ServiceError
from .platform import (
    CommandPlan,
    HardwareAuthorization,
    list_backends,
    resolve_backend,
    resolve_for_model,
    resolve_target,
    target_diagnostics,
    validate_artifact,
)
from .protocol import METHODS, validate_params
from .studio import components as studio_components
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
            "component.list": studio_components.catalog,
            "component.check": studio_components.check,
            "component.save": studio_components.save,
            "component.delete": studio_components.delete,
            "service.capabilities": studio_v2.capabilities,
            "blueprint.check": studio_v2.blueprint_check,
            "blueprint.resolve": studio_v2.blueprint_resolve,
            "blueprint.save": studio_v2.blueprint_save,
            "blueprint.apply": studio_v2.blueprint_apply,
            "blueprint.connection.check": studio_v2.connection_check,
            "generate.v2.preview": v2_generate.preview,
            "generate.v2.commit": v2_generate.commit,
            "build.run": self.build_run,
            "build.doctor": build_doctor,
            "target.profiles": self.target_profiles,
            "target.capabilities": self.target_capabilities,
            "target.inspect": self.target_inspect,
            "target.flash.plan": self.target_flash_plan,
            "target.flash": self.target_flash,
            "target.debug.plan": self.target_debug_plan,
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

    def target_profiles(self) -> dict:
        backends = list_backends()
        return {
            "api_version": 1,
            "profiles": [
                {**backend.profile.as_dict(), "backend": backend.backend_id,
                 "providers": backend.provider_metadata()}
                for backend in backends
            ],
        }

    def target_capabilities(self, path: str) -> dict:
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
        resolution = resolve_target(model)
        backend = resolve_backend(model)
        diagnostics = target_diagnostics(model)
        resources = backend.resources.load(root, model) if backend is not None else None
        return {
            "ok": resolution.ok and backend is not None and not (resources and resources.error),
            "target": resolution.target.as_dict() if resolution.target is not None else None,
            "backend": resolution.backend,
            "providers": backend.provider_metadata() if backend is not None else {},
            "capabilities": backend.capability_report().as_dict() if backend is not None else None,
            "resources": resources.as_dict() if resources is not None else {"status": "not-declared", "source": None, "resources": []},
            "diagnostics": [
                {"code": item.code, "level": item.level, "message": item.message,
                 "hint": item.hint, "reason": item.reason, "file": item.location.file,
                 "json_pointer": item.location.json_pointer}
                for item in diagnostics
            ],
        }

    def _target_context(self, path: str) -> tuple[object, dict, object, object]:
        root = project.project_root(path)
        manifest = root / "efw.json"
        try:
            model = json.loads(manifest.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise ServiceError("NOT_FOUND", "项目不存在或缺少 efw.json") from error
        except (OSError, json.JSONDecodeError) as error:
            raise ServiceError("BAD_MODEL", f"efw.json 无法读取：{error}") from error
        if not isinstance(model, dict):
            raise ServiceError("BAD_MODEL", "efw.json 顶层必须是对象")
        platform_model = model.get("platform") if isinstance(model.get("platform"), dict) else {}
        resolution = resolve_target(model)
        legacy_profile = "profile" not in platform_model
        if not resolution.ok and not legacy_profile:
            raise ServiceError("UNSUPPORTED", resolution.reason or "目标 Backend 未注册")
        backend = resolve_for_model(model)
        if backend is None:
            raise ServiceError("UNSUPPORTED", resolution.reason or "目标 Backend 未注册")
        return root, model, resolution, backend

    @staticmethod
    def _operation_error(operation: str, backend: object, status: str, error_code: str, message: str,
                         *, data: dict | None = None) -> dict:
        return {
            "ok": False,
            "operation": operation,
            "status": status,
            "error_code": error_code,
            "message": message,
            "backend": getattr(backend, "backend_id", ""),
            "target": getattr(getattr(backend, "profile", None), "id", ""),
            "provider": "",
            **({"data": data} if data else {}),
        }

    def _declared_build_plan(self, root, model, backend):
        build = getattr(backend, "build", None)
        if build is None or not hasattr(build, "plan"):
            return None
        try:
            return build.plan(root, model, efw_root())
        except (OSError, ValueError, TypeError):
            return None

    @staticmethod
    def _select_artifact(root, artifacts: tuple[object, ...], role: str, requested: str | None):
        candidates = [item for item in artifacts if getattr(item, "role", "") == role]
        if requested:
            requested_path = Path(requested)
            if requested_path.is_absolute() or ".." in requested_path.parts:
                return None, None, "产物必须是项目内相对路径", "PATH"
            resolved = (root / requested_path).resolve()
            matching = []
            for item in candidates:
                for name in getattr(item, "paths", ()):
                    if (root / name).resolve() == resolved:
                        matching.append(item)
                        break
            if len(matching) != 1:
                return None, None, f"未找到声明的 {role} 产物：{requested}", "NOT_FOUND"
            return resolved, matching[0], "", ""
        existing: list[tuple[Path, object]] = []
        for item in candidates:
            for name in getattr(item, "paths", ()):
                candidate = (root / name).resolve()
                if candidate.is_file():
                    existing.append((candidate, item))
                    break
        if not existing:
            return None, None, f"未找到 role={role} 的构建产物，请先构建或显式指定 --artifact", "NOT_FOUND"
        if len(existing) > 1:
            return None, None, f"role={role} 存在多个产物，请显式指定 --artifact", "AMBIGUOUS"
        return existing[0][0], existing[0][1], "", ""

    def target_inspect(self, path: str) -> dict:
        root, model, resolution, backend = self._target_context(path)
        resources = backend.resources.load(root, model)
        build_plan = self._declared_build_plan(root, model, backend)
        artifacts = tuple(getattr(build_plan, "artifacts", ()))
        discover = getattr(backend.build, "discover_artifacts", None) if backend.build is not None else None
        if callable(discover):
            try:
                artifacts = tuple(discover(root, model))
            except (OSError, ValueError, TypeError):
                pass
        toolchain = backend.toolchain.inspect(root, model) if backend.toolchain is not None else None
        build = backend.build.preflight(root, model) if backend.build is not None else None
        provenance = getattr(backend.build, "provenance", None) if backend.build is not None else None
        provenance_report = provenance(root, model) if callable(provenance) else None
        build_payload = build.as_dict() if build is not None else {"ok": False, "status": "unsupported", "provider": ""}
        if provenance_report is not None:
            build_payload["provenance"] = provenance_report.as_dict()
        # Invalid build identities must not reach hardware discovery.
        invalid_variant = build is not None and build.error_code == "VARIANT"
        flash = backend.flash.probe(root, model) if backend.flash is not None and not invalid_variant else None
        debug = backend.debug.probe(root, model) if backend.debug is not None and not invalid_variant else None
        return {
            "ok": resolution.ok and not invalid_variant,
            "operation": "inspect",
            **build_variant_metadata(getattr(build_plan, "variant", None)),
            "target": backend.profile.as_dict(),
            "backend": backend.backend_id,
            "providers": backend.provider_metadata(),
            "capabilities": backend.capability_report().as_dict(),
            "resources": resources.as_dict(),
            "toolchain": toolchain.as_dict() if toolchain is not None else None,
            "build": build_payload,
            "flash": flash.as_dict() if flash is not None else {"ok": False, "status": "unsupported", "provider": ""},
            "debug": debug.as_dict() if debug is not None else {"ok": False, "status": "unsupported", "provider": ""},
            "artifacts": [item.as_dict() for item in artifacts],
        }

    def _prepare_flash(self, path: str, artifact: str | None, *, allow_unmanifested: bool = False,
                       reason: str = "") -> tuple[dict, object | None, CommandPlan | None]:
        root, model, _resolution, backend = self._target_context(path)
        provider = backend.flash
        if provider is None or not hasattr(provider, "plan") or not hasattr(provider, "preflight"):
            return self._operation_error("flash", backend, "unsupported", "UNSUPPORTED", "当前目标没有 Flash Provider"), None, None
        build_plan = self._declared_build_plan(root, model, backend)
        artifacts = tuple(getattr(build_plan, "artifacts", ()))
        selected, ref, message, code = self._select_artifact(root, artifacts, "flash", artifact)
        if selected is None or ref is None:
            return self._operation_error("flash", backend, "blocked", code, message), None, None
        allowed_formats = tuple(item for item in (getattr(ref, "format", ""),) if item)
        artifact_report = validate_artifact(selected, root=root, formats=allowed_formats or ("bin", "hex", "elf"))
        if artifact_report is not None and not artifact_report.ok:
            return self._operation_error("flash", backend, artifact_report.status, artifact_report.error_code,
                                         artifact_report.message, data=artifact_report.as_dict()), None, None
        release_gate = getattr(backend.build, "release_gate", None) if backend.build is not None else None
        gate_report = release_gate(root, model, selected) if callable(release_gate) else None
        if gate_report is not None and not gate_report.ok:
            candidate = gate_report.status == "candidate"
            acknowledged = candidate and allow_unmanifested and bool(reason.strip())
            if not acknowledged:
                return self._operation_error("flash", backend, "blocked", gate_report.error_code or "MANIFEST",
                                             gate_report.message, data=gate_report.as_dict()), None, None
        preflight = provider.preflight(root, model, selected)
        if not preflight.ok:
            return self._operation_error("flash", backend, preflight.status, preflight.error_code,
                                         preflight.message, data=preflight.as_dict()), None, None
        probe_id = preflight.data.get("probe_id") if isinstance(preflight.data, Mapping) else None
        if not isinstance(probe_id, str) or not probe_id.strip():
            return self._operation_error(
                "flash", backend, "blocked", "DEVICE",
                "烧录前置检查未返回唯一探针身份；未生成烧录计划",
                data=preflight.as_dict(),
            ), None, None
        command = provider.plan(root, model, selected, probe_id=probe_id.strip())
        if not isinstance(command, CommandPlan):
            return self._operation_error("flash", backend, command.status, command.error_code,
                                         command.message, data=command.as_dict()), None, None
        result = {
            "ok": True,
            "operation": "flash",
            **build_variant_metadata(getattr(build_plan, "variant", None)),
            "status": "ready",
            "error_code": "",
            "message": "烧录计划已生成；尚未执行",
            "target": backend.profile.id,
            "backend": backend.backend_id,
            "provider": provider.id,
            "artifact": ref.as_dict(),
            "artifact_facts": artifact_report.data if artifact_report is not None else {},
            "release_gate": gate_report.as_dict() if gate_report is not None else None,
            "candidate_acknowledged": bool(gate_report is not None and gate_report.status == "candidate" and allow_unmanifested and reason.strip()),
            "plan": command.as_dict(),
        }
        return result, provider, command

    def target_flash_plan(self, path: str, artifact: str | None = None,
                          allow_unmanifested: bool = False, reason: str = "") -> dict:
        result, _provider, _command = self._prepare_flash(
            path, artifact, allow_unmanifested=allow_unmanifested, reason=reason,
        )
        return result

    def target_flash(self, path: str, artifact: str | None = None, allow_destructive: bool = False,
                     reason: str = "", allow_unmanifested: bool = False) -> dict:
        if not allow_destructive or not reason.strip():
            _root, _model, _resolution, backend = self._target_context(path)
            return self._operation_error("flash", backend, "blocked", "AUTHORIZATION",
                                         "烧录需要 allow_destructive=true 且提供非空 reason")
        result, provider, command = self._prepare_flash(
            path, artifact, allow_unmanifested=allow_unmanifested, reason=reason,
        )
        if not result.get("ok"):
            return result
        report = provider.execute(command, HardwareAuthorization(True, reason))
        return {**result, "ok": report.ok, "status": report.status, "error_code": report.error_code,
                "message": report.message, "report": report.as_dict()}

    def target_debug_plan(self, path: str, artifact: str | None = None) -> dict:
        root, model, _resolution, backend = self._target_context(path)
        provider = backend.debug
        if provider is None or not hasattr(provider, "plan"):
            return self._operation_error("debug", backend, "unsupported", "UNSUPPORTED", "当前目标没有 Debug Provider")
        build_plan = self._declared_build_plan(root, model, backend)
        artifacts = tuple(getattr(build_plan, "artifacts", ()))
        selected, ref, message, code = self._select_artifact(root, artifacts, "debug", artifact)
        if selected is None or ref is None:
            return self._operation_error("debug", backend, "blocked", code, message)
        artifact_report = validate_artifact(
            selected, root=root, formats=(getattr(ref, "format", "") or "elf",)
        )
        if artifact_report is not None and not artifact_report.ok:
            return self._operation_error("debug", backend, artifact_report.status, artifact_report.error_code,
                                         artifact_report.message, data=artifact_report.as_dict())
        probe = provider.probe(root, model)
        if not probe.ok:
            return self._operation_error("debug", backend, probe.status, probe.error_code,
                                         probe.message, data=probe.as_dict())
        command = provider.plan(root, model, selected)
        if not isinstance(command, CommandPlan):
            return self._operation_error("debug", backend, command.status, command.error_code,
                                         command.message, data=command.as_dict())
        return {
            "ok": True,
            "operation": "debug",
            **build_variant_metadata(getattr(build_plan, "variant", None)),
            "status": "ready",
            "error_code": "",
            "message": "调试计划已生成；尚未启动 GDB",
            "target": backend.profile.id,
            "backend": backend.backend_id,
            "provider": provider.id,
            "artifact": ref.as_dict(),
            "artifact_facts": artifact_report.data if artifact_report is not None else {},
            "plan": command.as_dict(),
        }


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
        platform_model = model.get("platform") if isinstance(model.get("platform"), dict) else {}
        legacy_profile = "profile" not in platform_model
        resolution = resolve_target(model)
        backend = resolve_for_model(model)
        if backend is None:
            raise ServiceError("UNSUPPORTED", resolution.reason or "目标 Backend 未注册")
        if not resolution.ok and not legacy_profile:
            raise ServiceError("UNSUPPORTED", resolution.reason)
        target = backend.profile
        kind = target.kind
        backend_id = backend.backend_id
        if not backend.supports("build") or backend.build is None:
            raise ServiceError(
                "UNSUPPORTED",
                f"目标 {target.id} 尚未提供 Studio build Provider：{target.build_provider}",
            )
        if version != 2:
            raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
        provider = backend.build
        preflight = provider.preflight(root, model)
        if not preflight.ok:
            raise ServiceError(preflight.error_code or "UNSUPPORTED", preflight.message)
        external_project = bool(platform_model.get("external_project")) and not getattr(provider, "managed_by_studio", True)
        if version != 2:
            raise ServiceError("UNSUPPORTED", "仅支持蓝图 v2 工程；旧版 v1 工程已不再支持")
        efw = efw_root()
        if not external_project:
            generated_manifest = v2_generate.read_manifest(root)
            if (not generated_manifest or generated_manifest.get("version") != 1 or generated_manifest.get("schema_version") != 2
                    or not isinstance(generated_manifest.get("input_fingerprint"), str)
                    or not generated_manifest["input_fingerprint"] or not isinstance(generated_manifest.get("artifacts"), dict)):
                raise ServiceError("STALE_GENERATED", "生成清单缺失或损坏：请重新执行生成提交后再构建")
            checked = studio_v2.blueprint_check(str(root))
            if not checked["ok"]:
                raise ServiceError("BAD_MODEL", "当前蓝图检查未通过：请修复诊断并重新生成后再构建")
            current = checked["input_fingerprint"]
            if not current or generated_manifest["input_fingerprint"] != current:
                raise ServiceError(
                    "STALE_GENERATED",
                    "generated/ 与当前模型或源码不一致：请重新执行生成提交后再构建",
                )
            missing_artifacts, changed_artifacts = v2_generate.artifact_mismatches(root, generated_manifest)
            if missing_artifacts or changed_artifacts:
                details = []
                if missing_artifacts:
                    details.append(f"缺失 {', '.join(missing_artifacts[:5])}")
                if changed_artifacts:
                    details.append(f"摘要不符 {', '.join(changed_artifacts[:5])}")
                raise ServiceError(
                    "STALE_GENERATED",
                    f"generated/ 与 efw.lock 不一致：{'；'.join(details)}。请重新执行生成提交",
                )
            if not (efw / "include" / "efw" / "efw.h").is_file():
                raise ServiceError("TOOLING", f"找不到 EFW 运行时：{efw}")
        if self.build and self.build["proc"].poll() is None:
            raise ServiceError("CONFLICT", "已有构建在进行中，请等它结束")
        sid = uuid.uuid4().hex[:8]
        build_plan = provider.plan(root, model, efw)
        variant_metadata = build_variant_metadata(build_plan.variant)
        started = time.monotonic()
        proc = self._spawn(list(build_plan.configure))
        self.build = {"session": sid, "proc": proc}
        self.notify({
            "event": "build.start", "session": sid, "path": str(root),
            "platform": kind, "backend": backend_id, "stage": "configure",
            "external_project": external_project,
            "generated_gate": "not_applicable" if external_project else "required",
            **variant_metadata,
        })
        threading.Thread(
            target=self._pump,
            args=(proc, sid, list(build_plan.build), root, backend_id, started, build_plan.artifacts, provider, model, build_plan.variant),
            daemon=True,
        ).start()
        return {"session": sid, **variant_metadata}

    def build_doctor(self, path: str) -> dict:
        return build_doctor(path)

    def _spawn(self, cmd: list[str]) -> subprocess.Popen:
        kwargs: dict = {}
        if os.name == "nt":  # 隐藏子进程的控制台窗口（Popen 没有 windowsHide 参数）
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        encoding = locale.getpreferredencoding(False) or "utf-8"
        return subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding=encoding, errors="replace", **kwargs,
        )

    def _pump(self, proc: subprocess.Popen, sid: str, next_cmd: list[str], root,
              backend: str, started: float, artifacts=(), build_provider=None, model=None,
              variant: str | None = None) -> None:
        assert proc.stdout is not None
        diagnostics: list[dict] = []
        variant_metadata = build_variant_metadata(variant)

        def collect(line: str) -> None:
            text = line.rstrip("\r\n")
            self.notify({"event": "build.log", "session": sid, "path": str(root), "text": text})
            diagnostics.extend(parse_build_diagnostics([text], root))

        for line in proc.stdout:
            collect(line)
        code = proc.wait()
        if code == 0:
            self.notify({"event": "build.stage", "session": sid, "path": str(root), "stage": "build"})
            try:
                build_proc = self._spawn(next_cmd)
            except Exception as error:  # noqa: BLE001 - convert worker launch failures to terminal build events
                code = 1
                message = f"无法启动 build 阶段：{error}"
                diagnostics.append({
                    "file": "",
                    "line": None,
                    "column": None,
                    "severity": "error",
                    "message": message,
                    "code": "SPAWN",
                    "source": "build",
                    "raw": message,
                })
            else:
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
        audit_report = None
        if code == 0 and build_provider is not None and model is not None:
            discover = getattr(build_provider, "discover_artifacts", None)
            if callable(discover):
                try:
                    artifacts = tuple(discover(root, model))
                except (OSError, ValueError, TypeError) as error:
                    self.notify({"event": "build.artifact-error", "session": sid, "path": str(root), "message": str(error)})
            audit = getattr(build_provider, "audit", None)
            if callable(audit):
                try:
                    audit_report = audit(root, model)
                    self.notify({
                        "event": "build.audit", "session": sid, "path": str(root),
                        "backend": backend, "audit": audit_report.as_dict(),
                        "ok": audit_report.ok, "status": audit_report.status,
                        "error_code": audit_report.error_code,
                        "release_eligible": audit_report.status == "verified",
                        **variant_metadata,
                    })
                except (OSError, ValueError, TypeError) as error:
                    self.notify({"event": "build.audit-error", "session": sid, "path": str(root), "message": str(error)})
        duration_ms = int((time.monotonic() - started) * 1000)
        payload = {
            "path": str(root), "backend": backend, "diagnostics": unique, "summary": summary,
            "artifacts": [item.as_dict() for item in artifacts],
            "audit": audit_report.as_dict() if audit_report is not None else None,
            "release_eligible": bool(audit_report is not None and audit_report.status == "verified"),
            **variant_metadata,
        }
        try:
            self.notify({"event": "build.diagnostics", "session": sid, **payload})
            self.notify({
                "event": "build.done", "session": sid, "ok": code == 0, "code": code,
                "duration_ms": duration_ms, **payload,
            })
        finally:
            if self.build and self.build["session"] == sid:
                self.build = None


_default_service = Service()


def dispatch(method: str, params: dict | None = None) -> object:
    return _default_service.dispatch(method, params)


def wait_for_index(path: str, timeout: float = 10.0) -> None:
    _default_service.wait_for_index(path, timeout)
