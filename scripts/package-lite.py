"""Build the browser-only extension without node_modules or a native runtime."""
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]
src = root / 'lite'
manifest = json.loads((src / 'manifest.json').read_text())
version = manifest.get('version_name', manifest['version'])
folder = 'DarrenVideoHelper-Lite-Beta' if '-beta.' in version else 'DarrenVideoHelper-Lite'
dest = root / 'dist' / f'DarrenVideoHelper-Lite-v{version}.zip'
dest.parent.mkdir(exist_ok=True)
files = ['LICENSE', 'README.txt', 'manifest.json', 'media.js', 'popup.js', 'popup.html',
         'style.css', 'audio-worker.mjs', 'platforms.js', 'site-transfer.js', 'site-worker.mjs', 'vendor/mediabunny.min.mjs',
         'vendor/MPL-2.0.txt', 'vendor/NOTICE.txt', *[f'icons/icon{size}.png' for size in [16, 32, 48, 128]]]
with ZipFile(dest, 'w') as archive:
    for name in files:
        info = ZipInfo(folder + '/' + name, (2026, 12, 27, 0, 0, 0))
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        archive.writestr(info, (src / name).read_bytes(), compress_type=ZIP_DEFLATED)
digest = hashlib.sha256(dest.read_bytes()).hexdigest()
dest.with_suffix('.zip.sha256').write_bytes(f'{digest}  {dest.name}\n'.encode())
print(dest.name, digest)
