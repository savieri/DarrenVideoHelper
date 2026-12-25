"""Resumable, local-only media postprocessing for DarrenVideoHelper.

No network inputs, access-control handling, decryption, or DRM operations live here.
Inputs are never deleted. Publication uses a same-filesystem hard link, so a crash
cannot expose a partial file and a pre-existing user file is never overwritten.
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit


class PostprocessError(RuntimeError):
    """A retryable postprocessing failure; inputs remain untouched."""


class ProcessError(PostprocessError):
    def __init__(self, stage, command, exit_code, stderr):
        self.stage, self.command, self.exit_code, self.stderr = stage, command, exit_code, stderr
        super().__init__(f"{stage}: process exited {exit_code}: {stderr[-1800:]}")


def redact(value):
    text = str(value)
    # Paths can themselves contain signed tokens. Export only URL host plus a
    # stable identity; neither credentials, path tokens nor query are exported.
    def url(match):
        raw = match.group(0)
        try:
            host = urlsplit(raw).hostname or "unknown"
        except ValueError:
            host = "invalid"
        return "https://" + host + "/<redacted-url>"
    text = re.sub(r"https?://[^\s\"<>]+", url, text)
    text = re.sub(r"(?i)((?:cookie|authorization|proxy-authorization|set-cookie)\s*:\s*)[^\r\n]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(\b(?:token|signature|password|secret|api[_-]?key)\s*[=:]\s*)[^\s,;]+", r"\1<redacted>", text)
    return text


def fingerprint(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise PostprocessError("Input is not a regular local file: " + str(path))
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise PostprocessError("Input changed while being inspected: " + str(path))
    return {"path": str(path.resolve()), "size": after.st_size, "sha256": digest.hexdigest()}


def finite(value, default=0):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (ValueError, TypeError):
        return default


class PostProcessor:
    def __init__(self, ffmpeg, ffprobe, build_id, read_state, write_state,
                 record=None, progress=None, lock_dir=None, reserve_bytes=64 * 1024 * 1024,
                 timeout=7200):
        self.ffmpeg, self.ffprobe, self.build_id = str(ffmpeg), str(ffprobe), str(build_id)
        self.read_state, self.write_state = read_state, write_state
        self.record = record or (lambda event, **fields: None)
        self.progress = progress or (lambda stage, message: None)
        self.lock_dir = Path(lock_dir or Path.home() / "Library/Application Support/DarrenVideoHelper/merge-locks")
        self.reserve_bytes = reserve_bytes
        self.timeout = timeout
        self._post = {}
        self._job = None

    def _save(self, **patch):
        self._post.update(patch, updatedAt=time.time(), buildId=self.build_id)
        self.write_state(self._job, {"postprocess": dict(self._post), "stage": self._post.get("stage"),
                                     "buildId": self.build_id})

    def _stage(self, stage, message):
        self._save(stage=stage)
        self.record("postprocess_stage", stage=stage, buildId=self.build_id)
        self.progress(stage, message)

    def _exit_code(self, stage, code):
        codes = dict((self.read_state(self._job) or {}).get("stageExitCodes") or {})
        codes[stage] = code
        self.write_state(self._job, {"exitCode": code, "stageExitCodes": codes})

    def _run(self, command, stage, timeout=None):
        safe = [redact(item) for item in command]
        started = time.monotonic()
        self.record("process_start", stage=stage, command=safe, buildId=self.build_id)
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, errors="replace", timeout=timeout or self.timeout,
                                    start_new_session=True)
        except OSError as error:
            self.record("process_exit", stage=stage, command=safe, exitCode=None, spawnError=redact(error),
                        stack=redact(traceback.format_exc()), stderr="", elapsed=time.monotonic() - started)
            self._exit_code(stage, None)
            raise PostprocessError(f"{stage}: unable to start process: {redact(error)}") from error
        except subprocess.TimeoutExpired as error:
            # subprocess.run kills and waits for its direct child. Local ffmpeg
            # and ffprobe do not launch helpers; there is no downloader tree here.
            stderr = error.stderr or b""
            if isinstance(stderr, bytes):
                stderr = stderr.decode(errors="replace")
            self.record("process_exit", stage=stage, command=safe, exitCode=None,
                        timedOut=True, stderr=redact(stderr), elapsed=time.monotonic() - started)
            self._exit_code(stage, None)
            raise PostprocessError(f"{stage} timed out; cached input and candidate retained") from error
        self.record("process_exit", stage=stage, command=safe, exitCode=result.returncode,
                    stderr=redact(result.stderr), elapsed=time.monotonic() - started)
        self._exit_code(stage, result.returncode)
        if result.returncode:
            raise ProcessError(stage, safe, result.returncode, redact(result.stderr))
        return result

    def _playlist(self, path):
        path = Path(path)
        if path.suffix.lower() not in (".m3u8", ".m3u"):
            return None
        references, duration = [], 0.0
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith(("#EXT-X-KEY", "#EXT-X-SESSION-KEY", "#EXT-X-MAP", "#EXT-X-STREAM-INF")):
                raise PostprocessError("Encrypted, initialization-map or nested playlists are not supported for local recovery")
            if line.startswith("#EXTINF:"):
                value = finite(line.split(":", 1)[1].split(",", 1)[0])
                if value <= 0:
                    raise PostprocessError("Invalid playlist segment duration")
                duration += value
            if not line or line.startswith("#"):
                continue
            if ":" in line or "\\" in line or Path(line).is_absolute():
                raise PostprocessError("Local recovery playlist must contain relative file paths only")
            reference = path.parent / line
            if reference.is_symlink() or not reference.is_file() or reference.resolve().parent != path.parent.resolve():
                raise PostprocessError("Local playlist segment must be a regular file in the same directory")
            if reference.suffix.lower() in (".m3u8", ".m3u"):
                raise PostprocessError("Nested local playlists are not supported")
            references.append(reference)
        if not references or duration <= 0 or "#EXT-X-ENDLIST" not in path.read_text(encoding="utf-8-sig"):
            raise PostprocessError("Local recovery playlist must be complete and contain media segments")
        return {"references": references, "duration": duration}

    def _input_options(self, path):
        if Path(path).suffix.lower() in (".m3u8", ".m3u"):
            self._playlist(path)
            return ["-protocol_whitelist", "file", "-allowed_extensions", "ALL"]
        return ["-protocol_whitelist", "file"]

    def _probe(self, path, stage="input_probe"):
        result = self._run([self.ffprobe, "-v", "warning", "-print_format", "json",
                            "-show_format", "-show_streams", *self._input_options(path), str(path)], stage, timeout=120)
        try:
            data = json.loads(result.stdout)
        except ValueError as error:
            raise PostprocessError("ffprobe returned malformed JSON") from error
        streams = [s for s in data.get("streams", []) if s.get("codec_type") in ("audio", "video")
                   and not s.get("disposition", {}).get("attached_pic")]
        if not streams:
            raise PostprocessError("No media streams in " + str(path))
        videos = [s for s in streams if s.get("codec_type") == "video"]
        audios = [s for s in streams if s.get("codec_type") == "audio"]
        playlist = self._playlist(path)
        duration = playlist["duration"] if playlist else finite((data.get("format") or {}).get("duration"))
        if duration <= 0:
            duration = max([finite(s.get("duration")) for s in streams] or [0])
        # Unknown durations are valid for raw streams at preflight, but never for
        # a published MP4. Full output decode is checked below as well.
        return {"streams": streams, "videoStreams": len(videos), "audioStreams": len(audios),
                "hasAudio": bool(audios), "duration": duration,
                "width": int(videos[0].get("width") or 0) if videos else 0,
                "height": int(videos[0].get("height") or 0) if videos else 0,
                "videoCodec": videos[0].get("codec_name", "") if videos else "",
                "audioCodec": audios[0].get("codec_name", "") if audios else "",
                "format": (data.get("format") or {}).get("format_name", ""),
                "fileSize": Path(path).stat().st_size,
                "warnings": [redact(result.stderr.strip())] if result.stderr.strip() else []}

    def _timeline(self, path):
        # Packet output is consumed incrementally: long/large files do not create
        # a multi-gigabyte JSON document in memory.
        command = [self.ffprobe, "-v", "warning", "-show_packets", "-show_entries",
                   "packet=stream_index,dts_time,pts_time,duration_time", "-of", "compact=p=0", *self._input_options(path), str(path)]
        self.record("process_start", stage="timestamps", command=[redact(x) for x in command])
        started = time.monotonic()
        previous, summary = {}, {"packets": 0, "regressions": 0, "missingDts": 0, "negativeDts": 0,
                                  "largeGaps": 0, "durationGaps": 0, "unknownDurations": 0, "nonIncreasingDts": 0, "streams": {}}
        # stderr is a disk-backed temporary file, avoiding pipe deadlock.
        import tempfile
        with tempfile.TemporaryFile(mode="w+t") as err:
            try:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=err, text=True, errors="replace", start_new_session=True)
            except OSError as error:
                self.record("process_exit", stage="timestamps", command=[redact(x) for x in command],
                            exitCode=None, spawnError=redact(error), stack=redact(traceback.format_exc()), stderr="")
                self._exit_code("timestamps", None)
                raise PostprocessError("Unable to start timestamp probe: " + redact(error)) from error
            timed_out = threading.Event()
            def terminate():
                timed_out.set()
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            timer = threading.Timer(self.timeout, terminate)
            timer.start()
            try:
                for line in process.stdout:
                    fields = dict(item.split("=", 1) for item in line.strip().split("|") if "=" in item)
                    if "stream_index" not in fields:
                        continue
                    stream = fields["stream_index"]
                    summary["packets"] += 1
                    stream_summary = summary["streams"].setdefault(stream, {"packets": 0, "start": None, "end": None, "durationGaps": 0, "maxPositiveGap": 0})
                    stream_summary["packets"] += 1
                    presentation = finite(fields.get("pts_time"), finite(fields.get("dts_time"), None))
                    packet_duration = max(0, finite(fields.get("duration_time")))
                    if presentation is not None:
                        stream_summary["start"] = presentation if stream_summary["start"] is None else min(stream_summary["start"], presentation)
                        endpoint = presentation + packet_duration
                        stream_summary["end"] = endpoint if stream_summary["end"] is None else max(stream_summary["end"], endpoint)
                    dts = finite(fields.get("dts_time"), None)
                    if dts is None:
                        summary["missingDts"] += 1
                        continue
                    if dts < 0:
                        summary["negativeDts"] += 1
                    old = previous.get(stream)
                    if old is not None:
                        old_dts, old_duration = old
                        if dts <= old_dts + .000001:
                            summary["nonIncreasingDts"] += 1
                        if old_duration > 0:
                            gap = dts - old_dts - old_duration
                            stream_summary["maxPositiveGap"] = max(stream_summary["maxPositiveGap"], gap)
                            if gap > max(.001, old_duration * .15):
                                summary["durationGaps"] += 1
                                stream_summary["durationGaps"] += 1
                        if dts < old_dts - 0.001:
                            summary["regressions"] += 1
                        if dts - old_dts > 5:
                            summary["largeGaps"] += 1
                    if packet_duration <= 0:
                        summary["unknownDurations"] += 1
                    previous[stream] = (dts, packet_duration)
                process.wait()
            except BaseException:
                process.kill()
                process.wait()
                raise
            finally:
                timer.cancel()
                process.stdout.close()
            err.seek(0)
            stderr = redact(err.read())
        self.record("process_exit", stage="timestamps", command=[redact(x) for x in command],
                    exitCode=process.returncode, stderr=stderr, timedOut=timed_out.is_set(),
                    elapsed=time.monotonic() - started, timeline=summary)
        self._exit_code("timestamps", process.returncode)
        if timed_out.is_set() or process.returncode:
            raise ProcessError("timestamps", command, process.returncode, stderr or "packet scan timeout")
        if not summary["packets"]:
            raise PostprocessError("No readable media packets")
        return summary

    def _disk(self, directory, bytes_needed):
        free = shutil.disk_usage(directory).free
        required = int(bytes_needed) + self.reserve_bytes
        self.record("disk_preflight", path=str(directory), freeBytes=free, requiredBytes=required)
        self._save(disk={"freeBytes": free, "requiredBytes": required})
        if free < required:
            raise PostprocessError(f"Insufficient disk space: free={free}, required={required}; cache retained")

    @contextmanager
    def _merge_slot(self):
        self.lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.lock_dir.is_symlink():
            raise PostprocessError("Merge lock directory must not be a symbolic link")
        # A single shared advisory lock bounds merges across native-host processes.
        with (self.lock_dir / "merge.lock").open("a+b") as lock:
            self._stage("merge_queued", "等待本地合并空位…")
            if os.name == "nt":
                import msvcrt
                lock.write(b"0"); lock.flush(); lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                self.record("merge_slot_acquired", pid=os.getpid())
                yield
            finally:
                self.record("merge_slot_released", pid=os.getpid())
                if os.name == "nt":
                    lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def inspect(self, job_id, path):
        self._job = job_id
        return self._probe(Path(path))

    def validate(self, job_id, path, expected_duration=0, require_audio=False, expected_height=0,
                 enforce_duration=True):
        self._job = job_id
        path = Path(path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size < 32:
            raise PostprocessError("Candidate is not a complete regular file")
        probe = self._probe(path, "validation_probe")
        if not any(fmt in probe["format"].split(",") for fmt in ("mov", "mp4")):
            raise PostprocessError("Candidate container is not MP4")
        if probe["videoStreams"] < 1 or probe["duration"] <= 0 or not probe["width"] or not probe["height"]:
            raise PostprocessError("Candidate video stream or duration is invalid")
        if require_audio and not probe["hasAudio"]:
            raise PostprocessError("Candidate is missing required audio")
        if expected_height and probe["height"] != int(expected_height):
            raise PostprocessError("Candidate height differs from selected media")
        expected = finite(expected_duration)
        if expected > 0 and abs(probe["duration"] - expected) > max(2.0, expected * 0.02):
            message = f"Duration mismatch: expected={expected:.3f}s actual={probe['duration']:.3f}s"
            if enforce_duration:
                raise PostprocessError(message)
            probe["warnings"].append(message + " (untrusted page duration)")
        timeline = self._timeline(path)
        # Some containers legitimately start with a negative DTS due to B-frame
        # reordering. Regressions within a stream indicate a damaged timeline.
        if timeline["regressions"]:
            raise PostprocessError("Output decode timestamps regress within a stream")
        video_index = str(next(stream["index"] for stream in probe["streams"] if stream.get("codec_type") == "video"))
        video_timeline = timeline["streams"].get(video_index) or {}
        if not video_timeline.get("packets"):
            raise PostprocessError("Candidate has a video stream header but no video packets")
        video_span = finite(video_timeline.get("end")) - finite(video_timeline.get("start"))
        if video_span > 0 and abs(video_span - probe["duration"]) > max(2, probe["duration"] * .02):
            raise PostprocessError("Video packet timeline does not cover the declared output duration")
        if require_audio:
            audio_indices = [str(stream["index"]) for stream in probe["streams"] if stream.get("codec_type") == "audio"]
            if not any((timeline["streams"].get(index) or {}).get("packets") for index in audio_indices):
                raise PostprocessError("Candidate has an audio stream header but no audio packets")
        command = [self.ffmpeg, "-hide_banner", "-v", "warning", "-xerror", "-err_detect", "explode",
                   "-nostdin", "-threads", "2", "-i", str(path), "-map", "0:v:0", "-map", "0:a?",
                   "-sn", "-dn", "-fps_mode", "passthrough", "-progress", "pipe:1", "-nostats", "-f", "null", "-"]
        result = self._run(command, "validation_decode")
        frames = re.findall(r"(?m)^frame=\s*(\d+)\s*$", result.stdout)
        if not frames or int(frames[-1]) < 1:
            raise PostprocessError("FFmpeg did not confirm any decoded video frames")
        probe["decodedFrames"] = int(frames[-1])
        if result.stderr.strip():
            probe["warnings"].append(redact(result.stderr.strip()))
        probe["timeline"] = timeline
        probe["warningCount"] = len(probe["warnings"])
        return probe

    def _compressed_hashes(self, path, has_audio):
        hashes = {}
        for role in (["video", "audio"] if has_audio else ["video"]):
            command = [self.ffmpeg, "-hide_banner", "-v", "warning", "-nostdin", "-xerror",
                       "-err_detect", "explode", "-protocol_whitelist", "file", "-i", str(path),
                       "-map", "0:v:0" if role == "video" else "0:a:0", "-c", "copy"]
            command += (["-bsf:v", "h264_mp4toannexb,filter_units=pass_types=1-5"] if role == "video"
                        else ["-bsf:a", "aac_adtstoasc"])
            command += ["-f", "streamhash", "-hash", "sha256", "-"]
            result = self._run(command, "recovery_payload_hash_" + role)
            matches = re.findall(r"SHA256=([0-9a-fA-F]{64})", result.stdout)
            if len(matches) != 1:
                raise PostprocessError("Unable to establish compressed " + role + " payload identity")
            hashes[role] = matches[0].lower()
        return hashes

    def _recover_transport(self, source, candidate, probe, timeline, command, identity):
        # -xerror treats a demuxer CORRUPT flag as fatal before decoding. A CC
        # mismatch exactly at a new PES can flag the previous, intact PES.
        # Repair the header in a private copy; all decoders remain strict.
        from ts_recovery import normalize_ts
        if probe.get("format") != "mpegts" or probe.get("videoCodec") != "h264" or probe.get("audioCodec") not in ("", "aac"):
            raise PostprocessError("Transport recovery supports only local H.264/AAC MPEG-TS; cache retained")
        if any(timeline.get(key) for key in ("regressions", "missingDts", "durationGaps", "unknownDurations", "nonIncreasingDts")):
            raise PostprocessError("Transport recovery refused: media timeline has missing/irregular packet durations or gaps")
        self._stage("merging", "校验 TS 传输连续性，保留所有媒体字节…")
        self._disk(candidate.parent, identity["size"] * 2.2)
        normalized = candidate.with_suffix(".normalized.ts")
        proof = self._post.get("transportRecovery") or {}
        if not (proof.get("sourceSha256") == identity["sha256"] and normalized.is_file()
                and not normalized.is_symlink() and fingerprint(normalized)["sha256"] == proof.get("normalizedSha256")):
            try:
                proof = normalize_ts(source, normalized)
            except RuntimeError as error:
                raise PostprocessError("Transport recovery refused: " + str(error)) from error
            if proof["sourceSha256"] != identity["sha256"]:
                raise PostprocessError("Source identity changed before continuity recovery")
            self._save(transportRecovery=proof)
        self.record("transport_header_recovery", **proof)
        # A genuine loss of an entire independently-decodable frame may produce
        # no decoder error. Gap checking above is mandatory in addition to decode.
        decode = [self.ffmpeg, "-hide_banner", "-v", "warning", "-xerror", "-err_detect", "explode",
                  "-nostdin", "-threads", "2", "-protocol_whitelist", "file", "-i", str(normalized),
                  "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-fps_mode", "passthrough",
                  "-progress", "pipe:1", "-nostats", "-f", "null", "-"]
        self._stage("validating", "完整解码输入，确认连续性修复没有掩盖内容损坏…")
        decoded = self._run(decode, "recovery_input_decode")
        frames = re.findall(r"(?m)^frame=\s*(\d+)\s*$", decoded.stdout)
        expected_frames = sum(v["packets"] for key, v in timeline["streams"].items()
                              if any(str(stream["index"]) == key and stream.get("codec_type") == "video" for stream in probe["streams"]))
        if not frames or int(frames[-1]) != expected_frames:
            raise PostprocessError("Input decoder frame count differs from retained video packet count")
        proof = {**proof, "inputDecodedFrames": int(frames[-1]),
                 "payloadHashes": self._compressed_hashes(normalized, probe["hasAudio"]),
                 "inputTimeline": timeline, "strictInputDecode": True}
        self._save(transportRecovery=proof)
        repaired = [str(normalized) if value == str(source) else value for value in command]
        self._stage("merging", "无损合并已严格验证的本地输入…")
        self._run(repaired, "transport_recovery_merging")

    def _verify_transport_conservation(self, candidate, output_probe):
        proof = self._post.get("transportRecovery") or {}
        if not proof.get("strictInputDecode"):
            return
        actual = self._compressed_hashes(candidate, output_probe["hasAudio"])
        if actual != proof["payloadHashes"]:
            raise PostprocessError("Recovered output compressed audio/video payload changed; refusing publication")
        if output_probe.get("decodedFrames") != proof["inputDecodedFrames"]:
            raise PostprocessError("Recovered output lost or duplicated decoded video frames")
        before = [v["packets"] for _, v in sorted(proof["inputTimeline"]["streams"].items(), key=lambda item: int(item[0]))]
        after = [v["packets"] for _, v in sorted(output_probe["timeline"]["streams"].items(), key=lambda item: int(item[0]))]
        if before != after:
            raise PostprocessError("Recovered output audio/video packet counts differ from input")
        self.record("transport_recovery_verified", payloadHashes=actual, inputPackets=before,
                    outputPackets=after, decodedFrames=output_probe["decodedFrames"], packetsDiscarded=0)
        self._save(transportRecovery={**proof, "outputPayloadHashes": actual, "outputPacketCounts": after,
                                      "verified": True, "packetsDiscarded": 0})

    def process(self, job_id, inputs, output_path, expected_duration=0, require_audio=False,
                expected_height=0, mode="single", enforce_duration=True):
        self._job = job_id
        output_path = Path(output_path).expanduser().absolute()
        if output_path.suffix.lower() != ".mp4":
            raise PostprocessError("Publication target must be an MP4")
        if mode not in ("single", "av", "concat"):
            raise PostprocessError("Unknown local-input mode")
        if not inputs or (mode == "single" and len(inputs) != 1):
            raise PostprocessError("Invalid local input count")
        if mode == "concat" and [entry.get("index") for entry in inputs] != list(range(len(inputs))):
            raise PostprocessError("Fragment indices must be explicit, unique and consecutive from zero")
        paths = [Path(entry["path"]).expanduser().absolute() for entry in inputs]
        if len(set(paths)) != len(paths):
            raise PostprocessError("Duplicate local input")
        if output_path in paths:
            # Revalidating a legacy final file does not need remux/publication;
            # caller can use validate() without risking accidental overwrite.
            raise PostprocessError("Publication target cannot also be an input")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.parent.is_symlink():
            raise PostprocessError("Publication directory must not be a symbolic link")
        self._post = dict((self.read_state(job_id) or {}).get("postprocess") or {})
        try:
            self._stage("input_check", "检查本地输入、分片顺序和媒体流…")
            identities = []
            for entry, path in zip(inputs, paths):
                playlist = self._playlist(path)
                identity = {**fingerprint(path), "role": entry.get("role", "media"), "index": entry.get("index")}
                if playlist:
                    identity["segments"] = [fingerprint(segment) for segment in playlist["references"]]
                    identity["size"] += sum(segment["size"] for segment in identity["segments"])
                identities.append(identity)
            identity_hash = hashlib.sha256(json.dumps(identities, sort_keys=True).encode()).hexdigest()
            validation_spec = {"expectedDuration": finite(expected_duration), "requireAudio": bool(require_audio),
                               "expectedHeight": int(expected_height or 0), "enforceDuration": bool(enforce_duration)}
            same_inputs = self._post.get("inputHash") == identity_hash and self._post.get("mode") == mode
            if not same_inputs:
                self._save(schema=1, inputHash=identity_hash, inputs=identities, mode=mode,
                           mergeComplete=False, validated=False, published=False, transportRecovery=None, validationSpec=validation_spec)
            elif self._post.get("validationSpec") != validation_spec:
                self._save(validated=False, validationSpec=validation_spec)
            # Candidate names derive from the job and inputs, never media titles.
            key = hashlib.sha256((job_id + identity_hash).encode()).hexdigest()[:24]
            candidate = output_path.parent / (".darren-" + key + ".pending.mp4")
            self._save(candidatePath=str(candidate), outputPath=str(output_path))
            if self._post.get("published") and output_path.is_file() and not output_path.is_symlink():
                if fingerprint(output_path).get("sha256") == self._post.get("publishedSha256"):
                    if not self._post.get("validated") or self._post.get("validatedBuild") != self.build_id:
                        self._stage("validating", "重新校验已发布成品…")
                        probe = self.validate(job_id, output_path, expected_duration, require_audio,
                                              expected_height, enforce_duration)
                        self._save(validated=True, validatedBuild=self.build_id, probe=probe)
                    self._stage("completed", "已验证成品仍完整。")
                    return output_path, self._post["probe"]
                raise PostprocessError("Published file changed; refusing to overwrite it")
            if output_path.exists():
                if (self._post.get("validated") and not output_path.is_symlink() and
                        fingerprint(output_path)["sha256"] == self._post.get("candidateSha256")):
                    self._save(published=True, publishedSha256=self._post["candidateSha256"])
                    self._stage("completed", "已恢复原子发布后的成品记录。")
                    return output_path, self._post["probe"]
                raise PostprocessError("Publication target already exists; refusing to overwrite it")
            # If the link succeeded just before a crash, ledger publication may
            # be absent. Recognize only the exact candidate inode or validated hash.
            probes = [self._probe(path) for path in paths]
            timelines = [self._timeline(path) for path in paths]
            self._save(inputProbe=[{k: v for k, v in probe.items() if k != "streams"} for probe in probes],
                       inputTimelines=timelines)
            for probe, timeline in zip(probes, timelines):
                if probe.get("format") == "mpegts" and timeline.get("durationGaps"):
                    from fractions import Fraction
                    for stream in probe["streams"]:
                        if stream.get("codec_type") != "video":
                            continue
                        try:
                            nominal = Fraction(stream.get("r_frame_rate") or "0/1")
                            average = Fraction(stream.get("avg_frame_rate") or "0/1")
                        except (ValueError, ZeroDivisionError):
                            continue
                        if nominal > 0 and nominal == average:
                            raise PostprocessError("MPEG-TS media timeline contains missing packet intervals; completeness cannot be established; cache retained")
            if mode == "single" and not probes[0]["videoStreams"]:
                raise PostprocessError("Single input has no video")
            if mode == "av":
                if len(inputs) != 2 or [entry.get("role") for entry in inputs] != ["video", "audio"]:
                    raise PostprocessError("AV input order must be video then audio")
                if not probes[0]["videoStreams"] or not probes[1]["audioStreams"]:
                    raise PostprocessError("AV input is missing its declared stream")
                if all(probe["duration"] > 0 for probe in probes):
                    if abs(probes[0]["duration"] - probes[1]["duration"]) > max(2, probes[0]["duration"] * .02):
                        raise PostprocessError("Input video/audio durations differ materially")
                require_audio = True
            if mode == "concat":
                signatures = [(p["format"], p["videoCodec"], p["audioCodec"], p["width"], p["height"], p["audioStreams"],
                               tuple(stream.get("time_base") for stream in p["streams"]))
                              for p in probes]
                if len(set(signatures)) != 1 or not probes[0]["videoStreams"]:
                    raise PostprocessError("Fragment stream layouts or codecs differ")
            input_duration = sum(p["duration"] for p in probes) if mode == "concat" else probes[0]["duration"]
            # Unknown/untrusted page duration is never substituted for known
            # actual input duration. Truncated remuxes fail even when page metadata
            # does not provide a duration.
            check_duration = finite(expected_duration) if enforce_duration and finite(expected_duration) else input_duration
            check_audio = require_audio or any(p["hasAudio"] for p in probes)
            if not (self._post.get("mergeComplete") and candidate.is_file() and
                    fingerprint(candidate).get("sha256") == self._post.get("candidateSha256")):
                self._save(mergeComplete=False, validated=False)
                with self._merge_slot():
                    self._disk(output_path.parent, sum(p["size"] for p in identities) * 1.1)
                    self._stage("merging", "正在无损合并本地缓存…")
                    if candidate.is_symlink():
                        raise PostprocessError("Candidate path is a symbolic link")
                    command = [self.ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "warning", "-xerror", "-err_detect", "explode"]
                    for path in paths:
                        if mode != "concat":
                            command += [*self._input_options(path), "-i", str(path)]
                    if mode == "concat":
                        listing = output_path.parent / (".darren-" + key + ".concat.txt")
                        if listing.is_symlink():
                            raise PostprocessError("Concat manifest path is a symbolic link")
                        def escaped(path):
                            return str(path).replace("'", "'\\''")
                        listing.write_text("".join("file '" + escaped(path) + "'\n" for path in paths))
                        listing.chmod(0o600)
                        command += ["-f", "concat", "-safe", "0", "-protocol_whitelist", "file", "-i", str(listing)]
                    if mode == "av":
                        command += ["-map", "0:v:0", "-map", "1:a:0"]
                    else:
                        command += ["-map", "0:v:0", "-map", "0:a?"]
                    command += ["-c", "copy", "-movflags", "+faststart", str(candidate)]
                    try:
                        self._run(command, "merging")
                    except ProcessError as error:
                        # Retry only an explicitly diagnosed timestamp failure.
                        # Corruption, malformed packets, codec failures and disk
                        # errors are never suppressed or repaired by dropping data.
                        timestamp_error = re.search(r"(?i)(non.?monoton(?:ous|ic).*dts|timestamps? (?:are )?unset|pts has no value|invalid.*(?:pts|dts))", error.stderr)
                        corrupt_error = re.search(r"(?i)(corrupt|invalid data|error.*decod|invalid (?:input )?packet)", error.stderr)
                        if corrupt_error and mode == "single" and re.search(r"(?i)(packet corrupt|corrupt input packet)", error.stderr):
                            self._recover_transport(paths[0], candidate, probes[0], timelines[0], command, identities[0])
                        elif timestamp_error and not corrupt_error:
                            repaired = list(command)
                            for position in reversed([i for i, value in enumerate(repaired) if value == "-i"]):
                                repaired[position:position] = ["-fflags", "+genpts"]
                            repaired[-1:-1] = ["-avoid_negative_ts", "make_zero"]
                            self.record("timestamp_repair_attempt", reason=error.stderr, policy="genpts; no packets discarded")
                            self._run(repaired, "timestamp_repair")
                        else:
                            raise
                    with candidate.open("rb") as stream:
                        os.fsync(stream.fileno())
                    candidate_id = fingerprint(candidate)
                    self._save(mergeComplete=True, candidateSha256=candidate_id["sha256"], validated=False)
            self._stage("validating", "检查时长、媒体流、时间戳并完整解码…")
            # Repeat validation after restart if candidate/spec/build changed.
            if not (self._post.get("validated") and self._post.get("validatedBuild") == self.build_id):
                probe = self.validate(job_id, candidate, check_duration, check_audio, expected_height, True)
                self._verify_transport_conservation(candidate, probe)
                self._save(validated=True, validatedBuild=self.build_id, probe=probe)
            else:
                probe = self._post["probe"]
            self._stage("publishing", "原子发布已验证 MP4…")
            self._disk(output_path.parent, 0)
            try:
                os.link(candidate, output_path)
            except FileExistsError as error:
                # Atomic publication already happened before an interrupted ledger
                # update. Only accept byte identity, never a filename coincidence.
                if output_path.is_symlink() or fingerprint(output_path)["sha256"] != self._post.get("candidateSha256"):
                    raise PostprocessError("Publication target exists and belongs to other content") from error
            with output_path.open("rb") as stream:
                os.fsync(stream.fileno())
            self._save(published=True, publishedSha256=self._post["candidateSha256"], failedStage=None, error="")
            try:
                directory = os.open(output_path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                # macOS does not support fsync on every directory filesystem.
                pass
            # Only our validated same-inode candidate may be removed, after the
            # durable publication ledger; downloaded inputs remain available.
            if candidate.is_file() and not candidate.is_symlink() and os.path.samefile(candidate, output_path):
                candidate.unlink()
            normalized = candidate.with_suffix(".normalized.ts")
            proof = self._post.get("transportRecovery") or {}
            if proof.get("verified") and normalized.is_file() and not normalized.is_symlink():
                if fingerprint(normalized)["sha256"] == proof.get("normalizedSha256"):
                    normalized.unlink()
            self._stage("completed", "下载、合并及验证完成。")
            return output_path, probe
        except Exception as error:
            failed_stage = self._post.get("stage")
            stack = redact(traceback.format_exc())
            self.record("postprocess_failure", stage=failed_stage, error=redact(error), stack=stack,
                        buildId=self.build_id, inputsRetained=True)
            self._save(failedStage=failed_stage, stage="postprocess_failed", error=redact(error), inputsRetained=True)
            raise
