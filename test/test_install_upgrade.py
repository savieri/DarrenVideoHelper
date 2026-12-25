import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPT = PACKAGE / 'scripts/install-macos.py'
PYTHON = PACKAGE / 'native/runtime/bin/python3'
BUILD = 'darren-v1.2.4-cache.1'


class InstallUpgrade(unittest.TestCase):
    def prepare(self, t):
        root = Path(t) / 'Application Support 中文/DarrenVideoHelper'
        manifest_dir = Path(t) / 'Chrome/NativeMessagingHosts'
        old = root / 'releases/old'
        (old / 'extension').mkdir(parents=True)
        (old / 'extension/old.txt').write_text('old-extension')
        (root / 'native').mkdir()
        (root / 'native/host.py').write_text('old-host-preserved')
        (root / 'jobs').mkdir()
        (root / 'jobs/old-ledger.json').write_text('{"preserve":true}')
        (root / 'cache').mkdir()
        (root / 'cache/valid-fragment.ts').write_bytes(b'cached-user-media')
        (root / 'current').symlink_to('releases/old')
        (root / 'extension').symlink_to('current/extension')
        manifest_dir.mkdir(parents=True)
        manifest = manifest_dir / 'com.darren.videohelper.json'
        data = {'name': 'com.darren.videohelper', 'path': str(root / 'native/host-source'), 'type': 'stdio', 'allowed_origins': ['chrome-extension://mabnjnddplpelefjgohbjcoajnimpgna/']}
        manifest.write_text(json.dumps(data))
        return root, manifest_dir, manifest, data

    def invoke(self, root, manifest_dir, *args):
        env = {**os.environ, 'DARREN_INSTALL_ROOT': str(root), 'DARREN_CHROME_MANIFEST_DIR': str(manifest_dir),
               'VIDEO_HELPER_LOG_PATH': str(root / 'isolated-test.log'), 'VIDEO_HELPER_STATE_DIR': str(root / 'jobs')}
        proc = subprocess.run([str(PYTHON), str(SCRIPT), '--no-open', '--non-interactive', *args],
                              env=env, capture_output=True, text=True, timeout=240)
        self.assertEqual(proc.returncode, 0, proc.stdout + '\n' + proc.stderr)
        return proc

    def assert_preserved(self, root):
        self.assertEqual((root / 'native/host.py').read_text(), 'old-host-preserved')
        self.assertEqual((root / 'jobs/old-ledger.json').read_text(), '{"preserve":true}')
        self.assertEqual((root / 'cache/valid-fragment.ts').read_bytes(), b'cached-user-media')

    def test_actual_isolated_install_upgrade_rollback_repeat_and_unregister(self):
        with tempfile.TemporaryDirectory(prefix='darren-upgrade-') as t:
            root, manifest_dir, manifest, old_manifest = self.prepare(t)
            self.invoke(root, manifest_dir)
            self.assertEqual(os.readlink(root / 'current'), 'releases/' + BUILD)
            self.assertEqual((root / 'extension').resolve(), (root / 'releases' / BUILD / 'extension').resolve())
            self.assertEqual(json.loads(manifest.read_text())['path'], str(root / 'current/native/host-source'))
            self.assert_preserved(root)
            self.invoke(root, manifest_dir, '--rollback')
            self.assertEqual(os.readlink(root / 'current'), 'releases/old')
            self.assertEqual(json.loads(manifest.read_text()), old_manifest)
            self.assertEqual((root / 'extension/old.txt').read_text(), 'old-extension')
            self.assert_preserved(root)
            self.invoke(root, manifest_dir)
            self.invoke(root, manifest_dir)
            self.invoke(root, manifest_dir, '--unregister')
            self.assertFalse(manifest.exists())
            self.assertTrue((root / 'releases' / BUILD / 'native/host.py').is_file())
            self.assert_preserved(root)

    def test_failed_post_switch_selftest_restores_current_and_manifests(self):
        spec = importlib.util.spec_from_file_location('installer', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory(prefix='darren-rollback-') as t:
            root, manifest_dir, manifest, old_manifest = self.prepare(t)
            original = module.selftest
            count = 0
            def selftest(native, info):
                nonlocal count
                count += 1
                if count == 2:
                    raise RuntimeError('injected stable-target selftest failure')
                return original(native, info)
            with patch.object(module, 'ROOT', root), patch.object(module, 'CHROME', manifest_dir), patch.object(module, 'ISOLATED', True), patch.object(module, 'selftest', selftest):
                with self.assertRaisesRegex(RuntimeError, 'injected'):
                    module.install(True)
            self.assertEqual(os.readlink(root / 'current'), 'releases/old')
            self.assertEqual(json.loads(manifest.read_text()), old_manifest)
            self.assert_preserved(root)


if __name__ == '__main__':
    unittest.main()
