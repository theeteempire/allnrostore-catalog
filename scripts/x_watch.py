#!/usr/bin/env python3
"""Watch an X account for new release posts and verify the linked archive.

This is intentionally detection-only. Social posts are not treated as a
trustworthy package feed: a new post is recorded with its status ID and the
SHA-256 of the archive downloaded from the exact MediaFire link in the post.
Nothing in the catalog is changed by this script.

A human can then mirror the verified asset and update curated/packages.json.
The state file is committed by the auto-update workflow so every run knows
which post was already seen.

Usage:
    python scripts/x_watch.py
    python scripts/x_watch.py --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "x_watch_config.json"
STATE = ROOT / "x_watch_state.json"
UA = "sw2store-x-watch/1.0"

POST_RE = re.compile(
    r"\[[^\]]*\]\(https://x\.com/(?P<handle>[A-Za-z0-9_]+)/status/(?P<id>\d+)\)"
)
MEDIAFIRE_TITLE_RE = re.compile(r'title="(https://www\.mediafire\.com/file/[^"]+)"')
MEDIAFIRE_PLAIN_RE = re.compile(r"https://www\.mediafire\.com/file/[^\s)\"']+")
FILE_KEY_RE = re.compile(r"/file/([^/]+)/")
DIRECT_RE = re.compile(r'https://download[^\s"\'<>]+mediafire\.com/[^\s"\'<>]+')


def fetch_text(url: str, referer: str | None = None, timeout: int = 60) -> str:
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


def parse_posts(text: str) -> list[dict]:
    matches = list(POST_RE.finditer(text))
    posts: list[dict] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.start():end]
        mediafire = ""
        titled = MEDIAFIRE_TITLE_RE.search(chunk)
        if titled:
            mediafire = html.unescape(titled.group(1))
        else:
            plain = MEDIAFIRE_PLAIN_RE.search(chunk)
            if plain:
                mediafire = html.unescape(plain.group(0))
        posts.append({
            "handle": match.group("handle"),
            "status_id": match.group("id"),
            "status_url": f"https://x.com/{match.group('handle')}/status/{match.group('id')}",
            "text": chunk,
            "mediafire_url": mediafire,
        })
    return posts


def mediafire_direct(landing: str) -> str:
    page = fetch_text(landing)
    match = DIRECT_RE.search(page)
    if not match:
        raise RuntimeError("no direct download URL found on MediaFire page")
    return html.unescape(match.group(0))


def hash_mediafire_archive(landing: str) -> tuple[str, int]:
    direct = mediafire_direct(landing)
    digest = hashlib.sha256()
    size = 0
    headers = {"User-Agent": UA, "Referer": landing}
    request = urllib.request.Request(direct, headers=headers)
    with urllib.request.urlopen(request, timeout=300) as response:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            digest.update(block)
            size += len(block)
    return digest.hexdigest().lower(), size


def load_json(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="report detections without writing state")
    args = parser.parse_args()

    config = load_json(CONFIG, {})
    watchers = [w for w in config.get("watchers", []) if w.get("enabled", True)]
    if not watchers:
        print("X_WATCH: no enabled watchers")
        return 0

    reader = str(config.get("reader_template") or "https://r.jina.ai/https://x.com/{handle}")
    by_handle: dict[str, list[dict]] = {}
    for handle in sorted({str(w.get("handle") or "") for w in watchers if w.get("handle")}):
        url = reader.replace("{handle}", handle)
        try:
            text = fetch_text(url)
        except (urllib.error.URLError, OSError) as exc:
            print(f"X_WATCH: fetch failed for @{handle}: {exc}")
            continue
        if "Markdown Content" not in text:
            print(f"X_WATCH: unexpected reader response for @{handle}; skipping")
            continue
        by_handle[handle] = parse_posts(text)

    state = load_json(STATE, {"schema_version": 1, "watchers": {}})
    entries = state.setdefault("watchers", {})
    changed = False

    for watcher in watchers:
        wid = str(watcher.get("id") or watcher.get("package") or "")
        handle = str(watcher.get("handle") or "")
        phrases = [str(p).lower() for p in watcher.get("match", []) if p]
        if not wid or not handle or not phrases:
            print(f"X_WATCH: invalid watcher {wid or '?'}; skipping")
            continue

        candidates = [
            post for post in by_handle.get(handle, [])
            if all(phrase in post["text"].lower() for phrase in phrases)
            and post["mediafire_url"]
        ]
        if not candidates:
            print(f"X_WATCH[{wid}]: no matching post with a MediaFire link")
            continue

        # X status IDs are snowflakes: larger means newer.
        latest = max(candidates, key=lambda post: int(post["status_id"]))
        key_match = FILE_KEY_RE.search(latest["mediafire_url"])
        file_key = key_match.group(1) if key_match else ""
        fingerprint = f"{latest['status_id']}:{file_key}"

        previous = entries.get(wid, {})
        if previous.get("fingerprint") == fingerprint:
            print(f"X_WATCH[{wid}]: no new post ({fingerprint})")
            continue

        archive_sha: str | None = None
        archive_size: int | None = None
        if watcher.get("verify_archive", True):
            try:
                archive_sha, archive_size = hash_mediafire_archive(latest["mediafire_url"])
            except (urllib.error.URLError, OSError, RuntimeError) as exc:
                print(f"X_WATCH[{wid}]: detected {fingerprint} but verification failed: {exc}")
                continue

        record = {
            "fingerprint": fingerprint,
            "status_id": latest["status_id"],
            "status_url": latest["status_url"],
            "mediafire_url": latest["mediafire_url"],
            "file_key": file_key,
            "archive_sha256": archive_sha,
            "archive_size": archive_size,
            "detected_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        }
        if watcher.get("package"):
            record["catalog_package"] = watcher["package"]
        else:
            record["watch_only"] = True

        print(f"X_WATCH[{wid}]: NEW {fingerprint} sha256={archive_sha} bytes={archive_size}")
        if not args.dry_run:
            entries[wid] = record
            changed = True

    if changed:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"X_WATCH: wrote {STATE.name}")
    else:
        print("X_WATCH: no state changes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
