"""Independent adversarial MPEG-TS fixtures for safe header-only recovery.

All media is created locally. No user media, HTTP, DRM or access controls are used.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'native'))
FFMPEG = str(ROOT / 'native/bin/ffmpeg')
FFPROBE = str(ROOT / 'native/bin/ffprobe')


def pid(packet):
    return ((packet[1] & 31) << 8) | packet[2]


def has_payload(packet):
    return bool((packet[3] >> 4) & 1)


def packets(raw):
    if len(raw) % 188:
        raise ValueError('Invalid test fixture alignment')
    return [bytearray(raw[i:i + 188]) for i in range(0, len(raw), 188)]


def canonical_transport(raw):
    """Mask only continuity-counter bits, preserving every other input bit."""
    digest = hashlib.sha256()
    for packet in packets(raw):
        packet[3] &= 240
        digest.update(packet)
    return digest.hexdigest()


def shifted_cc(raw, internal=False):
    values = packets(raw)
    starts = [i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p) and p[1] & 64]
    boundary = starts[30]
    if internal:
        boundary = next(i for i in range(boundary + 1, starts[31]) if pid(values[i]) == 256 and has_payload(values[i]))
    for p in values[boundary:]:
        if pid(p) == 256:
            p[3] = (p[3] & 240) | (((p[3] & 15) + 3) & 15)
    return b''.join(values)


def missing_pes(raw, normalize=False):
    values = packets(raw)
    starts = [i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p) and p[1] & 64]
    selected = [p for i, p in enumerate(values)
                if not (starts[30] <= i < starts[31] and pid(p) == 256)]
    if normalize:
        previous = {}
        for p in selected:
            stream = pid(p)
            counter = (previous.get(stream, -1) + int(has_payload(p))) & 15
            p[3] = (p[3] & 240) | counter
            previous[stream] = counter
    return b''.join(selected)


class TsSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_temp = tempfile.TemporaryDirectory(prefix='darren-ts-adversarial-')
        cls.fixture_root = Path(cls.fixture_temp.name)
        cls.valid = cls.fixture_root / 'valid.ts'
        result = subprocess.run([FFMPEG, '-hide_banner', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                                 'testsrc2=size=160x90:rate=25', '-f', 'lavfi', '-i',
                                 'sine=frequency=440:sample_rate=48000', '-t', '3', '-c:v', 'libx264',
                                 '-g', '1', '-preset', 'ultrafast', '-c:a', 'aac', '-f', 'mpegts', str(cls.valid)],
                                capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)
        cls.raw = cls.valid.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.fixture_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='darren-ts-safe-case-')
        self.work = Path(self.temp.name)
        import ts_recovery
        self.recovery = ts_recovery
        spec = importlib.util.spec_from_file_location('reliability_ts_safety', ROOT / 'native/reliability.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        self.ledger = {}; self.events = []
        def read(job): return self.ledger.get(job, {})
        def write(job, patch): self.ledger.setdefault(job, {}).update(patch)
        self.core = module.PostProcessor(FFMPEG, FFPROBE, 'ts-safety-test', read, write,
                          record=lambda event, **fields: self.events.append((event, fields)),
                          lock_dir=self.work / 'locks', reserve_bytes=1024)

    def tearDown(self):
        self.temp.cleanup()

    def input(self, name, data):
        path = self.work / name; path.write_bytes(data); return path

    def strict_decode(self, path):
        return subprocess.run([FFMPEG, '-hide_banner', '-v', 'warning', '-xerror', '-err_detect', 'explode',
                               '-nostdin', '-i', str(path), '-map', '0:v:0', '-map', '0:a?', '-f', 'null', '-'],
                              capture_output=True, text=True)

    def process(self, source, name='result'):
        return self.core.process(name, [{'path': str(source), 'role': 'media'}],
                                 self.work / (name + '.mp4'), expected_duration=3, require_audio=True)

    def test_pusi_counter_reset_is_real_ffmpeg_failure_then_preserves_every_other_bit(self):
        source = self.input('counter-only.ts', shifted_cc(self.raw))
        initial = self.strict_decode(source)
        self.assertNotEqual(initial.returncode, 0, 'Fixture must reproduce original strict-demux failure')
        self.assertIn('corrupt', initial.stderr.lower())
        fixed = self.work / 'normalized.ts'
        report = self.recovery.normalize_ts(source, fixed)
        self.assertIsInstance(report, dict)
        self.assertEqual(len(source.read_bytes()), len(fixed.read_bytes()))
        self.assertEqual(canonical_transport(source.read_bytes()), canonical_transport(fixed.read_bytes()))
        self.assertEqual(source.read_bytes(), shifted_cc(self.raw), 'Original cached input must stay untouched')
        self.assertEqual(self.strict_decode(fixed).returncode, 0)

    def test_counter_only_recovery_publishes_after_strict_validation(self):
        source = self.input('counter-only.ts', shifted_cc(self.raw))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        output, probe = self.process(source)
        self.assertTrue(output.is_file())
        self.assertTrue(probe['hasAudio'])
        self.assertEqual(probe['height'], 90)
        self.assertGreater(probe.get('decodedFrames', 0), 0)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
        self.assertTrue(any(event == 'process_exit' and fields.get('stage') == 'validation_decode'
                            and fields.get('exitCode') == 0 for event, fields in self.events))

    def test_whole_missing_pes_cannot_be_hidden_by_counter_normalization(self):
        # Proof that strict decode and container duration alone are insufficient:
        # deleting a complete all-I-frame PES can still decode with no errors.
        manually_normalized = self.input('missing-and-recountered.ts', missing_pes(self.raw, normalize=True))
        result = self.strict_decode(manually_normalized)
        self.assertEqual(result.returncode, 0, result.stderr)
        original_loss = self.input('missing-pes.ts', missing_pes(self.raw))
        self.assertNotEqual(self.strict_decode(original_loss).returncode, 0)
        with self.assertRaises(Exception): self.process(original_loss, 'must-refuse-missing-pes')
        self.assertFalse((self.work / 'must-refuse-missing-pes.mp4').exists())
        self.assertTrue(original_loss.is_file())

    def test_internal_pes_counter_jump_is_not_automatically_repaired(self):
        source = self.input('internal.ts', shifted_cc(self.raw, internal=True))
        with self.assertRaises(Exception): self.recovery.normalize_ts(source, self.work / 'internal-fixed.ts')
        with self.assertRaises(Exception): self.process(source, 'internal-pes')
        self.assertFalse((self.work / 'internal-pes.mp4').exists())

    def test_transport_error_scrambling_invalid_adaptation_and_sync_are_refused(self):
        values = packets(self.raw)
        index = next(i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p))
        cases = {}
        for name in ('tei', 'scrambling', 'afc-zero', 'adaptation-length', 'sync'):
            changed = packets(self.raw); p = changed[index]
            if name == 'tei': p[1] |= 128
            elif name == 'scrambling': p[3] |= 128
            elif name == 'afc-zero': p[3] &= 207
            elif name == 'adaptation-length': p[3] |= 48; p[4] = 255
            elif name == 'sync': p[0] = 70
            cases[name] = b''.join(changed)
        cases['truncated'] = self.raw[:-1]
        for name, data in cases.items():
            with self.subTest(name=name):
                source = self.input(name + '.ts', data)
                with self.assertRaises(Exception): self.recovery.normalize_ts(source, self.work / (name + '-fixed.ts'))
                self.assertEqual(source.read_bytes(), data)

    def test_duplicate_transport_payload_is_refused_without_reinterpreting_it(self):
        values = packets(self.raw)
        index = next(i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p) and not p[1] & 64)
        for name, changed in [('identical', False), ('different', True)]:
            with self.subTest(name=name):
                duplicate = bytearray(values[index])
                if changed: duplicate[-1] ^= 1
                data = b''.join(values[:index+1] + [duplicate] + values[index+1:])
                source = self.input(name + '-duplicate.ts', data)
                with self.assertRaises(Exception): self.recovery.normalize_ts(source, self.work / (name + '-fixed.ts'))
                self.assertEqual(source.read_bytes(), data)

    def test_counter_reset_with_real_h264_payload_damage_is_not_published(self):
        values = packets(shifted_cc(self.raw))
        starts = [i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p) and p[1] & 64]
        for i in range(starts[50], starts[51]):
            p = values[i]
            if pid(p) != 256 or not has_payload(p):
                continue
            offset = 4 + (1 + p[4] if (p[3] >> 4) & 2 else 0)
            if p[1] & 64:
                # Preserve the complete PES header/timestamps but destroy the
                # encoded H.264 access unit. CC reset remains independently valid.
                offset += 9 + p[offset + 8]
            p[offset:] = bytes(len(p) - offset)
        source = self.input('counter-and-payload-damage.ts', b''.join(values))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self.assertRaises(Exception): self.process(source, 'payload-damage')
        self.assertFalse((self.work / 'payload-damage.mp4').exists())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)

    def test_duplicate_whole_pes_with_same_dts_is_never_published(self):
        values = packets(self.raw)
        starts = [i for i, p in enumerate(values) if pid(p) == 256 and has_payload(p) and p[1] & 64]
        repeated = [bytearray(p) for p in values[starts[30]:starts[31]] if pid(p) == 256]
        data = b''.join(values[:starts[31]] + repeated + values[starts[31]:])
        source = self.input('duplicate-whole-pes.ts', data)
        with self.assertRaises(Exception): self.process(source, 'duplicate-whole-pes')
        self.assertFalse((self.work / 'duplicate-whole-pes.mp4').exists())
        self.assertEqual(source.read_bytes(), data)

    def test_source_cannot_be_overwritten_by_normalizer(self):
        source = self.input('keep.ts', shifted_cc(self.raw))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self.assertRaises(Exception): self.recovery.normalize_ts(source, source)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)


if __name__ == '__main__':
    unittest.main(verbosity=2)
