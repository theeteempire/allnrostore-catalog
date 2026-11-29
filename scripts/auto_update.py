#!/usr/bin/env python3
"""Continuously search upstream GitHub releases and refresh SW2 Store entries.

For every package whose URL is a GitHub repository, the latest stable release
is queried. If its tag changed and the release has a direct .nro asset, the
catalog entry is updated with the verified SHA-256. Assets without a published
digest are downloaded once and hashed locally; nothing is trusted blind.

Run by .github/workflows/auto-update.yml every 6 hours.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import build, validate, OUT, CURATED, COMMUNITY  # noqa: E402

API = "https://api.github.com"
TOKEN = os.environ.get("GITHUB_TOKEN", "")


def request(url: str) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "sw2store-catalog-bot/2.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


def download_sha256(url: str) -> str:
    headers = {"User-Agent": "sw2store-catalog-bot/2.0"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=180) as response:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest().lower()


def repo_parts(url: str):
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    return (parts[0], parts[1]) if len(parts) >= 2 else None


def normalize(tag: str) -> str:
    tag = str(tag or "").strip()
    return tag[1:] if tag.startswith("v") else tag


def sync_source_fields(updates: dict[str, dict]) -> set[str]:
    """Write verified upstream changes back to curated/community source files.

    catalog.json is a generated output. Leaving updates only in that file makes
    `build_catalog.py --check` fail and lets the next build revert the versions.
    """
    applied: set[str] = set()
    for folder in (CURATED, COMMUNITY):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("packages", []) if isinstance(data, dict) else data
            dirty = False
            for item in items:
                name = str(item.get("name", ""))
                if name in updates:
                    item.update(updates[name])
                    applied.add(name)
                    dirty = True
            if dirty:
                path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n",
                )
    return applied


def main() -> int:
    catalog = json.loads(OUT.read_text(encoding="utf-8"))
    changed = []
    skipped = []
    updates: dict[str, dict] = {}

    for package in catalog.get("packages", []):
        parts = repo_parts(str(package.get("url", "")))
        if not parts:
            skipped.append((package.get("name"), "not a GitHub repository"))
            continue
        owner, repo = parts
        try:
            release = request(f"{API}/repos/{owner}/{repo}/releases/latest")
        except urllib.error.HTTPError as exc:
            skipped.append((package.get("name"), f"HTTP {exc.code}"))
            continue
        except Exception as exc:  # noqa: BLE001
            skipped.append((package.get("name"), type(exc).__name__))
            continue

        tag = str(release.get("tag_name") or "")
        if normalize(tag) == normalize(package.get("release_tag", "")):
            continue
        if release.get("draft") or release.get("prerelease"):
            skipped.append((package.get("name"), "prerelease"))
            continue

        assets = [
            asset for asset in release.get("assets", [])
            if str(asset.get("name", "")).lower().endswith(".nro")
        ]
        if not assets:
            skipped.append((package.get("name"), "no direct .nro asset"))
            continue
        preferred = [asset for asset in assets if asset.get("name") == package.get("asset")]
        asset = (preferred or assets)[0]

        declared = str(asset.get("digest") or "").lower()
        if declared.startswith("sha256:"):
            sha = declared.split(":", 1)[1].strip().lower()
        else:
            try:
                sha = download_sha256(str(asset.get("browser_download_url") or ""))
            except Exception as exc:  # noqa: BLE001
                skipped.append((package.get("name"), f"hash failed: {type(exc).__name__}"))
                continue
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            skipped.append((package.get("name"), "invalid SHA-256"))
            continue

        fields = {
            "version": normalize(tag)[:31],
            "release_tag": tag[:63],
            "asset": str(asset.get("name"))[:127],
            "download_url": str(asset.get("browser_download_url"))[:1023],
            "sha256": sha,
            "size": int(asset.get("size") or 0),
            "published": int(dt.datetime.fromisoformat(
                str(release.get("published_at", "1970-01-01T00:00:00Z")).replace("Z", "+00:00")
            ).timestamp()),
        }
        package.update(fields)
        name = str(package.get("name", ""))
        updates[name] = fields
        changed.append(name)

    errors = validate(catalog.get("packages", []))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    if changed:
        applied = sync_source_fields(updates)
        missing = [name for name in changed if name not in applied]
        if missing:
            print(f"ERROR: updated packages missing from source files: {missing}", file=sys.stderr)
            return 1
        # Regenerate from the corrected source files so source and output agree.
        catalog = build()
        errors = validate(catalog.get("packages", []))
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        OUT.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8", newline="\n")

    print(json.dumps({
        "updated": changed,
        "skipped": skipped,
        "total": len(catalog.get("packages", [])),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
