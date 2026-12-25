"""Self-created TS regressions: transport counter errors are not payload errors.

No user media or network access. This deliberately reproduces FFmpeg exit 183
by altering continuity-counter nibbles only between two PES boundaries, then verifies that the
production processor preserves coded picture/audio payload when recovering.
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
FFMPEG = str(ROOT / "native/bin/ffmpeg")
FFPROBE = str(ROOT / "native/bin/ffprobe")
sys.path.insert(0, str(ROOT / "native"))
spec = importlib.util.spec_from_file_location("transport_reliability", ROOT / "native/reliability.py")
reliability = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reliability)


def ts_payload_hash(path):
    data = Path(path).read_bytes()
    if len(data) % 188:
        raise ValueError("Fixture does not contain aligned 188-byte TS packets")
    digest = hashlib.sha256()
    for offset in range(0, len(data), 188):
        packet = data[offset:offset + 188]
        if packet[0] != 0x47:
            raise ValueError("Fixture lost sync")
        control = (packet[3] >> 4) & 3
        if control & 1:
            start = 4 + (1 + packet[4] if control & 2 else 0)
            digest.update(packet[1:3])
            digest.update(packet[start:])
    return digest.hexdigest()


def canonical_payload(path, role):
    # H264 Annex-B/AVCC and AAC ADTS/ASC differ in container headers. Hash VCL
    # picture NALs and raw AAC access units, retaining ordering and all payload.
    bsf = "h264_mp4toannexb,filter_units=pass_types=1-5" if role == "v" else "aac_adtstoasc"
    result = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-i", str(path),
                             "-map", "0:" + role + ":0", "-c", "copy", "-bsf", bsf,
                             "-f", "streamhash", "-hash", "sha256", "-"],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip().split("SHA256=", 1)[1]


class TransportRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="darren-ts-header-fixtures-")
        cls.media = Path(cls.temporary.name)
        cls.clean = cls.media / "clean.ts"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=12", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000", "-t", "6", "-c:v", "libx264",
                        "-preset", "ultrafast", "-g", "12", "-c:a", "aac", "-f", "mpegts",
                        str(cls.clean)], check=True)
        original = cls.clean.read_bytes()
        cls.changed_offset = None
        for offset in range((len(original) // 188 // 2) * 188, len(original), 188):
            pid = ((original[offset + 1] & 31) << 8) | original[offset + 2]
            if pid == 256 and (original[offset + 3] >> 4) & 1 and original[offset + 1] & 0x40:
                cls.changed_offset = offset
                break
        assert cls.changed_offset is not None
        cc = bytearray(original)
        # Simulate a splice whose video continuity counters reset for a complete
        # PES, then return to the prior counter sequence at the next PES boundary.
        for offset in range(cls.changed_offset, len(original), 188):
            pid = ((original[offset + 1] & 31) << 8) | original[offset + 2]
            if pid != 256:
                continue
            if offset > cls.changed_offset and original[offset + 1] & 0x40:
                break
            at = offset + 3
            cc[at] = (cc[at] & 0xf0) | ((cc[at] + 5) & 0x0f)
        cls.cc_only = cls.media / "continuity-header-only.mp4"
        # The misleading .mp4 suffix reproduces yt-dlp's TS container behavior.
        cls.cc_only.write_bytes(cc)
        def damaged_payload(start):
            corrupted = bytearray(original)
            damaged = 0
            for offset in range(start, len(corrupted), 188):
                pid = ((corrupted[offset + 1] & 31) << 8) | corrupted[offset + 2]
                control = (corrupted[offset + 3] >> 4) & 3
                if pid == 256 and control & 1:
                    payload = offset + 4 + (1 + corrupted[offset + 4] if control & 2 else 0)
                    corrupted[payload:offset + 188] = b"\xff" * (offset + 188 - payload)
                    damaged += 1
                    if damaged == 15:
                        break
            return corrupted
        cls.pes_missing = cls.media / "pes-payload-missing.ts"
        cls.pes_missing.write_bytes(damaged_payload(cls.changed_offset))
        for offset in range((len(original) // 188 // 2) * 188, len(original), 188):
            pid = ((original[offset + 1] & 31) << 8) | original[offset + 2]
            if pid == 256 and (original[offset + 3] >> 4) & 1 and not original[offset + 1] & 0x40:
                mid_payload = offset
                break
        cls.payload_bad = cls.media / "payload-damaged.ts"
        cls.payload_bad.write_bytes(damaged_payload(mid_payload))

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="darren-ts-recovery-")
        self.root = Path(self.temp.name)
        self.events = []
        def read(job):
            ledger = self.root / (job + ".json")
            return json.loads(ledger.read_text()) if ledger.exists() else {}
        def write(job, patch):
            state = read(job)
            state.update(patch)
            (self.root / (job + ".json")).write_text(json.dumps(state))
            return state
        self.core = reliability.PostProcessor(FFMPEG, FFPROBE, "transport-test", read, write,
            record=lambda event, **fields: self.events.append((event, fields)),
            lock_dir=self.root / "locks", reserve_bytes=1024)

    def tearDown(self):
        self.temp.cleanup()

    def test_counter_fixture_changes_only_header_counter_nibbles(self):
        original = self.clean.read_bytes()
        changed = self.cc_only.read_bytes()
        changed_positions = [i for i, (a, b) in enumerate(zip(original, changed)) if a != b]
        self.assertGreater(len(changed_positions), 1)
        self.assertTrue(all(i % 188 == 3 and (original[i] & 0xf0) == (changed[i] & 0xf0)
                            for i in changed_positions))
        self.assertEqual(ts_payload_hash(self.clean), ts_payload_hash(self.cc_only))
        for role in ("v", "a"):
            self.assertEqual(canonical_payload(self.clean, role), canonical_payload(self.cc_only, role))

    def test_old_strict_mux_reproduces_reported_packet_corrupt_failure(self):
        result = subprocess.run([FFMPEG, "-v", "warning", "-nostdin", "-y", "-xerror",
            "-err_detect", "explode", "-i", str(self.cc_only), "-c", "copy", str(self.root / "old.mp4")],
            capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("corrupt input packet", result.stderr)

    def test_header_only_counter_error_recovers_without_payload_loss(self):
        before = hashlib.sha256(self.cc_only.read_bytes()).hexdigest()
        final, probe = self.core.process("cc", [{"path": str(self.cc_only), "role": "media"}],
            self.root / "result.mp4", expected_duration=6, require_audio=True)
        self.assertTrue(final.is_file())
        self.assertEqual(hashlib.sha256(self.cc_only.read_bytes()).hexdigest(), before)
        self.assertEqual(probe["decodedFrames"], 72)
        for role in ("v", "a"):
            self.assertEqual(canonical_payload(self.cc_only, role), canonical_payload(final, role))
        commands = [fields.get("command", []) for event, fields in self.events if event == "process_start"]
        self.assertFalse(any("discardcorrupt" in " ".join(command) or "ignore_err" in " ".join(command)
                             for command in commands))

    def test_real_payload_damage_still_refuses_publication(self):
        target = self.root / "damaged.mp4"
        before = hashlib.sha256(self.payload_bad.read_bytes()).hexdigest()
        with self.assertRaises(reliability.PostprocessError):
            self.core.process("damaged", [{"path": str(self.payload_bad), "role": "media"}],
                target, expected_duration=6, require_audio=True)
        self.assertFalse(target.exists())
        self.assertEqual(hashlib.sha256(self.payload_bad.read_bytes()).hexdigest(), before)

    def test_missing_pes_is_not_accepted_even_if_decoder_exits_zero(self):
        target = self.root / "missing-pes.mp4"
        with self.assertRaises(reliability.PostprocessError):
            self.core.process("missing-pes", [{"path": str(self.pes_missing), "role": "media"}],
                target, expected_duration=6, require_audio=True)
        self.assertFalse(target.exists())

    def test_decoder_error_is_not_a_transport_warning(self):
        result = subprocess.run([FFMPEG, "-v", "warning", "-nostdin", "-err_detect", "explode",
            "-max_error_rate", "0", "-i", str(self.payload_bad), "-map", "0:v:0", "-map", "0:a?",
            "-fps_mode", "passthrough", "-f", "null", "-"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue("decoder" in result.stderr or "decoding" in result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
