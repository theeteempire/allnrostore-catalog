#!/usr/bin/env python3
"""Continuously search upstream GitHub releases and refresh SW2 Store entries.

For every downloadable package whose URL is a GitHub repository, the latest
stable release is queried. Direct NRO assets and archive members are both
supported: archives are downloaded once, hashed, opened locally, and the exact
NRO member is hashed separately. Nothing is trusted blind. Local-only entries
are never auto-updated.

Run by .github/workflows/auto-update.yml at minutes 0/20/40 of each hour.
The workflow keeps at most one successful check every 55 minutes; manual
dispatches bypass that guard.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import (build, validate, OUT, CURATED, COMMUNITY,  # noqa: E402
                           DISCOVERED, ARCHIVE_RE)

API = "https://api.github.com"
TOKEN = os.environ.get("GITHUB_TOKEN", "")
ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "auto_update_status.json"
MIN_INTERVAL_MINUTES = 55
SCHEDULE_MINUTES = (0, 20, 40)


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
    req = urllib.request.Request(url, headers=headers)
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=180) as response:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest().lower()


def download_archive_member_sha256(url: str, member: str) -> tuple[str, str, int]:
    """Return (archive digest, member digest, archive size), all verified.

    Archives are downloaded to a temporary file, hashed, then opened locally.
    The member name is honoured exactly after normalising a leading './'.
    """
    wanted = str(member or "").strip().lstrip("./")
    if not wanted or ".." in wanted:
        raise ValueError("invalid archive member")
    with tempfile.TemporaryDirectory(prefix="sw2store-") as folder:
        archive = Path(folder) / "asset"
        digest = hashlib.sha256()
        request_obj = urllib.request.Request(url, headers={"User-Agent": "sw2store-catalog-bot/2.0"})
        with urllib.request.urlopen(request_obj, timeout=300) as response, archive.open("wb") as out:
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                digest.update(block)
                out.write(block)
        archive_sha = digest.hexdigest().lower()
        size = archive.stat().st_size
        member_digest = hashlib.sha256()
        found = False
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as container:
                for info in container.infolist():
                    name = info.filename.lstrip("./")
                    if name == wanted and not info.is_dir():
                        with container.open(info) as source:
                            while True:
                                block = source.read(1 << 20)
                                if not block:
                                    break
                                member_digest.update(block)
                        found = True
                        break
        else:
            with tarfile.open(archive, "r:*") as container:
                for info in container.getmembers():
                    name = info.name.lstrip("./")
                    if name == wanted and info.isfile():
                        source = container.extractfile(info)
                        if source is None:
                            continue
                        with source:
                            while True:
                                block = source.read(1 << 20)
                                if not block:
                                    break
                                member_digest.update(block)
                        found = True
                        break
        if not found:
            raise ValueError(f"archive member not found: {member}")
        return archive_sha, member_digest.hexdigest().lower(), size


def repo_parts(url: str):
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    return (parts[0], parts[1]) if len(parts) >= 2 else None


def normalize(tag: str) -> str:
    tag = str(tag or "").strip()
    return tag[1:] if tag.startswith("v") else tag


def activity_score(downloads: int | None, stars: int, published: int,
                   source: str) -> int:
    """Transparent 0-100 activity score. It is not a quality or usage count."""
    score = 25  # Verified direct .nro with SHA-256.
    if downloads and downloads > 0:
        score += min(25, int(math.log10(downloads + 1) * 8))
    if stars > 0:
        score += min(20, int(math.log10(stars + 1) * 7))
    age_days = max(0, (int(dt.datetime.now(dt.timezone.utc).timestamp()) - published) // 86400)
    if age_days <= 30:
        score += 20
    elif age_days <= 90:
        score += 15
    elif age_days <= 180:
        score += 10
    elif age_days <= 365:
        score += 5
    if source == "Curated":
        score += 10
    elif source in {"Community", "Discovered"}:
        score += 5
    return max(0, min(100, score))


def repo_metrics(package: dict, owner: str, repo: str, release: dict,
                 repo_cache: dict[str, dict]) -> dict:
    key = f"{owner}/{repo}".lower()
    info = repo_cache.get(key)
    if info is None:
        info = request(f"{API}/repos/{urllib.parse.quote(owner)}/"
                       f"{urllib.parse.quote(repo)}")
        repo_cache[key] = info
    stars = max(0, int(info.get("stargazers_count") or 0))
    wanted_name = str(package.get("asset") or "")
    wanted_url = str(package.get("download_url") or "").lower().rstrip("/")
    downloads: int | None = None
    for asset in release.get("assets", []):
        if not isinstance(asset, dict):
            continue
        if (wanted_name and str(asset.get("name")) == wanted_name) or (
            wanted_url and str(asset.get("browser_download_url")).lower().rstrip("/") == wanted_url
        ):
            downloads = max(0, int(asset.get("download_count") or 0))
            break
    try:
        published = int(dt.datetime.fromisoformat(
            str(release.get("published_at", "1970-01-01T00:00:00Z")).replace("Z", "+00:00")
        ).timestamp())
    except ValueError:
        published = 0
    fields = {
        "stars": stars,
        "activity_score": activity_score(downloads, stars, published,
                                         str(package.get("source") or "")),
    }
    if downloads is not None:
        fields["downloads"] = downloads
    return fields


def sync_source_fields(updates: dict[str, dict]) -> set[str]:
    """Write verified upstream changes back to curated/community source files.

    catalog.json is a generated output. Leaving updates only in that file makes
    `build_catalog.py --check` fail and lets the next build revert the versions.
    """
    applied: set[str] = set()
    for folder in (CURATED, COMMUNITY, DISCOVERED):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("packages", []) if isinstance(data, dict) else data
            dirty = False
            for item in items:
                name = str(item.get("name", ""))
                if name in updates:
                    applied.add(name)
                    for key, value in updates[name].items():
                        if item.get(key) != value:
                            item[key] = value
                            dirty = True
            if dirty:
                path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n",
                )
    return applied


def parse_timestamp(value: str) -> dt.datetime | None:
    """Parse an ISO-8601 UTC timestamp; return None when unusable."""
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def last_success_time() -> dt.datetime | None:
    """Read the last successful run from the generated status file."""
    if not STATUS.is_file():
        return None
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return parse_timestamp(data.get("last_successful_run", ""))


def force_run() -> bool:
    """Manual dispatch and explicit local override bypass the interval guard."""
    return (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            or os.environ.get("AUTO_UPDATE_FORCE") == "1")


def guard(now_dt: dt.datetime) -> dict | None:
    """Return a skip payload when a recent success makes this run redundant."""
    if force_run():
        return None
    last = last_success_time()
    if last is None:
        return None
    elapsed = (now_dt - last).total_seconds()
    if elapsed < MIN_INTERVAL_MINUTES * 60:
        return {
            "skipped": "recent successful update",
            "last_successful_run": last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "next_eligible_at": (
                last + dt.timedelta(minutes=MIN_INTERVAL_MINUTES)
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "minimum_interval_minutes": MIN_INTERVAL_MINUTES,
        }
    return None


def write_status(now_dt: dt.datetime, catalog: dict, changed: list[str],
                 metric_changed: list[str]) -> dict:
    """Write the generated health/status file after a successful check."""
    stamp = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    status = {
        "last_successful_run": stamp,
        "last_checked_at": stamp,
        "catalog_sha256": hashlib.sha256(OUT.read_bytes()).hexdigest().lower(),
        "package_count": len(catalog.get("packages", [])),
        "updated_packages": changed,
        "metrics_updated": metric_changed,
        "trigger": os.environ.get("GITHUB_EVENT_NAME", "local"),
        "schedule_minutes": list(SCHEDULE_MINUTES),
        "minimum_interval_minutes": MIN_INTERVAL_MINUTES,
    }
    STATUS.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8", newline="\n")
    return status


def main() -> int:
    now_dt = dt.datetime.now(dt.timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    skip = guard(now_dt)
    if skip:
        print(json.dumps(skip, ensure_ascii=False, indent=2))
        return 0

    catalog = json.loads(OUT.read_text(encoding="utf-8"))
    changed: list[str] = []
    metric_changed: list[str] = []
    skipped: list[tuple[str, str]] = []
    updates: dict[str, dict] = {}
    repo_cache: dict[str, dict] = {}

    for package in catalog.get("packages", []):
        name = str(package.get("name", ""))
        if package.get("local_only"):
            skipped.append((name, "local-only; no verified download"))
            continue
        parts = repo_parts(str(package.get("url", "")))
        if not parts:
            skipped.append((name, "not a GitHub repository"))
            continue
        owner, repo = parts
        try:
            release = request(f"{API}/repos/{owner}/{repo}/releases/latest")
        except urllib.error.HTTPError as exc:
            skipped.append((name, f"HTTP {exc.code}"))
            continue
        except Exception as exc:  # noqa: BLE001
            skipped.append((name, type(exc).__name__))
            continue

        tag = str(release.get("tag_name") or "")
        if release.get("draft") or release.get("prerelease"):
            skipped.append((name, "prerelease"))
            continue

        try:
            metrics = repo_metrics(package, owner, repo, release, repo_cache)
        except Exception as exc:  # noqa: BLE001
            skipped.append((name, f"metrics: {type(exc).__name__}"))
            metrics = None
        if metrics:
            comparable = {key: value for key, value in metrics.items()
                          if key != "metrics_at"}
            if any(package.get(key) != value for key, value in comparable.items()):
                metrics["metrics_at"] = now
                updates.setdefault(name, {}).update(metrics)
                metric_changed.append(name)

        if normalize(tag) == normalize(package.get("release_tag", "")):
            continue

        member = str(package.get("member") or "")
        if member:
            wanted = str(package.get("asset") or "")
            assets = [
                asset for asset in release.get("assets", [])
                if ARCHIVE_RE.search(str(asset.get("name", "")))
            ]
            if wanted:
                assets = [asset for asset in assets if str(asset.get("name")) == wanted] or assets
            if not assets:
                skipped.append((name, "no archive asset"))
                continue
            asset = assets[0]
            try:
                archive_sha, sha, downloaded_size = download_archive_member_sha256(
                    str(asset.get("browser_download_url") or ""), member)
            except Exception as exc:  # noqa: BLE001
                skipped.append((name, f"archive hash failed: {type(exc).__name__}"))
                continue
        else:
            assets = [
                asset for asset in release.get("assets", [])
                if str(asset.get("name", "")).lower().endswith(".nro")
            ]
            if not assets:
                skipped.append((name, "no direct .nro asset"))
                continue
            preferred = [asset for asset in assets if asset.get("name") == package.get("asset")]
            if not preferred and (package.get("pin_asset") or len(assets) != 1):
                skipped.append((name, "ambiguous or missing pinned asset"))
                continue
            asset = (preferred or assets)[0]
            declared = str(asset.get("digest") or "").lower()
            if declared.startswith("sha256:"):
                sha = declared.split(":", 1)[1].strip().lower()
            else:
                try:
                    sha = download_sha256(str(asset.get("browser_download_url") or ""))
                except Exception as exc:  # noqa: BLE001
                    skipped.append((name, f"hash failed: {type(exc).__name__}"))
                    continue
            archive_sha = ""
            downloaded_size = 0
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            skipped.append((name, "invalid SHA-256"))
            continue
        if archive_sha and len(archive_sha) != 64:
            skipped.append((name, "invalid archive SHA-256"))
            continue

        fields = {
            "version": normalize(tag)[:31],
            "release_tag": tag[:63],
            "asset": str(asset.get("name"))[:127],
            "download_url": str(asset.get("browser_download_url"))[:1023],
            "sha256": sha,
            "size": int(asset.get("size") or downloaded_size or 0),
            "published": int(dt.datetime.fromisoformat(
                str(release.get("published_at", "1970-01-01T00:00:00Z")).replace("Z", "+00:00")
            ).timestamp()),
        }
        if not member:
            fields["size_bytes"] = fields["size"]
            if "display_version" in package or name == "allnrostore":
                fields["display_version"] = fields["version"]
        if archive_sha:
            fields["archive_sha256"] = archive_sha
        package.update(fields)
        updates.setdefault(name, {}).update(fields)
        changed.append(name)

    errors = validate(catalog.get("packages", []))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    if updates:
        applied = sync_source_fields(updates)
        missing = [name for name in updates if name not in applied]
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

    status = write_status(now_dt, catalog, changed, metric_changed)
    print(json.dumps({
        "updated": changed,
        "metrics_updated": metric_changed,
        "skipped": skipped,
        "total": len(catalog.get("packages", [])),
        "status": status,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

