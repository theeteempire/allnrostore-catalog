#!/usr/bin/env python3
"""Merge curated + community package files into the SW2 Store catalog.

Validation is evidence-based. Ordinary entries must point at one direct HTTPS
NRO asset with a real lowercase SHA-256. Archive-backed entries point at one
HTTPS archive, name the exact NRO member, and carry both the archive digest and
the extracted member digest. Local-only entries have no downloadable asset and
are shown for visibility only. No games, dumps, keys, BIOS or NAND content are
accepted.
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
VARIANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
ARCHIVE_RE = re.compile(r"\.(zip|tar|tar\.gz|tgz|tar\.xz|txz)$", re.IGNORECASE)
BASE_REQUIRED = ("name", "url")
DISTRIBUTION_REQUIRED = ("release_tag", "asset", "download_url", "sha256")
CATEGORIES = ("system", "emulator", "media", "network", "ports", "other")
CATEGORY_TITLES = {
    "system": "System",
    "emulator": "Emulators",
    "media": "Media",
    "network": "Network",
    "ports": "Ports",
    "other": "Other",
}


def normalize_url(value: str) -> str:
    value = str(value or "").strip().lower()
    if value.endswith(".git"):
        value = value[:-4]
    return value.rstrip("/")


def safe_member(value: str) -> bool:
    value = str(value or "")
    if not value or value.startswith("/") or value.startswith("\\"):
        return False
    if ".." in value or "\\" in value or ":" in value:
        return False
    return value.lower().endswith(".nro") or value.lower().endswith(".nso")


def safe_sd_path(value: str) -> bool:
    value = str(value or "")
    if not value.startswith("sdmc:/") or value in {"sdmc:/", "sdmc:"}:
        return False
    if ".." in value or "\\" in value or "//" in value:
        return False
    return True


def safe_target(value: str) -> bool:
    value = str(value or "")
    if value in {"sdmc:/", "sdmc:/switch"}:
        return True
    if not safe_sd_path(value):
        return False
    if value.startswith("sdmc:/kaihen/plugins/"):
        return bool(re.fullmatch(r"sdmc:/kaihen/plugins/[a-z][a-z0-9_-]{0,47}", value))
    return value.startswith("sdmc:/switch/") or value.startswith("sdmc:/iz2s/")


def safe_install_as(value: str) -> bool:
    value = str(value or "")
    if "/" in value or "\\" in value:
        return safe_sd_path(value) and value.lower().endswith(".nro")
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,126}\.nro", value, re.IGNORECASE))


def derived_path(package: dict) -> str:
    alias = str(package.get("alias") or "")
    if alias:
        return alias.rstrip("/").lower()
    install_as = str(package.get("install_as") or "")
    if install_as.startswith("sdmc:/"):
        return install_as.rstrip("/").lower()
    target = str(package.get("target") or "").rstrip("/")
    if target in {"sdmc:", ""}:
        target = "sdmc:/switch"
    basename = install_as or str(package.get("member") or package.get("asset") or "")
    basename = basename.rsplit("/", 1)[-1]
    is_plugin = str(package.get("kind") or package.get("type") or "").lower() in {"kaihen-plugin", "kaihen_plugin"}
    if not basename.lower().endswith(".nro") and not (is_plugin and basename.lower().endswith(".nso")):
        return ""
    return f"{target}/{basename}".lower()


BACKUP_RELEASE = "https://github.com/theeteempire/sw2store-backups/releases/download/nro-archive/"


def _slug(value: object, fallback: str, limit: int = 60) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("._")
    return (text or fallback)[:limit]


def backup_asset_name(package: dict) -> str:
    """Mirror of scripts/archive_nros.py::asset_name in the backup repository."""
    return "__".join((
        _slug(package.get("name"), "unknown", 48),
        _slug(package.get("version"), "unknown", 24),
        _slug(package.get("asset"), "app.nro", 64),
    ))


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
    seen: dict[str, str] = {}

    def claim(key: str, value: str, label: str, message: str) -> None:
        if not value:
            return
        owner = seen.get(key)
        if owner and owner != label:
            errors.append(f"{label}: {message} (already used by {owner})")
        else:
            seen[key] = label

    for index, package in enumerate(entries):
        label = package.get("name", f"#{index}")
        for key in BASE_REQUIRED:
            if not isinstance(package.get(key), str) or not package[key]:
                errors.append(f"{label}: missing {key}")
        name = package.get("name", "")
        if not NAME_RE.fullmatch(name):
            errors.append(f"{label}: invalid name")
        claim("name:" + name.lower(), name, label, "duplicate name")
        claim("title:" + str(package.get("title", "")).strip().lower(),
              name, label, "duplicate display name")

        local_only = package.get("local_only") is True
        member = str(package.get("member") or "")
        download = str(package.get("download_url") or "")
        asset = str(package.get("asset") or "")
        sha = str(package.get("sha256") or "")
        variant = str(package.get("variant") or "")
        kind = str(package.get("kind") or package.get("type") or "")
        is_plugin = kind.lower() in {"kaihen-plugin", "kaihen_plugin"}
        plugin_name = str(package.get("plugin_name") or "")
        if is_plugin:
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", plugin_name):
                errors.append(f"{label}: kaihen plugin_name invalid")
            expected_target = f"sdmc:/kaihen/plugins/{plugin_name}"
            if str(package.get("target") or "").lower() != expected_target:
                errors.append(f"{label}: kaihen plugin target must be {expected_target}")
            if "atmosphere/" in download.lower() or "atmosphere/" in asset.lower():
                errors.append(f"{label}: kaihen plugin rejects Atmosphere paths")
            if asset.lower().endswith(".elf") or member.lower().endswith(".elf"):
                errors.append(f"{label}: kaihen plugin rejects .elf")
            if "switch 1 only" in str(package.get("description") or "").lower():
                errors.append(f"{label}: kaihen plugin rejects Switch 1 only")
            if member and not member.lower().endswith(".nso"):
                errors.append(f"{label}: kaihen plugin member must be .nso")
            if not member and not download.lower().endswith(".nso"):
                errors.append(f"{label}: kaihen plugin download must be .nso or archive with .nso member")
            if member and not str(package.get("archive_sha256") or ""):
                errors.append(f"{label}: kaihen plugin member requires archive_sha256")

        if not local_only:
            for key in DISTRIBUTION_REQUIRED:
                if not isinstance(package.get(key), str) or not package[key]:
                    errors.append(f"{label}: missing {key}")
            if member and not ARCHIVE_RE.search(download):
                errors.append(f"{label}: member requires an archive download_url")
            if member and not safe_member(member):
                errors.append(f"{label}: invalid archive member")
            if not member and not download.lower().endswith(".nro") and not is_plugin:
                errors.append(f"{label}: download_url is not a direct .nro")
            if member and not str(package.get("archive_sha256") or ""):
                errors.append(f"{label}: member requires archive_sha256")
        else:
            for key in DISTRIBUTION_REQUIRED:
                if package.get(key) and not isinstance(package.get(key), str):
                    errors.append(f"{label}: {key} must be a string")
            if download:
                errors.append(f"{label}: local_only cannot have a download_url")
            if member:
                errors.append(f"{label}: local_only cannot have an archive member")

        for key in ("url", "download_url", "icon"):
            value = package.get(key)
            if value and not str(value).startswith("https://"):
                errors.append(f"{label}: {key} is not HTTPS")
        if not SHA_RE.fullmatch(sha):
            errors.append(f"{label}: sha256 must be 64 lowercase hex characters")
        archive_sha = str(package.get("archive_sha256") or "")
        if archive_sha and not SHA_RE.fullmatch(archive_sha):
            errors.append(f"{label}: archive_sha256 must be 64 lowercase hex characters")
        if asset and ("/" in asset or "\\" in asset or ":" in asset or ".." in asset):
            errors.append(f"{label}: invalid asset filename")
        if variant and not VARIANT_RE.fullmatch(variant):
            errors.append(f"{label}: invalid variant")
        if "target" in package and not safe_target(str(package.get("target") or "")):
            errors.append(f"{label}: target must be a safe SD path")
        install_as = str(package.get("install_as") or "")
        if install_as and not safe_install_as(install_as):
            errors.append(f"{label}: invalid install_as")
        alias = str(package.get("alias") or "")
        if alias and (not safe_sd_path(alias) or not alias.lower().endswith(".nro")):
            errors.append(f"{label}: invalid alias")
        if package.get("protected") not in (None, True, False):
            errors.append(f"{label}: protected must be a boolean")

        category = package.get("category", "other")
        if category not in CATEGORIES:
            errors.append(f"{label}: category must be one of {', '.join(CATEGORIES)}")
        for key, limit in (
            ("title", 95), ("author", 63), ("description", 511),
            ("version", 31), ("release_tag", 63), ("download_url", 1023),
            ("source", 31), ("category", 31), ("member", 255),
            ("install_as", 511), ("alias", 511), ("variant", 63),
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

        canonical = normalize_url(package.get("url"))
        variant_key = variant.lower()
        claim("repo:" + canonical + "|" + variant_key, name, label,
              "duplicate canonical repository URL for this variant")
        # Local-only entries have no asset URL; an empty key would make every
        # such entry look like the same duplicate.
        if download:
            claim("asset:" + normalize_url(download) + "|" + variant_key, name, label,
                  "duplicate direct asset URL for this variant")
        claim("sha:" + sha + "|" + variant_key, name, label,
              "duplicate source hash for this variant")
        if archive_sha:
            claim("archive:" + archive_sha + "|" + variant_key, name, label,
                  "duplicate archive hash for this variant")
        path = derived_path(package)
        # Local-only/reference entries have no derived install path. An empty
        # path must not make every such entry look like the same duplicate.
        if path:
            claim("path:" + path, name, label, "duplicate SD install path")
        if alias:
            claim("alias:" + alias.rstrip("/").lower(), name, label, "duplicate alias")
        if install_as.startswith("sdmc:/"):
            claim("install_as:" + install_as.rstrip("/").lower(), name, label,
                  "duplicate install_as path")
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
        download = str(package.get("download_url") or "")
        if (download.lower().endswith(".nro") and not package.get("local_only")
                and not package.get("member")):
            package["backup_url"] = BACKUP_RELEASE + backup_asset_name(package)
    entries.sort(key=lambda item: (
        CATEGORIES.index(str(item.get("category", "other"))),
        str(item.get("title", item["name"])).lower(),
    ))
    return {
        "schema_version": 1,
        "catalog_version": "2.3.0",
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
