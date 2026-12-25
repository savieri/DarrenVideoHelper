#!/usr/bin/env python3
"""Bundle the exact local arm64 runtime and relocate every non-system Mach-O edge.

Build-time inputs are recorded, never fetched or silently upgraded. This script
only writes inside the package. The installed host never needs Homebrew.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native'
RUNTIME = NATIVE / 'runtime'
LIB = RUNTIME / 'lib'
LICENSES = ROOT / 'THIRD-PARTY'
BUILD_ID = 'darren-v1.2.4-cache.1'


def run(*args):
    return subprocess.check_output([str(x) for x in args], text=True, stderr=subprocess.STDOUT)


def copy_tree(source, dest):
    shutil.copytree(source, dest, symlinks=False, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo', '*.pth', 'config-*', 'sitecustomize.py', 'usercustomize.py'))


def macho(path):
    try:
        with path.open('rb') as f:
            return f.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf')
    except OSError:
        return False


def deps(path):
    return [line.strip().split(' (')[0] for line in run('/usr/bin/otool', '-L', path).splitlines()[1:]]


def main():
    if run('/usr/bin/uname', '-m').strip() != 'arm64':
        raise SystemExit('Build on Apple Silicon; this package is arm64.')
    py = Path('/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14').resolve()
    ytdlp = Path('/opt/homebrew/opt/yt-dlp/libexec/lib/python3.14/site-packages').resolve()
    for p in (py / 'bin/python3.14', ytdlp / 'yt_dlp'):
        if not p.exists():
            raise SystemExit(f'Missing pinned build-time input: {p}')
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    LIB.mkdir(parents=True)
    pyr = RUNTIME / 'python'
    (pyr / 'bin').mkdir(parents=True)
    shutil.copy2(py / 'bin/python3.14', pyr / 'bin/python3')
    shutil.copy2(py / 'Python', pyr / 'Python')
    copy_tree(py / 'Resources', pyr / 'Resources')
    # Treat libPython as a dylib, not a resource-sealed framework bundle.
    # Python's launcher still uses the nested Python.app executable.
    (pyr / 'Resources/Info.plist').unlink(missing_ok=True)
    copy_tree(py / 'lib/python3.14', pyr / 'lib/python3.14')
    site = pyr / 'lib/python3.14/site-packages'
    site.mkdir(exist_ok=True)
    copy_tree(ytdlp, site)
    # Homebrew .pth files are intentionally excluded; no external site-packages.
    cert = Path('/opt/homebrew/etc/ca-certificates/cert.pem')
    if cert.exists():
        shutil.copy2(cert, RUNTIME / 'cacert.pem')
    tools = [NATIVE / 'bin/ffmpeg', NATIVE / 'bin/ffprobe']
    for tool in tools:
        shutil.copy2(Path('/opt/homebrew/opt/ffmpeg/bin') / tool.name, tool)
    inputs = {}
    origins = {p: p for p in tools}
    origins[pyr / 'Python'] = py / 'Python'
    origins[pyr / 'bin/python3'] = py / 'bin/python3.14'
    for p in pyr.rglob('*'):
        if p.is_file() and macho(p):
            origins.setdefault(p, p)
    pending = list(origins)
    done = set()
    source_libs = {}
    while pending:
        target = pending.pop()
        if target in done:
            continue
        done.add(target)
        target.chmod(target.stat().st_mode | 0o200)
        # Existing signatures are invalid after install-name rewriting.
        subprocess.run(['/usr/bin/codesign', '--remove-signature', str(target)], capture_output=True)
        for edge in deps(target):
            if edge.startswith(('/usr/lib/', '/System/Library/')):
                continue
            if edge.startswith('@'):
                raise RuntimeError(f'Unexpected unresolved build dependency {edge}: {target}')
            original = Path(edge).resolve()
            if original == (py / 'Python').resolve():
                dest = pyr / 'Python'
            else:
                dest = LIB / original.name
                if dest.exists() and source_libs.get(dest) != original:
                    raise RuntimeError(f'Dylib basename collision: {original}')
                if not dest.exists():
                    shutil.copy2(original, dest)
                    source_libs[dest] = original
                    origins[dest] = original
                    pending.append(dest)
            replacement = '@loader_path/' + os.path.relpath(dest, target.parent)
            subprocess.run(['/usr/bin/install_name_tool', '-change', edge, replacement, str(target)], check=True, capture_output=True)
        if target.suffix in ('.dylib',) or target.name == 'Python':
            subprocess.run(['/usr/bin/install_name_tool', '-id', '@loader_path/' + target.name, str(target)], check=True, capture_output=True)
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(target)], check=True, capture_output=True)
    # Copy each original formula's metadata and available license texts.
    LICENSES.mkdir(exist_ok=True)
    formulas = set()
    for original in [*source_libs.values(), py / 'Python', Path('/opt/homebrew/opt/yt-dlp').resolve() / 'libexec', *tools]:
        parts = original.resolve().parts
        if 'Cellar' in parts:
            i = parts.index('Cellar')
            formulas.add(Path(*parts[:i+3]))
    formulas.add(Path('/opt/homebrew/Cellar/ffmpeg/9.0.2'))
    for formula in sorted(formulas):
        out = LICENSES / (formula.parent.name + '-' + formula.name)
        out.mkdir(exist_ok=True)
        for p in formula.iterdir():
            if p.is_file() and (any(t in p.name.lower() for t in ('license', 'copying', 'notice')) or p.name in ('INSTALL_RECEIPT.json', 'sbom.spdx.json')):
                shutil.copy2(p, out / p.name)
        if (formula / '.brew').is_dir():
            copy_tree(formula / '.brew', out / 'formula')
    for p in done:
        source = origins[p]
        origin = 'package/' + str(source.relative_to(ROOT)) if source.is_relative_to(ROOT) else str(source)
        inputs[str(p.relative_to(ROOT))] = {'source': origin, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
        for edge in deps(p):
            if not edge.startswith(('/usr/lib/', '/System/Library/', '@loader_path/')):
                raise RuntimeError(f'Nonportable linkage after bundling: {p} {edge}')
    (NATIVE / 'bin/yt-dlp').write_text('''#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONHOME="$ROOT/runtime/python"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export SSL_CERT_FILE="$ROOT/runtime/cacert.pem"
export REQUESTS_CA_BUNDLE="$ROOT/runtime/cacert.pem"
exec "$ROOT/runtime/python/bin/python3" -m yt_dlp "$@"
''')
    (NATIVE / 'bin/yt-dlp').chmod(0o755)
    (RUNTIME / 'bin').mkdir(exist_ok=True)
    (RUNTIME / 'bin/python3').write_text('''#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONHOME="$ROOT/python"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export SSL_CERT_FILE="$ROOT/cacert.pem"
export REQUESTS_CA_BUNDLE="$ROOT/cacert.pem"
exec "$ROOT/python/bin/python3" "$@"
''')
    (RUNTIME / 'bin/python3').chmod(0o755)
    versions = {}
    for name in ('ffmpeg', 'ffprobe', 'yt-dlp'):
        versions[name] = run(NATIVE / 'bin' / name, '-version' if name != 'yt-dlp' else '--version').splitlines()[0]
    versions['python'] = run(RUNTIME / 'bin/python3', '--version').strip()
    manifest = {'buildId': BUILD_ID, 'architecture': 'arm64', 'minimumMacOS': '26.0', 'system': run('/usr/bin/sw_vers').strip(), 'versions': versions, 'files': inputs, 'selfContained': True}
    (ROOT / 'runtime-manifest.json').write_text(json.dumps(manifest, indent=2))
    print(json.dumps({'ok': True, 'machOFiles': len(done), 'versions': versions}))


if __name__ == '__main__':
    main()
