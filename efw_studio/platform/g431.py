"""Repository-owned STM32G431 GNU Make backend.

This backend describes the existing hand-maintained G431 example.  It does not
reimplement CubeMX initialization and never selects the Makefile's destructive
``flash`` target.
"""
from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .provenance import (
    compare_manifest,
    gate_status,
    parse_sha256_manifest,
    sha256_file,
    source_fingerprint,
)
from .providers import ArtifactRef, BuildPlan, ProviderReport

_PROJECT = Path("examples") / "stm32_g431_cmd_demo"
_PROJECT_NAME = "efw_g431_cmd_demo"


@dataclass(frozen=True)
class _G431Variant:
    build_dir: str
    project_name: str
    make_variables: tuple[str, ...]
    targets: tuple[str, ...] = ("all",)


# No model-provided Make arguments, targets, output directories or names are
# interpolated. Explicit zeroes also prevent inherited diagnostic flags from
# changing the identity of a release build.
_VARIANTS = MappingProxyType({
    "release": _G431Variant(
        "build", _PROJECT_NAME,
        ("LCD_DIAG=0", "WATCHDOG_TEST=0", "LITETUNE_DIAG=0", "MAX_FLASH_BYTES=36864", "MAX_RAM_BYTES=8192"),
    ),
    "lcd_diag": _G431Variant(
        "build-lcd-diag", _PROJECT_NAME,
        ("LCD_DIAG=1", "WATCHDOG_TEST=0", "LITETUNE_DIAG=0", "MAX_FLASH_BYTES=36864", "MAX_RAM_BYTES=8192"),
    ),
    "watchdog_test": _G431Variant(
        "build-watchdog-test", "efw_g431_watchdog_test",
        ("LCD_DIAG=0", "WATCHDOG_TEST=1", "LITETUNE_DIAG=0", "MAX_FLASH_BYTES=36864", "MAX_RAM_BYTES=8192"),
        ("all", "undefined-check", "watchdog-symbol-check"),
    ),
    "litetune_diag": _G431Variant(
        "build-litetune", "efw_g431_litetune_diag",
        ("LCD_DIAG=0", "WATCHDOG_TEST=0", "LITETUNE_DIAG=1", "MAX_FLASH_BYTES=65536", "MAX_RAM_BYTES=30720"),
        ("all", "undefined-check", "litetune-symbol-check"),
    ),
})


def _source_files(root: Path, project: Path) -> list[Path]:
    """Preserve provenance scope/order without recursive glob discovery.

    Only these source trees are walked; build outputs cannot enter the source
    fingerprint. Directory symlinks are not followed.
    """
    files = [project / "Makefile", project / "STM32G431RBT6.ld", project / "stm32g4xx_hal_conf.h"]
    for tree in (project / "Core", project / "Drivers", root / "efw" / "include", root / "efw" / "src"):
        files.extend(sorted(
            Path(directory) / name
            for directory, _subdirs, names in os.walk(tree, followlinks=False)
            for name in names
        ))
    return [path for path in files if path.is_file()]


