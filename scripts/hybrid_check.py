#!/usr/bin/env python3
"""Hybrid integrity check for the SW2 Store source and its GitHub catalog.

The catalog part always runs. When `--store-src` is supplied, the script also
checks that the NRO source still exposes touch, strict dedupe, archive-member
extraction, local-only handling and the metrics that the catalog provides. It
never modifies files.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import (CATEGORIES, OUT, build, derived_path,  # noqa: E402
                           normalize_url, validate)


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

    claims: dict[str, str] = {}
    for package in packages:
        name = str(package.get("name", "")).lower()
        variant = str(package.get("variant") or "").lower()
        keys = [
            "name:" + name,
            "title:" + str(package.get("title", "")).strip().lower(),
            "repo:" + normalize_url(package.get("url")) + "|" + variant,
            "sha:" + str(package.get("sha256") or "").lower() + "|" + variant,
        ]
        # Local-only/reference entries have no derived install path; an empty
        # path must not make every such entry look like the same duplicate.
        path = derived_path(package)
        if path:
            keys.append("path:" + path)
        if package.get("download_url"):
            keys.append("asset:" + normalize_url(package["download_url"]) + "|" + variant)
        if package.get("archive_sha256"):
            keys.append("archive:" + str(package["archive_sha256"]).lower() + "|" + variant)
        if package.get("alias"):
            keys.append("alias:" + str(package["alias"]).rstrip("/").lower())
        for key in keys:
            if key in claims and claims[key] != name:
                errors.append(f"{name}: duplicate catalog identity {key}")
            claims[key] = name

        if not package.get("local_only"):
            asset_url = str(package.get("download_url", "")).strip().lower().rstrip("/")
            if package.get("member"):
                if not asset_url.endswith((".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz")):
                    errors.append(f"{name}: member entry needs an archive download_url")
            elif not asset_url.endswith(".nro"):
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
    archive_c = store_src / "source" / "archive.c"
    zip_c = store_src / "source" / "zip.c"
    for path in (makefile, manifest, main, catalog_c, archive_c, zip_c):
        if not path.is_file():
            errors.append(f"missing store source file: {path}")
    if errors:
        return errors

    make_text = makefile.read_text(encoding="utf-8")
    match = re.search(r"^APP_VERSION\s*:?=\s*([0-9.]+)", make_text, re.MULTILINE)
    if not match or match.group(1) != expected_version:
        errors.append(f"APP_VERSION is not {expected_version}")

    manifest_text = manifest.read_text(encoding="utf-8")
    for field in ("category", "downloads", "stars", "activity_score", "install_as",
                  "alias", "member", "variant", "local_only", "archive_sha256"):
        if not re.search(rf"\b{field}\b", manifest_text):
            errors.append(f"manifest.h is missing the {field} field")

    main_text = main.read_text(encoding="utf-8")
    required_strings = (
        "CAT_SYSTEM", "CAT_EMULATORS", "CAT_MEDIA", "CAT_NETWORK", "CAT_PORTS",
        "ZR  Delete", "Sync GitHub catalog", "L3 find", "RS ver",
        "hidInitializeTouchScreen", "HidTouchScreenState", "g_touch",
        "canonical_repo_key", "package_install_path", "local_only",
        "A install",
    )
    for token in required_strings:
        if token not in main_text:
            errors.append(f"main.c is missing preserved feature: {token}")

    catalog_text = catalog_c.read_text(encoding="utf-8")
    for token in ('"category"', '"downloads"', '"stars"', '"activity_score"',
                  '"install_as"', '"alias"', '"member"', '"variant"', '"local_only"',
                  '"archive_sha256"', 'sdmc:/iz2s/'):
        if token not in catalog_text:
            errors.append(f"catalog.c does not parse {token}")

    archive_text = archive_c.read_text(encoding="utf-8")
    if "member" not in archive_text:
        errors.append("archive.c does not support archive members")
    zip_text = zip_c.read_text(encoding="utf-8")
    if "member" not in zip_text:
        errors.append("zip.c does not support archive members")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store-src", type=Path, help="optional store/src source directory")
    parser.add_argument("--expected-version", default="2.4",
                        help="expected SW2 Store APP_VERSION")
    parser.add_argument("--expected-catalog-version", default="2.3.0")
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
