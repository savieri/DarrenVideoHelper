import hashlib, json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'native'))
import host, cache_policy as policy


class CacheTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        p = patch.object(host, 'STATE_DIR', root / 'jobs')
        p.start()
        self.addCleanup(p.stop)
        self.job = 'job:fixture'
        stem = 'demo ' + hashlib.sha256(self.job.encode()).hexdigest()[:24]
        self.final = root / (stem + '.mp4')
        self.final.write_bytes(b'final')
        self.source = host.job_temp_dir(root, stem) / self.final.name
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b'input')
        self.data = dict(outputPath=str(self.final), status='completed', downloadInputs=[dict(path=str(self.source))],
                         postprocess=dict(published=True, validated=True, publishedSha256=hashlib.sha256(b'final').hexdigest()))
        host.write_state(self.job, self.data)

    def test_completed(self):
        self.assertEqual(policy.sweep(host, True, managed_only=True)['jobs'], 0)
        self.assertEqual(policy.sweep(host)['bytes'], 5)
        with host.job_lock(self.job):
            self.assertEqual(policy.sweep(host, True)['jobs'], 0)
        self.assertEqual(policy.sweep(host, True)['jobs'], 1)
        self.assertFalse(self.source.exists())
        self.assertEqual(self.final.read_bytes(), b'final')
        self.assertEqual(policy.sweep(host, True)['jobs'], 0)

    def test_changed_or_missing(self):
        self.final.write_bytes(b'other')
        self.assertEqual(policy.sweep(host, True)['jobs'], 0)
        self.final.unlink()
        self.assertEqual(policy.sweep(host, True)['jobs'], 0)
        self.assertTrue(self.source.exists())

    def test_links(self):
        self.source.unlink()
        self.source.symlink_to(self.final)
        self.assertEqual(policy.sweep(host, True)['jobs'], 0)
        self.assertTrue(self.final.exists())

    def test_expiry(self):
        self.final.unlink()
        old = time.time() - 73*3600
        for status, managed, timestamp, expected in [('failed',False,old,0),('downloading',True,old,0),
                ('incomplete',True,time.time(),0),('failed',True,old,1)]:
            os.utime(self.source, (timestamp,timestamp))
            host.state_path(self.job).write_text(json.dumps(dict(self.data, jobId=self.job, status=status,
                 postprocess={}, expireCache=managed, updatedAt=old)))
            self.assertEqual(policy.sweep(host, True)['jobs'], expected)
