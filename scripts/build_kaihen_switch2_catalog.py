"""Build a Switch-2-only brewstore catalog from the KaiUpdater verified catalog.

KaiUpdater publishes a well-maintained Switch 2 catalog, but its package schema
uses a nested ``asset`` object, which SW2 Store cannot parse. This generator
projects the verified fields into the SW2 Store catalog schema without inventing
any values, and excludes protected console paths and prohibited content terms.

Output: switch2-kaihen-catalog.json at the repository root.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from urllib.request import urlopen

SOURCE_URL = "https://raw.githubusercontent.com/thedavidweng/KaiUpdater/main/catalog/v1/catalog.json"
OUTPUT = Path(__file__).resolve().parents[1] / "switch2-kaihen-catalog.json"

PROTECTED_TARGETS = {
    "sdmc:/hbmenu.nro",
    "sdmc:/switch/hbmenu.nro",
    "sdmc:/switch/ounceshell/ounceshell.nro",
    "sdmc:/switch/sw2transfer/sw2transfer.nro",
    "sdmc:/switch/sw2store/sw2store.nro",
}
BLOCKED = re.compile(
    r"(?i)(?:^|[^a-z0-9])(?:prod\.keys|nsp|nca|xci|xcz|nup|rom|roms|cheat|cheats|"
    r"dump|dumps|firmware|bios|nand|lockpick)(?:$|[^a-z0-9])"
)
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def safe_relative(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path or ":" in path:
        return False
    for part in path.split("/"):
        if not part or len(part) > 255 or part == "..":
            return False
        if any(ord(char) < 0x20 or ord(char) == 0x7F or char in '*?"<>|' for char in part):
            return False
    return True


def published_epoch(text: str) -> int | None:
    if not text:
        return None
    try:
        value = dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        return int(value.timestamp())
    except ValueError:
        return None


def build() -> dict:
    with urlopen(SOURCE_URL, timeout=120) as response:
        source = json.loads(response.read().decode("utf-8"))
    if source.get("schema_version") != 1:
        raise RuntimeError("unsupported KaiUpdater catalog schema")
    packages = source.get("packages")
    if not isinstance(packages, list) or not packages:
        raise RuntimeError("KaiUpdater catalog has no packages")

    output: list[dict] = []
    seen_names: set[str] = set()
    seen_urls: set[str] = set()
    skipped = {"not_switch2": 0, "not_direct_nro": 0, "protected": 0, "blocked": 0, "invalid": 0, "duplicate": 0}

    for item in packages:
        if item.get("platform") != "switch2":
            skipped["not_switch2"] += 1
            continue
        asset = item.get("asset") or {}
        name = str(item.get("package_id") or "")
        asset_name = str(asset.get("name") or "")
        download_url = str(asset.get("download_url") or "")
        release_tag = str(item.get("release_tag") or "")
        repo_url = str(item.get("canonical_repo_url") or "")
        rel_target = str(item.get("default_target_rel") or "")
        digest = str(asset.get("sha256") or "")
        combined = " ".join(
            str(item.get(key) or "")
            for key in ("package_id", "title", "repo_slug", "release_title", "release_tag")
        ) + " " + asset_name
        if item.get("install_type") != "nro" or not asset_name.lower().endswith(".nro"):
            skipped["not_direct_nro"] += 1
            continue
        if BLOCKED.search(combined):
            skipped["blocked"] += 1
            continue

        target = "sdmc:/" + rel_target
        if target.lower() in PROTECTED_TARGETS or "sw2store" in target.lower():
            skipped["protected"] += 1
            continue
        if (
            not SAFE_NAME.match(name)
            or len(name) > 63
            or not SHA256.match(digest)
            or not download_url.startswith("https://")
            or not download_url.lower().endswith(".nro")
            or not repo_url.startswith("https://")
            or not release_tag
            or len(release_tag) > 63
            or "/" in asset_name
            or "\\" in asset_name
            or ":" in asset_name
            or ".." in asset_name
            or len(asset_name) > 127
            or not rel_target.startswith("switch/")
            or not rel_target.lower().endswith(".nro")
            or len(target) > 255
            or not safe_relative(rel_target)
            or len(download_url) > 1023
            or len(repo_url) > 511
        ):
            skipped["invalid"] += 1
            continue
        if name in seen_names or download_url in seen_urls:
            skipped["duplicate"] += 1
            continue
        seen_names.add(name)
        seen_urls.add(download_url)

        title = str(item.get("title") or name)[:95]
        published = published_epoch(str(item.get("published_at") or ""))
        entry = {
            "name": name,
            "title": title,
            "author": str(item.get("author") or "Unknown")[:63],
            "description": ("Switch 2 homebrew verified by KaiUpdater (upstream: "
                            + str(item.get("repo_slug") or "unknown") + ").")[:511],
            "version": (str(item.get("nacp_version") or release_tag))[:31],
            "url": repo_url,
            "asset": asset_name,
            "sha256": digest.lower(),
            "download_url": download_url,
            "release_tag": release_tag,
            "size": int(asset.get("size") or 0),
            "target": target,
            "source": "KaiUpdater",
        }
        if published is not None:
            entry["published"] = published
        output.append(entry)

    output.sort(key=lambda entry: entry["name"])
    result = {
        "schema_version": 1,
        "count": len(output),
        "generated_from": SOURCE_URL,
        "source_generated_at": source.get("generated_at"),
        "packages": output,
    }
    blob = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(blob) > 1024 * 1024:
        raise RuntimeError("generated catalog exceeds SW2 Store size limit")
    parsed = json.loads(blob.decode("utf-8"))
    if parsed["count"] != len(parsed["packages"]):
        raise RuntimeError("generated count mismatch")
    print(
        "packages={} bytes={} skipped={}".format(
            len(output), len(blob), json.dumps(skipped, sort_keys=True)
        )
    )
    return result


def main() -> None:
    result = build()
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    data = OUTPUT.read_bytes()
    print("OUTPUT {} sha256={}".format(OUTPUT, hashlib.sha256(data).hexdigest()))


if __name__ == "__main__":
    main()
