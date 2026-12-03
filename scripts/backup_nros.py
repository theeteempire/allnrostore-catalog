#!/usr/bin/env python3
"""Cache every direct .nro from catalog.json in backups/ and expose a mirror catalog.

Each release version is kept in backups/<name>/<version>/<asset>. The catalog at
backups/catalog.json points at the raw GitHub copies, so an app remains
installable even if its upstream release is hidden or deleted. Old versions are
kept until the configured size cap is reached; then the oldest versions that
are not in the current catalog are removed first.

Environment:
  SW2_MAX_BACKUP_BYTES  maximum total size of backups/ (default 1 GiB)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "catalog.json"
BACKUPS = ROOT / "backups"
MANIFEST = BACKUPS / "manifest.json"
MIRROR_CATALOG = BACKUPS / "catalog.json"
RAW_BASE = "https://raw.githubusercontent.com/theeteempire/sw2store-catalog/main/"
MAX_BYTES = int(os.environ.get("SW2_MAX_BACKUP_BYTES", str(1024 * 1024 * 1024)))
CHUNK = 1 << 20
WORKERS = 4
UA = {"User-Agent": "sw2store-nro-backup/1.0"}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_part(value: object, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]", "_", str(value or "")).strip("._")
    return (text or fallback)[:63]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, temp: Path) -> None:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=90) as response, temp.open("wb") as out:
        while True:
            block = response.read(CHUNK)
            if not block:
                break
            out.write(block)


def key_for(package: dict) -> str:
    return "|".join((
        safe_part(package.get("name"), "unknown"),
        safe_part(package.get("version"), "unknown"),
        safe_part(package.get("asset"), "unknown.nro"),
    ))


def rel_for(package: dict) -> str:
    return "/".join(key_for(package).split("|"))


def total_size(entries: dict) -> int:
    return sum(int(item.get("size") or 0) for item in entries.values())


def prune(entries: dict, protected: set[str]) -> list[str]:
    removed: list[str] = []
    while total_size(entries) > MAX_BYTES:
        victims = [item for item in entries.values() if item.get("key") not in protected]
        if not victims:
            print(f"WARNING: over {MAX_BYTES} bytes and no old version can be pruned", file=sys.stderr)
            break
        victim = min(victims, key=lambda e: (int(e.get("published") or 0), e.get("backed_at") or ""))
        path = BACKUPS / str(victim["path"])
        path.unlink(missing_ok=True)
        parent = path.parent
        while parent != BACKUPS and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        removed.append(victim["key"])
        del entries[victim["key"]]
    return removed


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")
    os.replace(temp, path)


def main() -> int:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.is_file() else {}
    entries = manifest.get("nros") if isinstance(manifest.get("nros"), dict) else {}
    packages = [p for p in catalog.get("packages", [])
                if isinstance(p, dict) and not p.get("local_only") and not p.get("member")
                and str(p.get("download_url") or "").lower().endswith(".nro")]

    def cache_one(package: dict) -> tuple[str, dict | None, str | None]:
        key = key_for(package)
        rel = rel_for(package)
        dest = BACKUPS / rel
        expected = str(package.get("sha256") or "").lower()
        if dest.is_file() and sha256_file(dest) == expected:
            return key, None, None
        temp = dest.with_name(dest.name + ".part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            download(str(package["download_url"]), temp)
            if sha256_file(temp) != expected:
                temp.unlink(missing_ok=True)
                return key, None, f"sha256 mismatch: {package.get('name')} {package.get('version')}"
            os.replace(temp, dest)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            temp.unlink(missing_ok=True)
            return key, None, f"{package.get('name')}: {type(exc).__name__}: {exc}"

        item = {
            "key": key,
            "name": str(package.get("name") or ""),
            "version": str(package.get("version") or ""),
            "asset": str(package.get("asset") or ""),
            "sha256": expected,
            "size": int(dest.stat().st_size),
            "published": int(package.get("published") or 0),
            "source_url": str(package.get("download_url") or ""),
            "backup_url": RAW_BASE + rel,
            "path": rel,
            "backed_at": now(),
        }
        return key, item, None

    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(cache_one, package) for package in packages]
        for future in as_completed(futures):
            _key, item, error = future.result()
            if item:
                entries[item["key"]] = item
            if error:
                errors.append(error)

    protected = {key_for(p) for p in packages}
    removed = prune(entries, protected)

    mirrored = []
    for package in catalog.get("packages", []):
        item = entries.get(key_for(package))
        if not item:
            continue
        path = BACKUPS / str(item["path"])
        if not path.is_file() or sha256_file(path) != str(package.get("sha256") or "").lower():
            continue
        clone = dict(package)
        clone["download_url"] = item["backup_url"]
        mirrored.append(clone)

    write_json(MANIFEST, {
        "schema_version": 1,
        "updated_at": now(),
        "max_bytes": MAX_BYTES,
        "total_bytes": total_size(entries),
        "cached_count": len(entries),
        "catalog_count": len(catalog.get("packages", [])),
        "pruned": removed,
        "failures": errors,
        "nros": dict(sorted(entries.items())),
    })
    write_json(MIRROR_CATALOG, {
        "schema_version": 1,
        "catalog_version": "backup-mirror-1.0",
        "updated_at": now(),
        "count": len(mirrored),
        "description": "SW2 Store mirror: NROs cached in this repository; install still requires kaiHEN and official firmware only.",
        "packages": mirrored,
    })

    print(f"CACHED {len(entries)} nros, {total_size(entries)} bytes, mirrored={len(mirrored)}, pruned={len(removed)}")
    for error in errors:
        print("FAIL " + error, file=sys.stderr)
    return 0 if len(mirrored) == len(packages) else 1


if __name__ == "__main__":
    sys.exit(main())
