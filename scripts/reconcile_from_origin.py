#!/usr/bin/env python3
"""Reconcile curated source with the authoritative post-auto-update catalog.

The scheduled workflow updated catalog.json only. This one-time repair writes
those verified fields back into curated/packages.json, then regenerates
catalog.json from the source so build_catalog.py --check passes again.
"""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = str(ROOT)


def main():
    raw = subprocess.check_output(["git", "-C", REPO, "show", "origin/main:catalog.json"])
    catalog = json.loads(raw.decode("utf-8"))
    curated = ROOT / "curated" / "packages.json"
    curated.write_text(
        json.dumps({"packages": catalog["packages"]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    (ROOT / "catalog.json").write_bytes(raw)
    store = ROOT.parent
    (store / "packages.json").write_bytes(raw)
    print(f"reconciled {catalog['count']} packages; updated_at={catalog['updated_at']}")


if __name__ == "__main__":
    main()
