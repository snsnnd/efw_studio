#!/usr/bin/env python3
"""Build isolated G431 images and report linked RAM composition.

This is a software-only audit. It never invokes pyOCD, flash, reset, GDB,
SWD, UART, or any other hardware operation. Every matrix entry is built in its
own directory and capacity changes are passed as command-line ``DEFINES``;
CubeMX/Core/Drivers, the Makefile, and release.sha256 are not modified.

The ordinary Makefile gate uses the classic ``arm-none-eabi-size`` summary
``data + bss`` values; GNU ``size`` includes the linker ``.noinit`` NOLOAD
section in that summary's bss value. This audit also reports section-level
``.data + .bss``, ``.noinit``, the linker ``_end``/``_estack`` gap, and the
largest final RAM symbols so that accounting layers and stack headroom are not
conflated.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


TARGET_REL = Path("examples/stm32_g431_cmd_demo")
PROJECT = "efw_g431_cmd_demo"
RAM_ORIGIN = 0x20000000
RAM_BUDGET = 8192
FLASH_BUDGET = 36864

BASE_DEFINES = (
    "-DUSE_STM32_HAL=1",
    "-DSTM32G431xx",
    "-DEFW_ENABLE_COMM=0",
    "-DEFW_ENABLE_MODULE=0",
    "-DEFW_ENABLE_SENSOR=0",
    "-DEFW_ENABLE_ACTUATOR=0",
    "-DEFW_ENABLE_ALGORITHM=0",
    "-DEFW_ENABLE_STATE_MACHINE=0",
)

@dataclass(frozen=True)
class MatrixCase:
    project: str = PROJECT
    overrides: tuple[str, ...] = ()
    make_vars: tuple[str, ...] = ()
    goals: tuple[str, ...] = ("all", "undefined-check", "ordinary-symbol-check")
    required_scheduler_tasks: int | None = None
    required_hals: int | None = None
    flash_budget: int = FLASH_BUDGET
    ram_budget: int = RAM_BUDGET


# The ordinary image is kept separate from diagnostic/test images because the
# Makefile deliberately rejects diagnostic symbols in ordinary-symbol-check.
# These cases are still software-only: they compile and link isolated images;
# no case selects the Makefile's flash target.
MATRIX: dict[str, MatrixCase] = {
    "baseline": MatrixCase(required_scheduler_tasks=1, required_hals=3),
    "scheduler-4": MatrixCase(
        overrides=("-DEFW_MAX_SCHEDULER_TASKS=4",),
        required_scheduler_tasks=1,
        required_hals=3,
    ),
    "hal-4": MatrixCase(
        overrides=("-DEFW_MAX_HALS=4",),
        required_scheduler_tasks=1,
        required_hals=3,
    ),
    "dependency-8": MatrixCase(
        overrides=("-DEFW_MAX_DEPENDENCY_EDGES=8",),
        required_scheduler_tasks=1,
        required_hals=3,
    ),
    "error-history-2": MatrixCase(
        overrides=("-DEFW_ERROR_HISTORY_SIZE=2",),
        required_scheduler_tasks=1,
        required_hals=3,
    ),
    "combined": MatrixCase(
        overrides=(
            "-DEFW_MAX_SCHEDULER_TASKS=4",
            "-DEFW_MAX_HALS=4",
            "-DEFW_MAX_DEPENDENCY_EDGES=8",
            "-DEFW_ERROR_HISTORY_SIZE=2",
        ),
        required_scheduler_tasks=1,
        required_hals=3,
    ),
    "watchdog-scheduler-4": MatrixCase(
        project="efw_g431_watchdog_test",
        overrides=(
            "-DEFW_MAX_SCHEDULER_TASKS=4",
            "-DEFW_G431_WATCHDOG_TEST=1",
        ),
        make_vars=("WATCHDOG_TEST=1",),
        goals=("all", "undefined-check", "watchdog-symbol-check"),
        required_scheduler_tasks=2,
        required_hals=3,
    ),
    "lcd-scheduler-4": MatrixCase(
        overrides=(
            "-DEFW_MAX_SCHEDULER_TASKS=4",
            "-DEFW_G431_LCD_DIAG=1",
        ),
        make_vars=("LCD_DIAG=1",),
        goals=("all", "undefined-check"),
        required_scheduler_tasks=3,
        required_hals=3,
    ),
    "litetune-no-scheduler": MatrixCase(
        project="efw_g431_litetune_diag",
        overrides=(
            "-DEFW_MAX_SCHEDULER_TASKS=1",
            "-DEFW_ENABLE_DEBUG=1",
            "-DEFW_ENABLE_LITETUNE=1",
            "-DEFW_G431_LITETUNE=1",
        ),
        make_vars=(
            "LITETUNE_DIAG=1",
            "MAX_FLASH_BYTES=65536",
            "MAX_RAM_BYTES=30720",
        ),
        goals=("all", "undefined-check", "litetune-symbol-check"),
        required_scheduler_tasks=0,
        required_hals=3,
        flash_budget=65536,
        ram_budget=30720,
    ),
}

SIZE_ROW = re.compile(r"^\s*(?P<section>\S+)\s+(?P<size>\d+)\s+(?P<address>\S+)\s*$")
SIZE_SUMMARY_ROW = re.compile(
    r"^\s*(?P<text>\d+)\s+(?P<data>\d+)\s+(?P<bss>\d+)\s+"
    r"(?P<dec>\d+)\s+(?P<hex>[0-9a-fA-F]+)\s+(?P<file>\S+)\s*$"
)
NM_ROW = re.compile(
    r"^\s*(?P<address>[0-9a-fA-F]+)\s+"
    r"(?P<size>[0-9a-fA-F]+)\s+(?P<type>[A-Za-z])\s+(?P<name>\S+)\s*$"
)
MAP_ASSIGNMENT = re.compile(
    r"\b(?P<name>_end|_estack|_ebss)\s*=\s*(?P<value>0x[0-9a-fA-F]+)"
)
MAP_SYMBOL = re.compile(
    r"^\s*(?P<value>0x[0-9a-fA-F]+)\s+(?P<name>_end|_estack|_ebss)\b"
)


@dataclass(frozen=True)
class Toolchain:
    make: str
    size: str
    nm: str


def command_exists(name: str) -> str | None:
    return shutil.which(name)


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )


def locate_toolchain() -> Toolchain:
    names = ("make", "arm-none-eabi-size", "arm-none-eabi-nm")
    paths = {name: command_exists(name) for name in names}
    missing = [name for name, path in paths.items() if path is None]
    if missing:
        raise RuntimeError("missing software-only audit tools: " + ", ".join(missing))
    return Toolchain(paths["make"], paths["arm-none-eabi-size"], paths["arm-none-eabi-nm"])  # type: ignore[arg-type]


def parse_size_sections(output: str) -> dict[str, int]:
    sections: dict[str, int] = {}
    for line in output.splitlines():
        match = SIZE_ROW.match(line)
        if match:
            sections[match.group("section")] = int(match.group("size"), 10)
    return sections


def parse_size_summary(output: str) -> dict[str, int]:
    for line in output.splitlines():
        match = SIZE_SUMMARY_ROW.match(line)
        if match:
            return {
                "text": int(match.group("text"), 10),
                "data": int(match.group("data"), 10),
                "bss": int(match.group("bss"), 10),
                "dec": int(match.group("dec"), 10),
            }
    raise RuntimeError("size summary row not found")


def parse_linker_symbols(map_path: Path) -> dict[str, int]:
    symbols: dict[str, int] = {}
    text = map_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        match = MAP_SYMBOL.match(line)
        if match:
            symbols[match.group("name")] = int(match.group("value"), 16)
    for match in MAP_ASSIGNMENT.finditer(text):
        symbols[match.group("name")] = int(match.group("value"), 16)
    return symbols


def parse_ram_symbols(output: str, *, limit: int = 20) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for line in output.splitlines():
        match = NM_ROW.match(line)
        if not match or match.group("type") not in "bBdD":
            continue
        size = int(match.group("size"), 16)
        if size == 0:
            continue
        rows.append(
            {
                "address": int(match.group("address"), 16),
                "size": size,
                "type": match.group("type"),
                "name": match.group("name"),
            }
        )
    rows.sort(key=lambda row: int(row["size"]), reverse=True)
    return rows[:limit]


def audit_image(
    build_dir: Path,
    project: str,
    toolchain: Toolchain,
    *,
    flash_budget: int,
    ram_budget: int,
) -> dict[str, object]:
    elf = build_dir / f"{project}.elf"
    map_path = build_dir / f"{project}.map"
    if not elf.is_file():
        raise RuntimeError(f"missing ELF: {elf}")
    if not map_path.is_file():
        raise RuntimeError(f"missing map: {map_path}")

    size_result = run([toolchain.size, "-A", str(elf)], build_dir)
    if size_result.returncode != 0:
        raise RuntimeError(f"size -A failed for {elf}:\n{size_result.stdout}")
    summary_result = run([toolchain.size, str(elf)], build_dir)
    if summary_result.returncode != 0:
        raise RuntimeError(f"size summary failed for {elf}:\n{summary_result.stdout}")
    nm_result = run([toolchain.nm, "-S", "--size-sort", "--defined-only", str(elf)], build_dir)
    if nm_result.returncode != 0:
        raise RuntimeError(f"nm failed for {elf}:\n{nm_result.stdout}")

    sections = parse_size_sections(size_result.stdout)
    size_summary = parse_size_summary(summary_result.stdout)
    linker = parse_linker_symbols(map_path)
    section_data = sections.get(".data", 0)
    section_bss = sections.get(".bss", 0)
    noinit = sections.get(".noinit", 0)
    flash = sum(
        sections.get(name, 0)
        for name in (
            ".isr_vector",
            ".text",
            ".init",
            ".fini",
            ".ARM.exidx",
            ".preinit_array",
            ".init_array",
            ".fini_array",
        )
    ) + section_data
    end = linker.get("_end")
    estack = linker.get("_estack")
    ebss = linker.get("_ebss")
    static_end = end - RAM_ORIGIN if end is not None else None
    stack_gap = estack - end if estack is not None and end is not None else None

    return {
        "sections": sections,
        "linker": {
            "_ebss": ebss,
            "_end": end,
            "_estack": estack,
            "static_ram_through_end": static_end,
            "stack_gap_from_end_to_estack": stack_gap,
        },
        "budget": {
            "flash_text_plus_data": flash,
            "size_summary": size_summary,
            "ram_data_plus_bss": size_summary["data"] + size_summary["bss"],
            "ram_sections_data_plus_bss": section_data + section_bss,
            "ram_with_noinit": section_data + section_bss + noinit,
            "flash_limit": flash_budget,
            "ram_limit": ram_budget,
            "ram_gate_headroom": ram_budget - size_summary["data"] - size_summary["bss"],
        },
        "largest_ram_symbols": parse_ram_symbols(nm_result.stdout),
    }


def validate_source_contract(target: Path) -> dict[str, int]:
    """Check the G431 registration contract without executing the target."""
    main = (target / "Core" / "Src" / "main.c").read_text(
        encoding="utf-8", errors="replace"
    )
    hal_count = len(re.findall(r"efw_hal_register\(&g_[a-z]+_ops\)", main))
    if hal_count != 3:
        raise RuntimeError(
            "G431 capacity contract changed: expected 3 HAL registrations, "
            f"found {hal_count}"
        )
    if main.count("efw_scheduler_register_descriptor(&g_console_task)") != 1:
        raise RuntimeError("G431 capacity contract changed: console task registration missing/duplicated")
    if main.count("efw_scheduler_register_descriptor(target_watchdog_test_task())") != 1:
        raise RuntimeError("G431 capacity contract changed: watchdog task registration missing/duplicated")
    if main.count("efw_scheduler_register_descriptor(target_lcd_diag_task())") != 1:
        raise RuntimeError("G431 capacity contract changed: LCD task registration missing/duplicated")
    if main.count("efw_scheduler_register_descriptor(target_stress_diag_task())") != 1:
        raise RuntimeError("G431 capacity contract changed: stress task registration missing/duplicated")
    return {"hal_registrations": hal_count, "console_tasks": 1, "watchdog_tasks": 1,
            "lcd_tasks": 2, "litetune_tasks": 0}


def build_entry(
    *,
    target: Path,
    build_dir: Path,
    name: str,
    case: MatrixCase,
    toolchain: Toolchain,
    minimum_physical_stack_gap: int | None = None,
) -> dict[str, object]:
    build_dir.mkdir(parents=True, exist_ok=True)
    defines = " ".join((*BASE_DEFINES, *case.overrides))
    command = [
        toolchain.make,
        "--no-print-directory",
        f"BUILD={build_dir}",
        f"PROJECT={case.project}",
        *case.make_vars,
        f"DEFINES={defines}",
        *case.goals,
    ]
    result = run(command, target)
    record: dict[str, object] = {
        "name": name,
        "project": case.project,
        "build_dir": str(build_dir),
        "defines": defines.split(),
        "make_vars": list(case.make_vars),
        "goals": list(case.goals),
        "required_scheduler_tasks": case.required_scheduler_tasks,
        "required_hals": case.required_hals,
        "flash_budget": case.flash_budget,
        "ram_budget": case.ram_budget,
        "command": command,
        "returncode": result.returncode,
        "ok": result.returncode == 0,
    }
    if result.returncode != 0:
        record["output_tail"] = result.stdout[-12000:]
        return record
    try:
        audit = audit_image(
            build_dir,
            case.project,
            toolchain,
            flash_budget=case.flash_budget,
            ram_budget=case.ram_budget,
        )
        if minimum_physical_stack_gap is not None:
            gap = audit["linker"]["stack_gap_from_end_to_estack"]
            gap_ok = isinstance(gap, int) and gap >= minimum_physical_stack_gap
            audit["linker"]["minimum_physical_stack_gap"] = minimum_physical_stack_gap
            audit["linker"]["physical_stack_gap_ok"] = gap_ok
            if not gap_ok:
                record["ok"] = False
                record["error"] = (
                    f"physical linker gap {gap!r} B is below "
                    f"{minimum_physical_stack_gap} B"
                )
        record["audit"] = audit
    except RuntimeError as exc:
        record["ok"] = False
        record["error"] = str(exc)
    return record


def print_summary(report: dict[str, object]) -> None:
    print("G431 RAM audit: software-only matrix")
    for item in report["images"]:  # type: ignore[index]
        name = item["name"]  # type: ignore[index]
        if not item.get("ok"):  # type: ignore[union-attr]
            print(f"  {name}: FAILED")
            continue
        budget = item["audit"]["budget"]  # type: ignore[index]
        linker = item["audit"]["linker"]  # type: ignore[index]
        print(
            f"  {name}: RAM gate data+bss={budget['ram_data_plus_bss']} B "
            f"(sections data+bss={budget['ram_sections_data_plus_bss']} B, "
            f"+noinit={budget['ram_with_noinit']} B), "
            f"headroom={budget['ram_gate_headroom']} B, "
            f"stack-gap={linker['stack_gap_from_end_to_estack']} B"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--build-root", type=Path, help="isolated matrix output directory")
    parser.add_argument("--json-report", type=Path, help="write the audit report as JSON")
    parser.add_argument("--no-clean", action="store_true", help="reuse matrix build directories")
    parser.add_argument(
        "--min-physical-stack-gap",
        type=int,
        help=(
            "optional software-only linker-gap threshold in bytes; this checks "
            "physical RAM spacing, not runtime stack high-water"
        ),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    target = root / TARGET_REL
    build_root = args.build_root or (target / ".audit" / "g431-ram")
    if not build_root.is_absolute():
        build_root = root / build_root
    build_root = build_root.resolve()

    try:
        toolchain = locate_toolchain()
        contract = validate_source_contract(target)
    except RuntimeError as exc:
        print(f"G431 RAM audit: {exc}", file=sys.stderr)
        return 1

    images: list[dict[str, object]] = []
    for name, case in MATRIX.items():
        build_dir = build_root / name
        if not args.no_clean and build_dir.exists():
            shutil.rmtree(build_dir)
        images.append(
            build_entry(
                target=target,
                build_dir=build_dir,
                name=name,
                case=case,
                toolchain=toolchain,
                minimum_physical_stack_gap=args.min_physical_stack_gap,
            )
        )

    report: dict[str, object] = {
        "target": str(target),
        "build_root": str(build_root),
        "contract": contract,
        "stack_policy": {
            "minimum_physical_stack_gap": args.min_physical_stack_gap,
            "runtime_stack_high_water_proven": False,
        },
        "budgets": {"flash": FLASH_BUDGET, "ram_data_plus_bss": RAM_BUDGET},
        "toolchain": {"make": toolchain.make, "size": toolchain.size, "nm": toolchain.nm},
        "images": images,
    }
    print_summary(report)

    if args.json_report:
        report_path = args.json_report if args.json_report.is_absolute() else root / args.json_report
        report_path = report_path.resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"G431 RAM audit: wrote {report_path}")

    return 0 if all(bool(item.get("ok")) for item in images) else 1


if __name__ == "__main__":
    raise SystemExit(main())
