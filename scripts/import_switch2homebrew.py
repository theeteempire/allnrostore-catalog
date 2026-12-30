#!/usr/bin/env python3
"""Import installable Switch2Homebrew Store catalog entries into community/.

Reads coldbreathAI/Switch2Homebrew-Store reviewed catalog and adds missing
installable package entries (direct NRO/ZIP release assets). Informational
entries without a package are skipped.
"""
from __future__ import annotations

if __package__:
    from .retired_sources import retired
else:
    from retired_sources import retired
import json, os, re, hashlib, tempfile, zipfile, tarfile, urllib.request, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMUNITY = ROOT / 'community'
OUT = COMMUNITY / 'switch2homebrew-import.json'
SOURCES_URL = 'https://raw.githubusercontent.com/coldbreathAI/Switch2Homebrew-Store/main/source/catalog-sources.json'
REVIEWED_URL = 'https://raw.githubusercontent.com/coldbreathAI/Switch2Homebrew-Store/main/source/catalog-reviewed.json'
EN_URL = 'https://raw.githubusercontent.com/coldbreathAI/Switch2Homebrew-Store/main/source/catalog-en.json'
TOKEN = os.environ.get('GITHUB_TOKEN', '')
UA = {'User-Agent': 'allnrostore-catalog-import/1.0'}
if TOKEN:
    UA['Authorization'] = f'Bearer {TOKEN}'


def fetch_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode('utf-8'))


def norm_repo(url):
    url = str(url or '').strip().lower()
    if url.endswith('.git'):
        url = url[:-4]
    return url.rstrip('/')


def load_existing():
    repos, names, urls, shas = set(), set(), set(), set()
    for folder in [ROOT / 'curated', ROOT / 'community', ROOT / 'discovered']:
        if not folder.is_dir():
            continue
        for p in folder.glob('*.json'):
            try:
                data = json.loads(p.read_text(encoding='utf-8'))
            except Exception:
                continue
            items = data.get('packages', []) if isinstance(data, dict) else data
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                name = str(it.get('name', '')).lower()
                if name:
                    names.add(name)
                repo = norm_repo(it.get('url'))
                if repo:
                    repos.add(repo)
                dl = norm_repo(it.get('download_url'))
                if dl:
                    urls.add(dl)
                sha = str(it.get('sha256', '')).lower()
                if sha:
                    shas.add(sha)
    return repos, names, urls, shas


def download(url, dest):
    req = urllib.request.Request(url, headers=UA)
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, 'wb') as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            h.update(b)
            f.write(b)
            size += len(b)
    return h.hexdigest().lower(), size


def find_member(archive_path, marker, archive_root=''):
    marker = str(marker or '').strip()
    root = str(archive_root or '').strip().lstrip('./')
    candidates = []

    def consider(name, is_file, opener):
        if not is_file:
            return
        norm = name.lstrip('./')
        base = norm.rsplit('/', 1)[-1]
        if marker and base.lower() == marker.lower():
            pref = 0 if (root and norm.lower() == (root.rstrip('/') + '/' + marker).lower()) else 1
            candidates.append((pref, norm, opener))
        elif marker and norm.lower().endswith('/' + marker.lower()):
            candidates.append((2, norm, opener))
        elif not marker and norm.lower().endswith('.nro'):
            candidates.append((3, norm, opener))

    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path) as z:
            for info in z.infolist():
                def mkop(i=info, zf=z):
                    return zf.open(i)
                consider(info.filename, not info.is_dir(), mkop)
            if not candidates:
                return None, None
            candidates.sort()
            _, name, opener = candidates[0]
            h = hashlib.sha256()
            with opener() as src:
                for b in iter(lambda: src.read(1 << 20), b''):
                    h.update(b)
            return name, h.hexdigest().lower()
    else:
        with tarfile.open(archive_path, 'r:*') as t:
            for info in t.getmembers():
                def mkop(i=info, tf=t):
                    return tf.extractfile(i)
                consider(info.name, info.isfile(), mkop)
            if not candidates:
                return None, None
            candidates.sort()
            _, name, opener = candidates[0]
            src = opener()
            if src is None:
                return None, None
            h = hashlib.sha256()
            with src:
                for b in iter(lambda: src.read(1 << 20), b''):
                    h.update(b)
            return name, h.hexdigest().lower()


