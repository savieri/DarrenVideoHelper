import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native'


def macho(path):
    try:
        return path.read_bytes()[:4] in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf')
    except OSError:
        return False


class PackagedRuntime(unittest.TestCase):
    def test_every_macho_has_relative_or_system_dependencies_and_valid_signature(self):
        audit = []
        for p in NATIVE.rglob('*'):
            if not p.is_file() or not macho(p):
                continue
            linked = subprocess.check_output(['/usr/bin/otool', '-L', str(p)], text=True)
            dependencies = [s.strip().split(' (')[0] for s in linked.splitlines()[1:]]
            for dep in dependencies:
                self.assertTrue(dep.startswith(('/usr/lib/', '/System/Library/', '@loader_path/')), (str(p), dep))
                if dep.startswith('@loader_path/'):
                    self.assertTrue((p.parent / dep[len('@loader_path/'):]).resolve().is_file(), dep)
            verify = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(p)], capture_output=True, text=True)
            self.assertEqual(verify.returncode, 0, verify.stderr)
            header = subprocess.check_output(['/usr/bin/otool', '-l', str(p)], text=True)
            minos = re.findall(r'\bminos\s+(\S+)', header)
            audit.append({'path': str(p.relative_to(ROOT)), 'minimumMacOS': minos, 'dependencies': dependencies, 'signature': 'ad-hoc verified'})
        self.assertGreater(len(audit), 100)
        (ROOT / 'validation').mkdir(exist_ok=True)
        (ROOT / 'validation/runtime-linkage-audit.json').write_text(json.dumps(audit, indent=2))

    def test_runtime_can_move_without_homebrew_in_path_or_pythonpath(self):
        with tempfile.TemporaryDirectory(prefix='darren runtime 中文 ') as t:
            moved = Path(t) / 'native copy'
            shutil.copytree(NATIVE, moved, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            env = {'HOME': t, 'PATH': '/usr/bin:/bin', 'LC_ALL': 'en_US.UTF-8'}
            code = 'import sys,ssl,sqlite3,bz2,lzma,zlib,yt_dlp,json; print(json.dumps({"path":sys.path,"version":yt_dlp.version.__version__,"ssl":ssl.OPENSSL_VERSION}))'
            proc = subprocess.run([str(moved / 'runtime/bin/python3'), '-c', code], env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data['version'], '2026.07.04')
            self.assertFalse(any('/opt/homebrew' in s for s in data['path']), data['path'])
            for tool, arg in (('ffmpeg', '-version'), ('ffprobe', '-version'), ('yt-dlp', '--version')):
                p = subprocess.run([str(moved / 'bin' / tool), arg], env=env, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, (tool, p.stderr))
            manifest = json.loads((ROOT / 'runtime-manifest.json').read_text())
            self.assertEqual(manifest['buildId'], 'darren-v1.2.4-cache.1')


if __name__ == '__main__':
    unittest.main()
