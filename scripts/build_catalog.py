#!/usr/bin/env python3
"""Merge curated + community package files into the SW2 Store catalog.

Validation is deliberately strict: every package must have a direct HTTPS
.nro asset URL and a real lowercase SHA-256. No archives, release pages,
games, dumps, keys, BIOS or NAND content are accepted.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURATED = ROOT / "curated"
COMMUNITY = ROOT / "community"
DISCOVERED = ROOT / "discovered"
OUT = ROOT / "catalog.json"

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REQUIRED = ("name", "url", "release_tag", "asset", "download_url", "sha256")
CATEGORIES = ("system", "emulator", "media", "network", "ports", "other")
CATEGORY_TITLES = {
    "system": "System",
    "emulator": "Emulators",
    "media": "Media",
    "network": "Network",
    "ports": "Ports",
    "other": "Other",
}


def load_entries(folder: Path, source: str) -> list[dict]:
    entries: list[dict] = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("packages", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError(f"{path}: expected a list or {{'packages': [...]}}")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError(f"{path}: package must be an object")
            package = dict(item)
            package["source"] = source
            entries.append(package)
    return entries


def validate(entries: list[dict]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for index, package in enumerate(entries):
        label = package.get("name", f"#{index}")
        for key in REQUIRED:
            if not isinstance(package.get(key), str) or not package[key]:
                errors.append(f"{label}: missing {key}")
        name = package.get("name", "")
        if not NAME_RE.fullmatch(name):
            errors.append(f"{label}: invalid name")
        if name.lower() in seen:
            errors.append(f"{label}: duplicate name")
        seen.add(name.lower())
        for key in ("url", "download_url", "icon"):
            value = package.get(key)
            if value and not str(value).startswith("https://"):
                errors.append(f"{label}: {key} is not HTTPS")
        download = str(package.get("download_url", "")).lower()
        if not download.endswith(".nro"):
            errors.append(f"{label}: download_url is not a direct .nro")
        sha = str(package.get("sha256", ""))
        if not SHA_RE.fullmatch(sha):
            errors.append(f"{label}: sha256 must be 64 lowercase hex characters")
        asset = str(package.get("asset", ""))
        if not asset or any(c in asset for c in ("/", "\\", ":", "..")):
            errors.append(f"{label}: invalid asset filename")
        category = package.get("category", "other")
        if category not in CATEGORIES:
            errors.append(f"{label}: category must be one of {', '.join(CATEGORIES)}")
        for key, limit in (
            ("title", 95), ("author", 63), ("description", 511),
            ("version", 31), ("release_tag", 63), ("download_url", 1023),
            ("source", 31), ("category", 31),
        ):
            if len(str(package.get(key, ""))) > limit:
                errors.append(f"{label}: {key} exceeds {limit} characters")
        for key, maximum in (("downloads", 10**12), ("stars", 10**9),
                            ("activity_score", 100)):
            if key in package:
                value = package[key]
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    errors.append(f"{label}: {key} must be a non-negative integer")
                elif value > maximum:
                    errors.append(f"{label}: {key} is out of range")
        if "metrics_at" in package and len(str(package["metrics_at"])) > 31:
            errors.append(f"{label}: metrics_at exceeds 31 characters")
    return errors


def build() -> dict:
    entries = (load_entries(CURATED, "Curated") +
               load_entries(COMMUNITY, "Community") +
               load_entries(DISCOVERED, "Discovered"))
    errors = validate(entries)
    if errors:
        raise ValueError("\n".join(errors))
    for package in entries:
        description = str(package.get("description", "")).replace("Brewstore", "SW2 Store")
        package["description"] = description[:511]
        package.setdefault("category", "other")
    entries.sort(key=lambda item: (
        CATEGORIES.index(str(item.get("category", "other"))),
        str(item.get("title", item["name"])).lower(),
    ))
    return {
        "schema_version": 1,
        "catalog_version": "2.2.0",
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(entries),
        "categories": [
            {"id": category, "title": CATEGORY_TITLES[category]}
            for category in CATEGORIES
        ],
        "packages": entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="compare generated catalog to catalog.json")
    args = parser.parse_args()
    catalog = build()
    rendered = json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not OUT.is_file():
            print("catalog.json is missing", file=sys.stderr)
            return 1
        current = json.loads(OUT.read_text(encoding="utf-8"))
        generated = dict(catalog)
        # Timestamps are metadata, not source-of-truth content.
        current.pop("updated_at", None)
        generated.pop("updated_at", None)
        if current != generated:
            print("catalog.json is out of date; run scripts/build_catalog.py", file=sys.stderr)
            return 1
        print(f"CHECK_OK packages={catalog['count']}")
        return 0
    OUT.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"WROTE {OUT} packages={catalog['count']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
