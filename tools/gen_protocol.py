"""生成/校验 protocol.json：Service 与 Electron 共用同一份方法清单。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TARGET = REPO / "protocol.json"


def expected() -> str:
    sys.path.insert(0, str(REPO))
    from efw_studio.protocol import API_VERSION, SPECS

    payload = {
        "api_version": API_VERSION,
        "methods": [spec.name for spec in SPECS],
        "signatures": {spec.name: spec.as_dict() for spec in SPECS},
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="生成/校验 protocol.json")
    parser.add_argument("--check", action="store_true", help="只校验，不写盘")
    args = parser.parse_args()
    text = expected()
    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        if current != text:
            print("protocol.json 已过期，请运行 python tools/gen_protocol.py")
            return 1
        print("protocol.json 同步")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"已写入 {TARGET.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