@dataclass(frozen=True)
class G431GnuToolchainProvider:
    id: str = "arm_gnu"
    status: str = "implemented"

    def inspect(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        tools = {
            "arm-none-eabi-gcc": shutil.which("arm-none-eabi-gcc") or shutil.which("arm-none-eabi-gcc.exe"),
            "arm-none-eabi-objcopy": shutil.which("arm-none-eabi-objcopy") or shutil.which("arm-none-eabi-objcopy.exe"),
            "arm-none-eabi-size": shutil.which("arm-none-eabi-size") or shutil.which("arm-none-eabi-size.exe"),
            "arm-none-eabi-nm": shutil.which("arm-none-eabi-nm") or shutil.which("arm-none-eabi-nm.exe"),
            "make": shutil.which("make") or shutil.which("mingw32-make") or shutil.which("make.exe"),
        }
        missing = [name for name, path in tools.items() if path is None]
        return ProviderReport(
            not missing,
            "ready" if not missing else "tooling-missing",
            self.id,
            "ARM GNU 工具链可发现" if not missing else f"缺少工具：{', '.join(missing)}",
            "" if not missing else "TOOLING",
            tools,
        )


@dataclass(frozen=True)
class G431MakeBuildProvider:
    id: str = "g431_gnu_make"
    status: str = "implemented"
    operations: frozenset[str] = frozenset({"build", "export"})
    managed_by_studio: bool = False
    project: str = str(_PROJECT)

    def supports(self, operation: str) -> bool:
        return operation in self.operations

    def _variant(self, model: Mapping[str, object]) -> str:
        build = model.get("build")
        build = build if isinstance(build, Mapping) else {}
        variant = build.get("variant", "release")
        if not isinstance(variant, str) or variant not in _VARIANTS:
            raise ValueError(f"不支持的 G431 build.variant：{variant!r}；可选值：{', '.join(_VARIANTS)}")
        return variant

    def _invalid_variant(self, error: ValueError) -> ProviderReport:
        return ProviderReport(
            False, "invalid-variant", self.id, str(error), "VARIANT",
            {"release_eligible": False, "supported_variants": list(_VARIANTS)},
        )

    def _project_dir(self, root: Path, model: Mapping[str, object]) -> tuple[Path, str]:
        platform = model.get("platform")
        platform = platform if isinstance(platform, Mapping) else {}
        declared = platform.get("project_dir")
        if isinstance(declared, str) and declared:
            relative = Path(declared)
            if relative.is_absolute() or ".." in relative.parts:
                return root / "__invalid__", declared
            return root / relative, declared.replace("\\", "/")
        local = root / "Makefile"
        if local.is_file() and (root / "Core").is_dir():
            return root, "."
        return root / Path(self.project), self.project.replace("\\", "/")

    def _make(self) -> str | None:
        return shutil.which("make") or shutil.which("mingw32-make") or shutil.which("make.exe")

    def preflight(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        try:
            variant = self._variant(model)
        except ValueError as error:
            return self._invalid_variant(error)
        project, relative = self._project_dir(root, model)
        if not (project / "Makefile").is_file():
            return ProviderReport(False, "missing-project", self.id, f"G431 Makefile 不存在：{relative}", "NOT_FOUND")
        make = self._make()
        if make is None:
            return ProviderReport(False, "tooling-missing", self.id, "未找到 GNU Make", "TOOLING")
        tools = {
            "compiler": shutil.which("arm-none-eabi-gcc") or shutil.which("arm-none-eabi-gcc.exe"),
            "objcopy": shutil.which("arm-none-eabi-objcopy") or shutil.which("arm-none-eabi-objcopy.exe"),
            "size": shutil.which("arm-none-eabi-size") or shutil.which("arm-none-eabi-size.exe"),
        }
        missing = [name for name, path in tools.items() if path is None]
        return ProviderReport(
            not missing,
            "ready" if not missing else "tooling-missing",
            self.id,
            "G431 GNU Make 构建前置条件满足" if not missing else f"缺少工具：{', '.join(missing)}",
            "" if not missing else "TOOLING",
            {"make": make, "project": relative, "variant": variant, **tools},
        )

    def discover_artifacts(self, root: Path, model: Mapping[str, object]) -> tuple[ArtifactRef, ...]:
        """Attach immutable size/hash facts to whichever declared outputs exist."""
        discovered: list[ArtifactRef] = []
        for artifact in self.plan(root, model, Path("efw")).artifacts:
            path = root / artifact.paths[0]
            metadata: dict[str, object] = {}
            if path.is_file():
                metadata = {"size": path.stat().st_size, "sha256": sha256_file(path)}
            discovered.append(ArtifactRef(
                artifact.name, artifact.kind, artifact.paths, artifact.required,
                artifact.format, artifact.role, metadata,
            ))
        return tuple(discovered)

    def audit(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        return self.provenance(root, model)

    def provenance(self, root: Path, model: Mapping[str, object]) -> ProviderReport:
        """Compare selected outputs; diagnostics can never acquire release identity."""
        try:
            variant = self._variant(model)
        except ValueError as error:
            return self._invalid_variant(error)
        project, relative = self._project_dir(root, model)
        manifest = project / "release.sha256"
        blocked_data = {"manifest": str(manifest), "project": relative, "variant": variant, "release_eligible": False}
        try:
            # Missing/invalid protected manifests remain blockers for every
            # variant, rather than becoming an overridable candidate result.
            protected = parse_sha256_manifest(manifest)
            files = _source_files(root, project)
            fingerprint, file_count = source_fingerprint(root, files)
        except FileNotFoundError:
            return ProviderReport(
                False, "missing-manifest", self.id,
                f"G431 protected manifest 不存在：{manifest}", "MANIFEST",
                blocked_data,
            )
        except (OSError, ValueError) as error:
            return ProviderReport(
                False, "audit-failed", self.id,
                f"G431 provenance 读取失败：{error}", "AUDIT",
                blocked_data,
            )

        declared = self.plan(root, model, Path("efw")).artifacts
        selected: dict[str, tuple[str, str | None]] = {}
        facts: list[dict[str, object]] = []
        for artifact in declared:
            if artifact.format not in {"elf", "bin", "hex"}:
                continue
            path = root / artifact.paths[0]
            actual = sha256_file(path) if path.is_file() else None
            manifest_name = path.relative_to(manifest.parent).as_posix()
            selected[artifact.name] = (manifest_name, actual)
            facts.append({
                "name": artifact.name,
                "path": artifact.paths[0],
                "format": artifact.format,
                "role": artifact.role,
                "size": path.stat().st_size if path.is_file() else None,
                "sha256": actual,
                "manifest_path": manifest_name,
            })
        comparisons = compare_manifest(protected, selected)
        manifest_status = gate_status(comparisons)
        status = "missing-artifact" if any(actual is None for _name, (_manifest_name, actual) in selected.items()) else (
            manifest_status if variant == "release" else "candidate"
        )
        data = {
            "scope": "artifact-manifest",
            "variant": variant,
            "release_eligible": status == "verified",
            "project": relative,
            "manifest": str(manifest),
            "source_fingerprint_sha256": fingerprint,
            "source_file_count": file_count,
            "artifacts": facts,
            "manifest_comparison": [item.as_dict() for item in comparisons],
            "protected_manifest_match": manifest_status == "verified",
        }
        return ProviderReport(
            status == "verified", status, self.id,
            "G431 产物匹配受保护 manifest" if status == "verified" else (
                "G431 required artifact 缺失" if status == "missing-artifact"
                else ("G431 diagnostic/test 产物仅为 candidate，不具备 release 资格" if variant != "release"
                      else "G431 产物是 candidate，未匹配受保护 manifest")
            ),
            "" if status == "verified" else ("ARTIFACT" if status == "missing-artifact" else "MANIFEST"),
            data,
        )

    def release_gate(self, root: Path, model: Mapping[str, object], artifact: Path) -> ProviderReport:
        report = self.provenance(root, model)
        if not report.ok:
            return report
        try:
            relative = artifact.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return ProviderReport(False, "invalid-artifact", self.id, "产物必须位于项目目录内", "PATH")
        matched = [
            item for item in report.data.get("artifacts", ())
            if isinstance(item, Mapping) and item.get("path") == relative
        ]
        if not matched:
            return ProviderReport(False, "invalid-artifact", self.id, "产物不是 G431 声明的 release artifact", "NOT_FOUND", report.data)
        return report

    def plan(self, root: Path, model: Mapping[str, object], runtime_root: Path) -> BuildPlan:
        variant = self._variant(model)
        spec = _VARIANTS[variant]
        project, relative = self._project_dir(root, model)
        # The dry-run and build consume exactly the same allowlisted variables
        # and non-destructive targets. No model fields become Make arguments.
        make = self._make() or "make"
        arguments = (f"BUILD={spec.build_dir}", f"PROJECT={spec.project_name}", *spec.make_variables, *spec.targets)
        configure = (make, "-C", str(project), "-n", *arguments)
        build = (make, "-C", str(project), *arguments)
        prefix = "" if relative == "." else relative.rstrip("/") + "/"
        output = f"{prefix}{spec.build_dir}/{spec.project_name}"
        return BuildPlan(
            configure=configure,
            build=build,
            artifacts=(
                ArtifactRef("firmware_elf", "elf", (f"{output}.elf",), format="elf", role="debug"),
                ArtifactRef("firmware_bin", "bin", (f"{output}.bin",), format="bin", role="flash"),
                ArtifactRef("firmware_hex", "hex", (f"{output}.hex",), format="hex", role="flash"),
                ArtifactRef("link_map", "map", (f"{output}.map",), format="map", role="report"),
            ),
            variant=variant,
        )


__all__ = ["G431GnuToolchainProvider", "G431MakeBuildProvider"]
