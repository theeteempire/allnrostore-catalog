#!/usr/bin/env python3
"""Discover new Switch 2 homebrew from GitHub owners already trusted by the catalog.

This is deliberately conservative. A repository is only considered when:
  * its owner is listed in discovery/sources.json (derived from verified catalog
    sources plus explicit additions),
  * the repository is public, not a fork, not archived, not disabled,
  * its name/description/topics contain an explicit Switch 2 signal,
  * no blocked pattern (games, dumps, keys, NAND, cores, ...) is present,
  * the latest stable release has a direct HTTPS .nro asset, and
  * that asset is downloaded and hashed to a real SHA-256.

Unknown developers are not added silently; they should arrive through a PR.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from community_sources import refresh
from auto_update import API, download_sha256, normalize, request  # noqa: E402
from build_catalog import (DISCOVERED, NAME_RE, OUT, SHA_RE, ROOT,  # noqa: E402
                           build, validate)

SOURCES = ROOT / "discovery" / "sources.json"
STATE = DISCOVERED / "discovered.json"


def as_text(value) -> str:
    return str(value or "")


def repo_text(repo: dict) -> str:
    topics = repo.get("topics") or []
    return " ".join([
        as_text(repo.get("name")),
        as_text(repo.get("description")),
        " ".join(as_text(topic) for topic in topics if isinstance(topic, str)),
    ])


def matches_signal(text: str, signals: list[str]) -> bool:
    lower = text.lower()
    return any(signal.lower() in lower for signal in signals)


def is_blocked(text: str, patterns: list[str]) -> bool:
    lower = text.lower()
    return any(pattern.lower() in lower for pattern in patterns)


def canonical_url(value: str) -> str:
    value = as_text(value).strip().lower()
    if value.endswith(".git"):
        value = value[:-4]
    return value.rstrip("/")


def safe_asset_name(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,126}\.nro", name,
                             re.IGNORECASE))


def guess_category(text: str) -> str:
    lower = text.lower()
    if any(word in lower for word in ("emulator", "emulate", "ppusssp", "melonds",
                                      "vita3k", "m g b a", "nes", "snes", "ps2")):
        return "emulator"
    if any(word in lower for word in ("media", "player", "video", "radio", "gallery",
                                      "stream", "iptv", "torrent")):
        return "media"
    if any(word in lower for word in ("network", "ftp", "browser", "chromium",
                                      "dns", "remote", "moonlight", "web")):
        return "network"
    if any(word in lower for word in ("launcher", "loader", "tool", "manager",
                                      "save", "menu", "homebrew")):
        return "system"
    return "other"


def list_repos(owner: str, maximum: int) -> list[dict]:
    repositories: list[dict] = []
    for endpoint in ("users", "orgs"):
        url = (f"{API}/{endpoint}/{urllib.parse.quote(owner)}/repos"
               f"?per_page={min(maximum, 100)}&sort=updated&direction=desc&type=owner")
        try:
            result = request(url)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        if isinstance(result, list):
            repositories.extend(item for item in result if isinstance(item, dict))
            break
    return repositories[:maximum]


def latest_stable_release(owner: str, repo: str) -> dict | None:
    try:
        release = request(f"{API}/repos/{urllib.parse.quote(owner)}/"
                          f"{urllib.parse.quote(repo)}/releases/latest")
    except Exception:  # noqa: BLE001 - a failed lookup must not stop discovery
        return None
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        return None
    return release


def make_name(repo_name: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", repo_name).strip("-._")[:63]
    if not base:
        return ""
    candidate = base
    suffix = 2
    while candidate.lower() in used:
        tail = f"-{suffix}"
        candidate = base[:63 - len(tail)] + tail
        suffix += 1
    return candidate


def make_entry(owner: str, repo: dict, release: dict, asset: dict,
               name: str) -> dict | None:
    tag = as_text(release.get("tag_name"))
    version = normalize(tag)[:31]
    asset_name = as_text(asset.get("name"))
    download_url = as_text(asset.get("browser_download_url"))
    if not version or not tag or not download_url.startswith("https://"):
        return None
    if not download_url.lower().startswith(f"https://github.com/{owner}/{as_text(repo.get('name'))}/releases/download/".lower()):
        return None
    if not download_url.lower().endswith(".nro") or not safe_asset_name(asset_name):
        return None
    try:
        sha = download_sha256(download_url)
    except Exception:  # noqa: BLE001 - never add an unverified asset
        return None
    if not SHA_RE.fullmatch(sha):
        return None
    description = as_text(repo.get("description")).strip()
    if not description:
        description = f"Switch 2 homebrew published by {owner} on GitHub."
    published_at = as_text(release.get("published_at"))
    try:
        published = int(dt.datetime.fromisoformat(
            published_at.replace("Z", "+00:00")).timestamp())
    except ValueError:
        published = 0
    entry = {
        "name": name,
        "title": as_text(repo.get("name") or name)[:95],
        "author": owner[:63],
        "description": description[:511],
        "url": as_text(repo.get("html_url"))[:511],
        "version": version,
        "release_tag": tag[:63],
        "asset": asset_name[:127],
        "download_url": download_url[:1023],
        "sha256": sha,
        "icon": f"https://github.com/{urllib.parse.quote(owner)}.png?size=200",
        "target": f"sdmc:/switch/{name}"[:255],
        "category": guess_category(repo_text(repo)),
        "stars": int(repo.get("stargazers_count") or 0),
        "downloads": int(asset.get("download_count") or 0),
    }
    if published:
        entry["published"] = str(published)
    if int(asset.get("size") or 0) > 0:
        entry["size"] = int(asset["size"])
    return entry


def load_state() -> list[dict]:
    if not STATE.is_file():
        return []
    data = json.loads(STATE.read_text(encoding="utf-8"))
    items = data.get("packages", []) if isinstance(data, dict) else data
    return [item for item in items if isinstance(item, dict)]


def main() -> int:
    config = json.loads(SOURCES.read_text(encoding="utf-8"))
    owners = [str(owner).strip().lower() for owner in config.get("owners", [])
              if str(owner).strip()]
    signals = [str(signal) for signal in config.get("signals", []) if str(signal)]
    blocked = [str(pattern) for pattern in config.get("blocked_patterns", [])
               if str(pattern)]
    per_owner = int(config.get("max_repos_per_owner", 100))
    max_new = int(config.get("max_new_per_run", 12))

    catalog = json.loads(OUT.read_text(encoding="utf-8"))
    state = load_state()
    seen_names = {as_text(item.get("name")).lower() for item in catalog.get("packages", []) + state}
    seen_urls = {canonical_url(as_text(item.get("url"))) for item in catalog.get("packages", [])}
    seen_urls.update(canonical_url(as_text(item.get("url"))) for item in state)
    seen_downloads = {
        as_text(item.get("download_url")).lower().rstrip("/")
        for item in catalog.get("packages", [])
    }
    seen_downloads.update(
        as_text(item.get("download_url")).lower().rstrip("/") for item in state
    )

    # Daily multi-source discovery; unknown owners are review-only. A community
    # list never authorizes an executable or supplies its installation URL.
    feeds = refresh()
    feed_repos: dict[str, set[str]] = {}
    for label, repositories in feeds.items():
        for repository in repositories:
            feed_repos.setdefault(repository, set()).add(label)
    unknown = sorted(repo for repo in feed_repos
                     if repo.split("/", 1)[0] not in owners
                     and f"https://github.com/{repo}" not in seen_urls)
    print(json.dumps({"community_sources": {k: len(v) for k, v in feeds.items()},
                      "untrusted_owner_review": unknown}, ensure_ascii=False))
    added: list[str] = []
    skipped: list[dict] = []
    for owner in owners:
        if len(added) >= max_new:
            break
        try:
            repositories = list_repos(owner, per_owner)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"owner": owner, "reason": type(exc).__name__})
            continue
        # Prefer community-listed repositories, even if they fall outside the
        # owner's most recently updated repositories.
        listed = sorted(repo for repo in feed_repos if repo.startswith(owner + "/"))
        known = {as_text(repo.get("full_name")).lower() for repo in repositories}
        for full_name in listed:
            if full_name in known or f"https://github.com/{full_name}" in seen_urls:
                continue
            try:
                repo = request(f"{API}/repos/{full_name}")
                if isinstance(repo, dict) and as_text(repo.get("full_name")).lower() == full_name:
                    repositories.append(repo)
            except Exception:
                continue
        repositories.sort(key=lambda repo: as_text(repo.get("full_name")).lower() not in feed_repos)
        for repo in repositories:
            if len(added) >= max_new:
                break
            if repo.get("fork") or repo.get("archived") or repo.get("disabled") or repo.get("private"):
                continue
            text = repo_text(repo)
            if not matches_signal(text, signals):
                continue
            if is_blocked(text, blocked):
                skipped.append({"repo": as_text(repo.get("full_name")),
                                "reason": "blocked keyword"})
                continue
            repo_url = as_text(repo.get("html_url"))
            if canonical_url(repo_url) in seen_urls:
                continue
            release = latest_stable_release(owner, as_text(repo.get("name")))
            if not release:
                continue
            assets = release.get("assets") or []
            candidates = [
                asset for asset in assets
                if isinstance(asset, dict)
                and safe_asset_name(as_text(asset.get("name")))
                and as_text(asset.get("browser_download_url")).startswith("https://")
            ]
            if len(candidates) != 1:
                skipped.append({"repo": as_text(repo.get("full_name")),
                                "reason": "no unique direct .nro asset"})
                continue
            name = make_name(as_text(repo.get("name")), seen_names)
            if not name or not NAME_RE.fullmatch(name):
                continue
            entry = None
            for asset in candidates:
                download = as_text(asset.get("browser_download_url")).lower().rstrip("/")
                if download in seen_downloads:
                    continue
                entry = make_entry(owner, repo, release, asset, name)
                if entry:
                    break
            if not entry:
                continue
            # Keep source provenance, and reject collisions with existing packages.
            entry["pin_asset"] = True
            entry["discovery_sources"] = sorted(feed_repos.get(as_text(repo.get("full_name")).lower(), set()))
            if validate(catalog.get("packages", []) + [x for x in state if x.get("name") not in {p.get("name") for p in catalog.get("packages", [])}] + [entry]):
                continue
            state.append(entry)
            seen_names.add(name.lower())
            seen_urls.add(canonical_url(entry["url"]))
            seen_downloads.add(entry["download_url"].lower().rstrip("/"))
            added.append(entry["name"])

    if added:
        DISCOVERED.mkdir(parents=True, exist_ok=True)
        document = {
            "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "policy": "Trusted-owner discovery; every entry has a downloaded and hashed direct .nro asset.",
            "packages": state,
        }
        STATE.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
        generated = build()
        errors = validate(generated.get("packages", []))
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        OUT.write_text(json.dumps(generated, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8", newline="\n")

    print(json.dumps({
        "added": added,
        "skipped": skipped[:40],
        "owners_scanned": len(owners),
        "discovered_total": len(state),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

