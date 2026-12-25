"""Real-media regression tests. Every fixture is generated locally, with no network."""
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native"))
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / "native/reliability.py"
spec = importlib.util.spec_from_file_location("reliability", MODULE)
reliability = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reliability)
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory(prefix="darren-synthetic-")
        cls.media = Path(cls.fixtures.name)
        cls.video = cls.media / "synthetic.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=12", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                        "-t", "3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-g", "12", "-c:a", "aac", str(cls.video)], check=True)
        cls.ts = cls.media / "synthetic.ts"
        subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-i", str(cls.video), "-c", "copy",
                        "-f", "mpegts", str(cls.ts)], check=True)
        cls.audio = cls.media / "audio.m4a"
        subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-i", str(cls.video), "-vn", "-c", "copy", str(cls.audio)], check=True)
        cls.video_only = cls.media / "video.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-i", str(cls.video), "-an", "-c", "copy", str(cls.video_only)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="darren-core-test-")
        self.root = Path(self.temp.name)
        self.ledger, self.events, self.stages = {}, [], []
        self.core = self.make_core()

    def tearDown(self):
        self.temp.cleanup()

    def make_core(self, record=None):
        def read(job):
            path = self.root / (job + ".json")
            return json.loads(path.read_text()) if path.exists() else {}
        def write(job, patch):
            saved = read(job); saved.update(patch)
            (self.root / (job + ".json")).write_text(json.dumps(saved))
            return saved
        return reliability.PostProcessor(FFMPEG, FFPROBE, "test-build", read, write,
                                         record=record or (lambda event, **fields: self.events.append((event, fields))),
                                         progress=lambda stage, message: self.stages.append(stage),
                                         lock_dir=self.root / "locks", reserve_bytes=1024)

    def process(self, source=None, job="job", **kwargs):
        return self.core.process(job, [{"path": str(source or self.video), "role": "media"}],
                                 self.root / (job + ".mp4"), **kwargs)

    def test_normal_ts_preserves_input_and_publishes_only_after_decode(self):
        digest = reliability.fingerprint(self.ts)["sha256"]
        output, probe = self.process(self.ts, expected_duration=3, require_audio=True, expected_height=90)
        self.assertEqual(probe["videoStreams"], 1)
        self.assertTrue(probe["hasAudio"])
        self.assertGreater(probe["timeline"]["packets"], 1)
        self.assertEqual(reliability.fingerprint(self.ts)["sha256"], digest)
        self.assertIn("validating", self.stages)
        self.assertLess(self.stages.index("validating"), self.stages.index("publishing"))
        self.assertTrue(output.is_file())
        self.assertFalse(list(self.root.glob("*.pending.mp4")))
        self.assertTrue(any(event == "process_exit" and fields.get("stage") == "validation_decode"
                            and fields["exitCode"] == 0 for event, fields in self.events))

    def test_separate_audio_video(self):
        output, probe = self.core.process("av", [{"path": str(self.video_only), "role": "video"},
                                               {"path": str(self.audio), "role": "audio"}],
                                          self.root / "av.mp4", mode="av", expected_duration=3)
        self.assertTrue(output.exists()); self.assertTrue(probe["hasAudio"])

    def test_ordered_concat(self):
        second = self.root / "second.ts"; shutil.copyfile(self.ts, second)
        output, probe = self.core.process("concat", [{"path": str(self.ts), "index": 0},
                                                   {"path": str(second), "index": 1}],
                                          self.root / "concat.mp4", mode="concat", expected_duration=6)
        self.assertTrue(output.is_file()); self.assertAlmostEqual(probe["duration"], 6, delta=.2)

    def test_missing_or_out_of_order_fragment_refused(self):
        with self.assertRaisesRegex(reliability.PostprocessError, "indices"):
            self.core.process("badorder", [{"path": str(self.ts), "index": 1}, {"path": str(self.video), "index": 0}],
                              self.root / "badorder.mp4", mode="concat")
        self.assertFalse((self.root / "badorder.mp4").exists())

    def test_corrupt_input_is_never_published_and_has_diagnostics(self):
        bad = self.root / "bad.ts"
        content = bytearray(self.ts.read_bytes())
        content[len(content)//3:len(content)//3+188*8] = b"\x00" * (188*8)
        bad.write_bytes(content)
        with self.assertRaises(reliability.PostprocessError):
            self.process(bad, expected_duration=3)
        self.assertTrue(bad.exists()); self.assertFalse((self.root / "job.mp4").exists())
        failures = [fields for event, fields in self.events if event == "postprocess_failure"]
        self.assertTrue(failures); self.assertIn("stack", failures[0])
        exits = [fields for event, fields in self.events if event == "process_exit" and fields["exitCode"]]
        self.assertTrue(exits); self.assertTrue(any(fields["stderr"] for fields in exits))

    def test_disk_preflight_preserves_cache_and_skips_merge(self):
        with patch.object(reliability.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(100, 99, 1)):
            with self.assertRaisesRegex(reliability.PostprocessError, "disk"):
                self.process()
        self.assertFalse((self.root / "job.mp4").exists())
        self.assertTrue(self.video.exists())
        self.assertFalse(any(event == "process_start" and fields["stage"] == "merging" for event, fields in self.events))

    def test_restart_after_merge_reuses_candidate(self):
        original = self.core.validate
        def unavailable(*args, **kwargs):
            raise reliability.PostprocessError("simulated validation outage")
        self.core.validate = unavailable
        with self.assertRaisesRegex(reliability.PostprocessError, "outage"):
            self.process()
        saved = self.core.read_state("job")["postprocess"]
        self.assertTrue(saved["mergeComplete"]); self.assertTrue(Path(saved["candidatePath"]).exists())
        self.events.clear(); self.core = self.make_core()
        output, _ = self.process()
        self.assertTrue(output.exists())
        self.assertFalse(any(event == "process_start" and fields["stage"] == "merging" for event, fields in self.events))

    def test_restart_after_publication_recognizes_exact_candidate(self):
        original = self.core._save
        def interrupted(**patch):
            if patch.get("published"):
                raise RuntimeError("simulated crash after link")
            return original(**patch)
        self.core._save = interrupted
        with self.assertRaisesRegex(RuntimeError, "crash"):
            self.process()
        self.assertTrue((self.root / "job.mp4").exists())
        self.core = self.make_core()
        output, _ = self.process()
        self.assertTrue(output.exists())
        self.assertTrue(self.core.read_state("job")["postprocess"]["published"])

    def test_existing_user_output_never_overwritten(self):
        target = self.root / "job.mp4"; target.write_bytes(b"user-owned-content")
        with self.assertRaisesRegex(reliability.PostprocessError, "already exists"):
            self.process()
        self.assertEqual(target.read_bytes(), b"user-owned-content")

    def test_duration_and_required_audio_checks_are_enforced(self):
        with self.assertRaisesRegex(reliability.PostprocessError, "Duration"):
            self.process(expected_duration=90)
        self.assertFalse((self.root / "job.mp4").exists())
        with self.assertRaisesRegex(reliability.PostprocessError, "audio"):
            self.core.validate("validation", self.video_only, require_audio=True)

    def test_stderr_warning_alone_does_not_invalidate_good_file(self):
        original = self.core._run
        def warning(command, stage, timeout=None):
            result = original(command, stage, timeout)
            if stage == "validation_probe":
                result.stderr += "nonfatal tool warning\n"
            return result
        self.core._run = warning
        probe = self.core.validate("validation", self.video, 3, True)
        self.assertGreaterEqual(probe["warningCount"], 1)

    def test_local_playlist_fingerprints_segments_and_rejects_network(self):
        segment = self.root / "segment.ts"; shutil.copyfile(self.ts, segment)
        playlist = self.root / "local.m3u8"
        playlist.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:3\n#EXTINF:3.0,\nsegment.ts\n#EXT-X-ENDLIST\n")
        output, _ = self.process(playlist, expected_duration=3)
        saved = self.core.read_state("job")["postprocess"]
        self.assertEqual(len(saved["inputs"][0]["segments"]), 1)
        self.assertTrue(output.exists())
        playlist.write_text("#EXTM3U\n#EXTINF:3,\nhttps://invalid.test/s.ts?token=secret\n#EXT-X-ENDLIST\n")
        with self.assertRaisesRegex(reliability.PostprocessError, "relative"):
            self.process(playlist, job="network")

    def test_negative_timestamps_checked_and_valid_stream_is_preserved(self):
        negative = self.root / "negative.ts"
        subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-y", "-i", str(self.video), "-c", "copy",
                        "-output_ts_offset", "-1", "-mpegts_copyts", "1", "-f", "mpegts", str(negative)], check=True)
        output, probe = self.process(negative)
        self.assertTrue(output.exists()); self.assertEqual(probe["timeline"]["regressions"], 0)

    def test_spawn_failure_has_no_fabricated_exit_code(self):
        self.core.ffprobe = str(self.root / "missing-ffprobe")
        with self.assertRaises(reliability.PostprocessError):
            self.process()
        exits = [fields for event, fields in self.events if event == "process_exit"]
        self.assertIsNone(exits[0]["exitCode"])
        self.assertIn("spawnError", exits[0]); self.assertIn("stack", exits[0])
        self.assertIn("input_probe", self.core.read_state("job")["stageExitCodes"])

    def test_published_output_rechecked_when_validation_requirements_change(self):
        self.process()
        with self.assertRaisesRegex(reliability.PostprocessError, "Duration"):
            self.process(expected_duration=90)

    def test_redaction_removes_credentials_query_path_tokens_and_headers(self):
        value = reliability.redact("https://user:pass@example.com/private-token/media?token=secret\nCookie: id=secret\nAuthorization: Bearer secret\npassword=secret")
        self.assertNotIn("secret", value); self.assertNotIn("private-token", value); self.assertNotIn("user:pass", value)

    def test_input_change_invalidates_candidate(self):
        source = self.root / "source.mp4"; shutil.copyfile(self.video, source)
        self.core.validate = lambda *args, **kwargs: (_ for _ in ()).throw(reliability.PostprocessError("outage"))
        with self.assertRaises(reliability.PostprocessError):
            self.process(source)
        old = self.core.read_state("job")["postprocess"]["inputHash"]
        shutil.copyfile(self.ts, source)
        self.core = self.make_core(); self.process(source)
        self.assertNotEqual(old, self.core.read_state("job")["postprocess"]["inputHash"])


class LockTests(unittest.TestCase):
    def test_merge_slot_is_exclusive_across_processes(self):
        with tempfile.TemporaryDirectory(prefix="darren-lock-test-") as folder:
            program = """
import importlib.util, pathlib, sys, time
spec=importlib.util.spec_from_file_location('r',sys.argv[1]);r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
root=pathlib.Path(sys.argv[2]); name=sys.argv[3]
p=r.PostProcessor('ffmpeg','ffprobe','test',lambda _: {},lambda *_: None,lock_dir=root/'locks')
with p._merge_slot():
 with (root/'events').open('a') as f: f.write(name+' enter '+str(time.monotonic())+'\\n')
 time.sleep(.25)
 with (root/'events').open('a') as f: f.write(name+' exit '+str(time.monotonic())+'\\n')
"""
            processes = [subprocess.Popen([os.sys.executable, "-c", program, str(MODULE), folder, str(i)]) for i in range(3)]
            for process in processes:
                self.assertEqual(process.wait(timeout=15), 0)
            events = [line.split() for line in (Path(folder) / "events").read_text().splitlines()]
            self.assertEqual([line[1] for line in events], ["enter", "exit"] * 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
