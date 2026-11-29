#!/usr/bin/env python3
"""Hybrid integrity check for the SW2 Store source and its GitHub catalog.

The catalog part always runs. When `--store-src` is supplied, the script also
checks that the NRO source still exposes the categories, metrics and safety
features that the catalog provides. It never modifies files.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import CATEGORIES, OUT, build, validate  # noqa: E402


def check_catalog(expected_version: str | None) -> list[str]:
    errors: list[str] = []
    if not OUT.is_file():
        return [f"missing {OUT}"]
    try:
        catalog = json.loads(OUT.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"catalog.json: invalid JSON: {exc}"]

    packages = catalog.get("packages", [])
    errors.extend(validate(packages))
    expected_categories = [item.get("id") for item in catalog.get("categories", [])]
    if expected_categories != list(CATEGORIES):
        errors.append("catalog categories metadata does not match build_catalog.CATEGORIES")
    if expected_version and catalog.get("catalog_version") != expected_version:
        errors.append(
            f"catalog_version is {catalog.get('catalog_version')}, expected {expected_version}"
        )

    names: set[str] = set()
    titles: set[str] = set()
    urls: set[str] = set()
    downloads: set[str] = set()
    for package in packages:
        name = str(package.get("name", "")).lower()
        title = str(package.get("title", "")).strip().lower()
        url = str(package.get("url", "")).strip().lower().rstrip("/")
        asset_url = str(package.get("download_url", "")).strip().lower().rstrip("/")
        if name in names:
            errors.append(f"duplicate name: {name}")
        if title in titles:
            errors.append(f"duplicate display name: {title}")
        if url in urls:
            errors.append(f"duplicate canonical repository URL: {url}")
        if asset_url in downloads:
            errors.append(f"duplicate direct asset URL: {asset_url}")
        names.add(name)
        titles.add(title)
        urls.add(url)
        downloads.add(asset_url)
        if not asset_url.endswith(".nro"):
            errors.append(f"{name}: asset URL is not a direct .nro")
        for key in ("downloads", "stars", "activity_score"):
            if key in package and (
                isinstance(package[key], bool)
                or not isinstance(package[key], int)
                or package[key] < 0
            ):
                errors.append(f"{name}: invalid {key}")

    generated = build()
    current = dict(catalog)
    current.pop("updated_at", None)
    generated.pop("updated_at", None)
    if current != generated:
        errors.append("catalog.json differs from curated/community/discovered sources")
    return errors


def check_store_source(store_src: Path, expected_version: str) -> list[str]:
    errors: list[str] = []
    makefile = store_src / "Makefile"
    manifest = store_src / "source" / "manifest.h"
    main = store_src / "source" / "main.c"
    catalog_c = store_src / "source" / "catalog.c"
    for path in (makefile, manifest, main, catalog_c):
        if not path.is_file():
            errors.append(f"missing store source file: {path}")
    if errors:
        return errors

    make_text = makefile.read_text(encoding="utf-8")
    match = re.search(r"^APP_VERSION\s*:?=\s*([0-9.]+)", make_text, re.MULTILINE)
    if not match or match.group(1) != expected_version:
        errors.append(f"APP_VERSION is not {expected_version}")

    manifest_text = manifest.read_text(encoding="utf-8")
    for field in ("category", "downloads", "stars", "activity_score"):
        if not re.search(rf"\b{field}\b", manifest_text):
            errors.append(f"manifest.h is missing the {field} field")

    main_text = main.read_text(encoding="utf-8")
    required_strings = (
        "CAT_SYSTEM", "CAT_EMULATORS", "CAT_MEDIA", "CAT_NETWORK", "CAT_PORTS",
        "ZR  Delete", "Sync GitHub catalog", "L3 find", "RS ver",
    )
    for token in required_strings:
        if token not in main_text:
            errors.append(f"main.c is missing preserved feature: {token}")

    catalog_text = catalog_c.read_text(encoding="utf-8")
    for token in ('"category"', '"downloads"', '"stars"', '"activity_score"'):
        if token not in catalog_text:
            errors.append(f"catalog.c does not parse {token}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store-src", type=Path, help="optional store/src source directory")
    parser.add_argument("--expected-version", default="2.3",
                        help="expected SW2 Store APP_VERSION")
    parser.add_argument("--expected-catalog-version", default="2.2.0")
    args = parser.parse_args()

    errors = check_catalog(args.expected_catalog_version)
    if args.store_src:
        errors.extend(check_store_source(args.store_src, args.expected_version))

    if errors:
        print("HYBRID_CHECK_FAILED")
        for error in errors:
            print(" - " + error)
        return 1
    print("HYBRID_CHECK_OK catalog_version={} store_version={}".format(
        args.expected_catalog_version,
        args.expected_version if args.store_src else "not-checked",
    ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
