#!/usr/bin/env python3
"""Finalize identity/integrity files and optionally produce the complete ZIP."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BUILD_ID = 'darren-v1.2.4-cache.1'
VERSION = '1.2.4'


def files():
    for p in sorted(ROOT.rglob('*')):
        rel = p.relative_to(ROOT)
        if not p.is_file() or p.is_symlink() or any(part in ('dist', '__pycache__', '.git', '.pytest_cache') for part in rel.parts):
            continue
        if p.name == '.DS_Store' or p.suffix in ('.pyc', '.pyo') or p.name.startswith('._'):
            continue
        yield p, rel.as_posix()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest-only', action='store_true')
    args = parser.parse_args()
    app_files = {rel: hashlib.sha256(p.read_bytes()).hexdigest() for p, rel in files()
                 if rel.startswith('native/') and rel.count('/') == 1 and rel.endswith('.py') or rel.startswith('extension/') and rel != 'extension/build-info.json'}
    info = {'version': VERSION, 'buildId': BUILD_ID, 'architecture': 'arm64', 'minimumMacOS': '26.0',
            'baseArchiveSha256': '07c188358e0a025234ade47fd8ba6e24813817fe2b07cd573b3dd9b583a7c247',
            'applicationFiles': app_files}
    (ROOT / 'build-info.json').write_text(json.dumps(info, indent=2))
    (ROOT / 'extension/build-info.json').write_text(json.dumps({'version': VERSION, 'buildId': BUILD_ID}, indent=2))
    # runtime-manifest captures relocated native binaries; this manifest also
    # hashes Python source, dependencies, docs and tests exactly as shipped.
    checksums = {rel: hashlib.sha256(p.read_bytes()).hexdigest() for p, rel in files() if rel != 'checksums.json'}
    (ROOT / 'checksums.json').write_text(json.dumps(checksums, indent=2))
    if args.manifest_only:
        print(json.dumps({'ok': True, 'files': len(checksums), 'buildId': BUILD_ID}))
        return
    out = ROOT / 'dist' / 'DarrenVideoHelper-macOS-AppleSilicon-v1.2.4.zip'
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p, rel in files():
            z.write(p, 'DarrenVideoHelper-macOS-v1.2.4/' + rel)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / (out.name + '.sha256')).write_text(digest + '  ' + out.name + '\n')
    print(json.dumps({'path': str(out), 'size': out.stat().st_size, 'sha256': digest, 'buildId': BUILD_ID}))


if __name__ == '__main__':
    main()
