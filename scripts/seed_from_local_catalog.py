#!/usr/bin/env python3
"""Seed curated/packages.json from the verified local SW2 Store catalog."""
import json
from pathlib import Path

BASE = Path(r"D:\opencode-work\10_Updates\hbmenu-batch-20261129")
SOURCE = BASE / "store" / "packages.json"
OUT = Path(__file__).resolve().parent.parent / "curated" / "packages.json"


def main():
    catalog = json.loads(SOURCE.read_text(encoding="utf-8"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"packages": catalog["packages"]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    print(f"seeded {len(catalog['packages'])} packages -> {OUT}")


if __name__ == "__main__":
    main()
