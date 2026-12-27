"""Public community indexes are discovery hints, not binary authorities."""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "discovery" / "community-snapshot.json"
MAX_BYTES = 2 * 1024 * 1024
SOURCES = {
    "IZ2S catalog v4": ("https://raw.githubusercontent.com/MarioMasta64/switch2-homebrew-catalog/main/catalog/catalog-v4.tsv", "tsv"),
    "Community IZ2S catalog": ("https://raw.githubusercontent.com/dadadush/switch2-homebrew-catalog/main/catalog/catalog.tsv", "tsv"),
    "Ouncebrew homebrew list": ("https://raw.githubusercontent.com/ouncebrew/hblist/main/docs/index.md", "markdown"),
}
REPO = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})/?(?:\s|$|\))", re.I)


def repo_id(value: str) -> str | None:
    match = REPO.fullmatch(value.strip() + " ")
    if not match:
        return None
    owner, name = match.groups()
    if name in {".", ".."} or name.endswith(".git"):
        return None
    return f"{owner}/{name}".lower()


def parse_index(text: str, kind: str) -> set[str]:
    result = set()
    if kind == "tsv":
        if not re.fullmatch(r"IZSTORE[0-9]+", text.splitlines()[0] if text else ""):
            raise ValueError("unrecognized catalog")
        nro = False
        for line in text.splitlines()[1:]:
            row = line.split("\t")
            if row[0] == "app":
                nro = len(row) >= 3 and row[2].lower() == "nro"
            elif row[0] == "repository" and nro and len(row) == 2:
                if repo := repo_id(row[1]):
                    result.add(repo)
    elif kind == "markdown":
        for line in text.splitlines():
            if not line.startswith("|"):
                continue
            fields = line.strip("|").split("|")
            if len(fields) < 6 or fields[-1].strip().lower() != "application":
                continue
            for match in REPO.finditer(fields[1]):
                if repo := repo_id(f"https://github.com/{match[1]}/{match[2]}"):
                    result.add(repo)
    else:
        raise ValueError("unknown source format")
    if not result:
        raise ValueError("empty or changed source format")
    return result


def read_public(url: str) -> str:
    # No credential is sent to community sources.
    req = urllib.request.Request(url, headers={"User-Agent": "AllNROStore-catalog/3"})
    with urllib.request.urlopen(req, timeout=30) as response:
        if not response.geturl().startswith("https://raw.githubusercontent.com/"):
            raise ValueError("unexpected source redirect")
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("source exceeds limit")
    return data.decode("utf-8-sig")


def refresh(state_path: Path = STATE, fetch=read_public, day: str | None = None) -> dict[str, set[str]]:
    day = day or dt.datetime.now(dt.timezone.utc).date().isoformat()
    try:
        previous = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = {}
    snapshots = previous.get("sources", {})
    for label, (url, kind) in SOURCES.items():
        old = snapshots.get(label, {})
        if old.get("last_success") == day:
            continue
        try:
            repos = sorted(parse_index(fetch(url), kind))
        except Exception as exc:
            print(f"Community source {label}: {type(exc).__name__}; retaining previous snapshot")
            continue
        snapshots[label] = {"url": url, "last_success": day, "repositories": repos}
    result = {"sources": snapshots}
    if result != previous or not state_path.exists():
        state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(state_path)
    return {label: set(value.get("repositories", [])) for label, value in snapshots.items() if label in SOURCES}