def safe_name(s):
    s = re.sub(r'[^A-Za-z0-9._-]+', '-', str(s or '').strip())
    s = s.strip('-._')
    return s[:60] or 'app'


def map_category(cat):
    cat = str(cat or '').lower()
    if cat in ('system', 'emulator', 'media', 'network', 'ports', 'other'):
        return cat
    if cat in ('emulation', 'emulators'):
        return 'emulator'
    if cat in ('game', 'games', 'port'):
        return 'ports'
    if cat in ('utility', 'utilities', 'tool', 'tools', 'development', 'homebrew'):
        return 'system'
    if cat in ('video', 'music', 'streaming'):
        return 'media'
    if cat in ('internet', 'web', 'browser'):
        return 'network'
    return 'other'


def main():
    src = fetch_json(SOURCES_URL)
    reviewed = fetch_json(REVIEWED_URL)
    en = fetch_json(EN_URL)
    entries = {e.get('id'): e for e in reviewed.get('entries', [])}
    existing_repos, existing_names, existing_urls, existing_shas = load_existing()

    # Preserve previously imported entries (this file is our managed output).
    out_items = []
    if OUT.is_file():
        try:
            prev = json.loads(OUT.read_text(encoding='utf-8'))
            prev_items = prev.get('packages', []) if isinstance(prev, dict) else prev
            if isinstance(prev_items, list):
                out_items = [x for x in prev_items if isinstance(x, dict)]
        except Exception:
            out_items = []
    existing_import_names = {str(x.get('name','')).lower() for x in out_items}
    existing_import_repos = {norm_repo(x.get('url')) for x in out_items}
    existing_import_urls = {norm_repo(x.get('download_url')) for x in out_items}
    skipped = []
    added = 0
    for app_id, repo_url in src.items():
        if retired(repo_url):
            continue
        e = entries.get(app_id)
        if not e:
            continue
        pkg = e.get('package')
        if not isinstance(pkg, dict) or not pkg.get('url'):
            skipped.append((app_id, 'no-package'))
            continue
        repo = norm_repo(repo_url)
        name = str(e.get('name') or app_id).strip()
        dl = pkg['url']
        pkg_name = safe_name(app_id)
        if (repo in existing_repos or repo in existing_import_repos
            or norm_repo(dl) in existing_urls or norm_repo(dl) in existing_import_urls
            or name.lower() in existing_names or pkg_name.lower() in existing_names
            or pkg_name.lower() in existing_import_names):
            skipped.append((app_id, 'exists'))
            continue
        kind = str(pkg.get('kind', '')).lower()
        target = str(pkg.get('target') or 'sdmc:/switch').strip() or 'sdmc:/switch'
        version = str(pkg.get('version') or '').strip()
        author = repo_url.rstrip('/').split('/')[-2] if 'github.com' in repo_url.lower() else str(e.get('author') or '')[:63]
        title = name
        desc = str(e.get('summary') or '').strip()
        if len(desc) > 300:
            desc = desc[:297] + '...'
        if not desc:
            desc = f'Imported from Switch2Homebrew catalog ({name}).'
        item = {
            'name': pkg_name,
            'title': title[:95],
            'author': author[:63],
            'description': desc[:511],
            'url': source_url if (source_url := str(repo_url)) else str(e.get('source') or dl),
            'version': version[:31],
            'release_tag': version[:63],
            'target': target,
            'category': map_category(e.get('category')),
            'source': 'Community',
            'shortcut': True,
        }
        try:
            if kind == 'nro' or dl.lower().endswith('.nro'):
                with tempfile.TemporaryDirectory(prefix='s2h-') as td:
                    fn = os.path.join(td, 'asset.nro')
                    sha, size = download(dl, fn)
                item.update({
                    'asset': dl.rsplit('/', 1)[-1][:120],
                    'download_url': dl,
                    'sha256': sha,
                    'size': size,
                })
            elif kind in ('zip', 'tar', 'tgz', 'tar.gz', 'tar.xz', 'txz') or re.search(r'\.(zip|tar|tar\.gz|tgz|tar\.xz|txz)$', dl, re.I):
                with tempfile.TemporaryDirectory(prefix='s2h-') as td:
                    fn = os.path.join(td, 'asset.bin')
                    archive_sha, size = download(dl, fn)
                    marker = pkg.get('marker', '')
                    member, member_sha = find_member(fn, marker, pkg.get('archive_root', ''))
                    if (not member or not member_sha) and pkg.get('archive_root'):
                        member, member_sha = find_member(fn, marker, '')
                    if (not member or not member_sha) and marker:
                        # fallback: any .nro inside archive
                        member, member_sha = find_member(fn, '', pkg.get('archive_root', ''))
                        if not member:
                            member, member_sha = find_member(fn, '', '')
                    if not member or not member_sha:
                        skipped.append((app_id, 'member-not-found'))
                        print('SKIP member not found', app_id)
                        continue
                item.update({
                    'asset': dl.rsplit('/', 1)[-1][:120],
                    'download_url': dl,
                    'sha256': member_sha,
                    'archive_sha256': archive_sha,
                    'size': size,
                    'member': member[:255],
                })
            else:
                skipped.append((app_id, f'unknown-kind:{kind}'))
                continue
        except Exception as ex:
            skipped.append((app_id, f'download-error:{ex}'))
            print('ERR', app_id, ex)
            continue

        out_items.append(item)
        existing_repos.add(repo)
        existing_names.add(name.lower())
        existing_names.add(pkg_name.lower())
        existing_urls.add(norm_repo(dl))
        existing_import_names.add(pkg_name.lower())
        existing_import_repos.add(repo)
        existing_import_urls.add(norm_repo(dl))
        added += 1
        print('ADD', app_id, '->', pkg_name, kind)

    # The reviewed catalog also lists Switch 2 projects with no direct package
    # (guides, PC tools, runtimes, demos). Keep them visible as local-only
    # reference entries so the catalog covers every Switch 2-specific project.
    for app_id, repo_url in src.items():
        if retired(repo_url):
            continue
        e = entries.get(app_id)
        if not e or isinstance(e.get('package'), dict) and e.get('package', {}).get('url'):
            continue
        pkg_name = safe_name(app_id)
        repo = norm_repo(repo_url)
        name = str(e.get('name') or app_id).strip()
        if (pkg_name.lower() in existing_names or pkg_name.lower() in existing_import_names
            or name.lower() in existing_names
            or (repo and repo in existing_repos)):
            skipped.append((app_id, 'no-package-exists'))
            continue
        url = str(repo_url or e.get('source') or '').strip()
        if not url.startswith('https://'):
            skipped.append((app_id, 'no-package-non-https'))
            continue
        text = en.get(app_id) if isinstance(en, dict) else None
        parts = [str(x).strip() for x in text if str(x).strip()] if isinstance(text, list) else []
        desc = ' '.join(parts) if parts else f'Switch 2 project: {name}.'
        desc = (desc + ' Entrada informativa: no es un NRO instalable desde esta tienda.')[:511]
        host = urllib.parse.urlparse(url).netloc.lower()
        author = (repo_url.rstrip('/').split('/')[-2]
                  if host in ('github.com', 'gitlab.com') else host)[:63]
        item = {
            'name': pkg_name,
            'title': name[:95],
            'author': author,
            'description': desc,
            'url': url,
            'category': map_category(e.get('category')),
            'source': 'Community',
            'local_only': True,
            'variant': pkg_name,
            # Stable identity token; local-only entries have no download checksum.
            'sha256': hashlib.sha256(
                f"sw2-local-only|{pkg_name}|{url.rstrip('/').lower()}".encode('utf-8')
            ).hexdigest(),
        }
        out_items.append(item)
        existing_names.add(pkg_name.lower())
        existing_names.add(name.lower())
        existing_import_names.add(pkg_name.lower())
        if repo:
            existing_repos.add(repo)
        added += 1
        print('ADD-INFO', app_id, '->', pkg_name)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({'packages': out_items}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('DONE added=', added, 'skipped=', len(skipped))
    for s in skipped:
        print(' SKIP', s[0], s[1])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
