"""Generic external-project importer contracts.

Importers inspect vendor projects without writing them.  Persistence remains in
``project.py`` for compatibility, while new platform packages can register an
implementation without adding service-level vendor branches.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class ImportInspection:
    provider: str
    root: str
    model: Mapping[str, object] = field(default_factory=dict)
    data: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {"provider": self.provider, "root": self.root, "model": dict(self.model), "data": dict(self.data)}


class ImporterProvider(Protocol):
    id: str

    def probe(self, path: Path) -> bool:
        """Return whether this provider recognizes a path, without writing."""

    def inspect(self, path: Path) -> ImportInspection:
        """Return a normalized inspection, without writing or opening a project."""

    def import_model(self, path: Path, options: Mapping[str, object] | None = None) -> Mapping[str, object]:
        """Persist an import only when the caller explicitly requests it."""


@dataclass(frozen=True)
class Stm32ImporterProvider:
    id: str = "stm32_cube_keil"

    def probe(self, path: Path) -> bool:
        from efw_studio.project import _find_stm32_project
        try:
            _find_stm32_project(str(path))
        except Exception:
            return False
        return True

    def inspect(self, path: Path) -> ImportInspection:
        from efw_studio.project import _find_stm32_project, _keil_project_info, _stm32_import_model
        root, ioc, uvprojx = _find_stm32_project(str(path))
        model = _stm32_import_model(root, ioc, uvprojx)
        keil = _keil_project_info(root, uvprojx)
        return ImportInspection(
            self.id,
            str(root),
            model,
            {"ioc": str(ioc) if ioc else None, "keil_project": str(uvprojx) if uvprojx else None,
             "files": tuple(keil.get("files", ())), "include_roots": tuple(keil.get("include_roots", ()))},
        )

    def import_model(self, path: Path, options: Mapping[str, object] | None = None) -> Mapping[str, object]:
        from efw_studio.project import import_stm32_project
        return import_stm32_project(str(path))



DEFAULT_IMPORTERS: tuple[ImporterProvider, ...] = (Stm32ImporterProvider(),)
_IMPORTERS_BY_KIND = {"stm32": DEFAULT_IMPORTERS[0]}


def importer_for_kind(kind: str) -> ImporterProvider | None:
    """Resolve an importer package without service-level vendor branching."""
    return _IMPORTERS_BY_KIND.get(kind)


__all__ = ["ImportInspection", "ImporterProvider", "Stm32ImporterProvider", "DEFAULT_IMPORTERS", "importer_for_kind"]
