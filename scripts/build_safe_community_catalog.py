"""Build a safe SW2 Store catalog from the HerXayah community catalog.

The upstream community catalog is useful, but one entry installs to the protected
root /hbmenu.nro (the kaiHEN entry point). This generator keeps every other
package -- including SW2Transfer, which the user explicitly wants updateable --
and drops only entries that would write to protected paths.

Output: switch2-safe-community-catalog.json at the repository root.
"""
from __future__ import annotations

if __package__:
    from .retired_sources import retired
else:
    from retired_sources import retired

import hashlib
import json
import re
from pathlib import Path
from urllib.request import urlopen

SOURCE_URL = "https://raw.githubusercontent.com/HerXayah/brewstore-repo/refs/heads/main/catalog.json"
OUTPUT = Path(__file__).resolve().parents[1] / "switch2-safe-community-catalog.json"

# SW2Transfer is deliberately NOT in this list: the user wants it updateable.
BLOCKED_PATHS = {
    "sdmc:/hbmenu.nro",
    "sdmc:/switch/hbmenu.nro",
    "sdmc:/switch/ounceshell/ounceshell.nro",
    "sdmc:/switch/sw2store/sw2store.nro",
}
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def basename(value: str) -> str:
    return value.rsplit("/", 1)[-1] if "/" in value else value


def install_path(pkg: dict) -> str:
    alias = pkg.get("alias", "")
    if alias:
        return alias
    install_as = pkg.get("install_as", "")
    if install_as.startswith("s"):
        return install_as
    target = pkg.get("target") or "sdmc:/switch"
    source = install_as or pkg.get("member") or pkg.get("asset") or ""
    name = basename(source)
    if not name.lower().endswith(".nro"):
        return ""
    if target == "sdmc:/":
        return "sdmc:/" + name
    return target.rstrip("/") + "/" + name


def build() -> dict:
    with urlopen(SOURCE_URL, timeout=120) as response:
        source = json.loads(response.read().decode("utf-8"))
    if source.get("schema_version") != 1:
        raise RuntimeError("unsupported community catalog schema")
    packages = source.get("packages")
    if not isinstance(packages, list) or not packages:
        raise RuntimeError("community catalog has no packages")

    output = []
    excluded = []
    seen_names = set()
    seen_urls = set()
    for pkg in packages:
        if retired(pkg.get("url")) or retired(pkg.get("download_url")):
            continue
        name = str(pkg.get("name") or "")
        path = install_path(pkg)
        marker = str(pkg.get("marker") or "")
        if path.lower() in BLOCKED_PATHS or marker.lower() in BLOCKED_PATHS:
            excluded.append({"name": name, "path": path, "reason": "protected path"})
            continue
        download_url = str(pkg.get("download_url") or "")
        digest = str(pkg.get("sha256") or "")
        url = str(pkg.get("url") or "")
        asset = str(pkg.get("asset") or "")
        if (
            not SAFE_NAME.match(name)
            or len(name) > 63
            or not SHA256.match(digest)
            or not download_url.startswith("https://")
            or not url.startswith("https://")
            or not asset
            or "/" in asset
            or "\\" in asset
            or ":" in asset
            or ".." in asset
            or len(asset) > 127
            or (path and len(path) > 511)
        ):
            excluded.append({"name": name, "path": path, "reason": "invalid fields"})
            continue
        if name in seen_names or download_url in seen_urls:
            excluded.append({"name": name, "path": path, "reason": "duplicate"})
            continue
        seen_names.add(name)
        seen_urls.add(download_url)
        output.append(pkg)

    output.sort(key=lambda item: item["name"])
    result = {
        "schema_version": 1,
        "count": len(output),
        "generated_from": SOURCE_URL,
        "filter": "protected paths excluded; SW2Transfer retained as updateable",
        "excluded": excluded,
        "packages": output,
    }
    blob = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(blob) > 1024 * 1024:
        raise RuntimeError("catalog exceeds SW2 Store size limit")
    parsed = json.loads(blob.decode("utf-8"))
    if parsed["count"] != len(parsed["packages"]):
        raise RuntimeError("count mismatch")
    print(
        "packages={} bytes={} excluded={}".format(
            len(output), len(blob), json.dumps(excluded, sort_keys=True)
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
