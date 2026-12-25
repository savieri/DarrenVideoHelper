#!/usr/bin/env python3
import hashlib
import traceback
import uuid
import signal
from contextlib import contextmanager
import json
import logging
import os
import queue
import re
import select
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from logging.handlers import RotatingFileHandler
from urllib.parse import urlparse, urlsplit, urlunsplit, parse_qsl

HOST_VERSION = "1.2.4"
BUILD_ID = "darren-v1.2.4-cache.1"
SOURCE_HASH = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
DEFAULT_OUTPUT_DIR = Path.home() / "Downloads" / "video_downloads"
LOG_PATH = Path(os.environ.get("VIDEO_HELPER_LOG_PATH") or Path.home() / "Library/Logs/DarrenVideoHelper/native-host.log")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
SIDE_EXTENSIONS = IMAGE_EXTENSIONS | {
    ".description",
    ".json",
    ".part",
    ".temp",
    ".tmp",
    ".vtt",
    ".srt",
}
LOGGER = logging.getLogger("DarrenVideoHelper.native")
TERMINAL_JOB_TYPES = {}
JOB_CONTEXT = {}
TOOL_CACHE = {}
TOOL_VERSIONS = {}
DOWNLOAD_IDLE_TIMEOUT = 90
NATIVE_INPUT = None
STATE_DIR = Path(os.environ.get("VIDEO_HELPER_STATE_DIR") or Path.home() / "Library/Application Support/DarrenVideoHelper/jobs")


class OutputValidationError(RuntimeError):
    pass


class OutputValidationTimeout(OutputValidationError):
    pass


class DownloadTimedOut(RuntimeError):
    pass


class JobBusy(RuntimeError):
    pass


def state_path(job_id):
    return STATE_DIR / (hashlib.sha256(job_id.encode()).hexdigest() + ".json")


def read_state(job_id):
    try:
        return json.loads(state_path(job_id).read_text())
    except (OSError, ValueError):
        return {}


def write_state(job_id, patch):
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved = read_state(job_id)
    if (saved.get("status") == "completed" and patch.get("status", "completed") != "completed"
            and not patch.get("verificationFailure")):
        LOGGER.info("job=%s IGNORED_STALE_TERMINAL_UPDATE COMPLETED -> %s attempt=%s",
                    job_id, patch.get("status"), patch.get("attemptId"))
        return saved
    incoming_attempt = patch.get("attemptId")
    current_attempt = saved.get("currentAttemptId")
    if (incoming_attempt and current_attempt and incoming_attempt != current_attempt
            and patch.get("status") != "completed"):
        LOGGER.info("job=%s ignored stale callback attempt=%s currentAttempt=%s status=%s",
                    job_id, incoming_attempt, current_attempt, patch.get("status"))
        return saved
    saved.update(patch)
    saved.update(jobId=job_id, updatedAt=time.time())
    target = state_path(job_id)
    temporary = target.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(saved, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(0o600)
    os.replace(temporary, target)
    return saved


@contextmanager
def job_lock(job_id):
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = state_path(job_id).with_suffix(".lock").open("a+b")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0); lock.write(b"0"); lock.flush(); lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise JobBusy("同一任务仍在运行，未启动第二个下载进程。") from error
        yield
    finally:
        lock.close()


def emit_event(payload, notify=True):
    job_id = payload.get("jobId")
    context = JOB_CONTEXT.get(job_id, {})
    payload.setdefault("attemptId", context.get("attemptId", ""))
    payload.setdefault("buildId", BUILD_ID)
    payload.setdefault("sourceHash", SOURCE_HASH)
    event = payload.get("event") or payload.get("type")
    states = {"download_started": "downloading", "finalizing": "finalizing",
              "completed": "completed", "failed": "failed", "incomplete": "incomplete"}
    if job_id and event in states:
        if states[event] in ("completed", "failed", "incomplete"):
            saved_state = read_state(job_id)
            payload["exitCode"] = saved_state.get("exitCode")
            payload["stage"] = (saved_state.get("postprocess") or {}).get("failedStage") or saved_state.get("stage", "")
            payload["failedStage"] = (saved_state.get("postprocess") or {}).get("failedStage")
            payload["diskSpace"] = (saved_state.get("postprocess") or {}).get("disk")
            payload["canResume"] = bool(saved_state.get("downloadComplete") or saved_state.get("workDir"))
            payload["stageExitCodes"] = saved_state.get("stageExitCodes", {})
            with job_log(job_id) as record:
                record(event, message=redacted_output(payload.get("message", "")),
                       error=redacted_output(payload.get("error", "")))
        saved = write_state(job_id, {**payload, "status": states[event]})
        if event == "completed" and saved.get("expireCache"):
            try:
                import cache_policy
                if cache_policy.collect(sys.modules[__name__], job_id, True):
                    payload["canResume"] = False
            except Exception:
                LOGGER.warning("Cache maintenance deferred")
        LOGGER.info("job=%s attempt=%s terminal_transition=%s basename=%s", job_id,
                    payload.get("attemptId"), states[event], Path(saved.get("outputPath") or "").name)
    if notify:
        send_message(payload)


def incomplete(job_id, message, details=""):
    if job_id in TERMINAL_JOB_TYPES:
        return
    emit_event({"type": "incomplete", "event": "incomplete", "jobId": job_id,
                "message": message, "error": message, "details": diagnostic_details(details or message),
                "retryable": True, "validationPending": bool(read_state(job_id).get("validationPending"))})
    TERMINAL_JOB_TYPES[job_id] = "incomplete"


def stop_process(process):
    if process and process.poll() is None:
        try:
            if os.name != "nt":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass
            process.wait()



def setup_logging():
    if LOGGER.handlers:
        return
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOGGER.addHandler(handler)
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False
    except OSError:
        LOGGER.addHandler(logging.NullHandler())


def redacted_url(value):
    try:
        parsed = urlsplit(str(value))
        if parsed.scheme not in ("http", "https"):
            return str(value)
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], "/<redacted-path>", "", ""))
    except (TypeError, ValueError):
        return "<invalid-url>"


def redacted_output(line):
    # yt-dlp can echo the full signed URL even when the command log is redacted.
    text = re.sub(r"https?://[^\s\"<>]+", lambda match: redacted_url(match.group(0)), str(line))
    return re.sub(r"(?i)((?:cookie|authorization)\s*:\s*)[^\r\n]+", r"\1<redacted>", text)


def redacted_command(command):
    result = []
    redact_next = False
    for value in command:
        text = str(value)
        if redact_next:
            result.append("<redacted>")
            redact_next = False
            continue
        result.append(redacted_url(text) if text.startswith(("http://", "https://")) else text)
        if text in ("--add-header", "--cookies", "--cookies-from-browser", "-headers"):
            redact_next = True
    return result


def scrub_diagnostic(value):
    if isinstance(value, dict):
        return {k: ("<redacted>" if k.lower() in ("cookie", "authorization", "headers", "token", "password", "key")
                    else scrub_diagnostic(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_diagnostic(v) for v in value]
    return redacted_output(value) if isinstance(value, str) else value


def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_tool_candidates(name):
    names = [name]
    if os.name == "nt" and not name.lower().endswith(".exe"):
        names.insert(0, f"{name}.exe")

    roots = [
        app_dir() / "bin",
        app_dir(),
        Path(getattr(sys, "_MEIPASS", app_dir())) / "bin",
    ]
    for root in roots:
        for item in names:
            yield root / item


class NativePipeClosed(RuntimeError):
    pass


def read_message():
    raw_length = sys.stdin.buffer.read(4)
    if not raw_length:
        return None
    if len(raw_length) != 4:
        raise RuntimeError("Invalid native messaging frame.")
    message_length = struct.unpack("<I", raw_length)[0]
    if message_length <= 0 or message_length > 64 * 1024 * 1024:
        raise RuntimeError("Native message is too large.")
    data = sys.stdin.buffer.read(message_length)
    if len(data) != message_length:
        raise RuntimeError("Incomplete native message.")
    return json.loads(data.decode("utf-8"))


def send_message(payload):
    if "--recover-job" in sys.argv:
        print(json.dumps(scrub_diagnostic(payload), ensure_ascii=False))
        return
    encoded = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    try:
        sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
        sys.stdout.buffer.write(encoded)
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError) as error:
        raise NativePipeClosed(str(error))


def job_log_path(job_id):
    return state_path(job_id).with_suffix(".jsonl")


@contextmanager
def job_log(job_id):
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(job_log_path(job_id), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8", buffering=1) as log:
        def record(event, **fields):
            log.write(json.dumps({"time": time.time(), "event": event,
                                  "attemptId": JOB_CONTEXT.get(job_id, {}).get("attemptId", ""),
                                  "buildId": BUILD_ID, "sourceHash": SOURCE_HASH,
                                  **scrub_diagnostic(fields)}, ensure_ascii=False) + "\n")
        yield record


def diagnostic_page(job_id, offset):
    try:
        with job_log_path(job_id).open(encoding="utf-8") as log:
            log.seek(offset)
            data = log.read(32 * 1024)
            return {"data": data, "offset": log.tell(), "done": not log.read(1)}
    except FileNotFoundError:
        return {"data": "", "offset": 0, "done": True}


def diagnostic_details(details=""):
    items = [str(details).strip()] if details else []
    items.append(f"Native host log: {LOG_PATH}")
    return "\n".join(item for item in items if item)


def progress(job_id, message, percent=None, speed="", eta="", line="", stage="downloading"):
    if job_id in TERMINAL_JOB_TYPES:
        LOGGER.info(
            "job=%s ignored late progress after terminal=%s",
            job_id,
            TERMINAL_JOB_TYPES[job_id],
        )
        return False
    payload = {
        "type": "progress",
        "jobId": job_id,
        "message": message,
        "stage": stage,
    }
    if percent is not None:
        payload["percent"] = percent
    if speed:
        payload["speed"] = speed
    if eta:
        payload["eta"] = eta
    if line:
        payload["line"] = line.rstrip()
    write_state(job_id, {"stage": stage})
    emit_event(payload)
    return True


def complete(job_id, output_path, probe, notify=True):
    if job_id in TERMINAL_JOB_TYPES:
        LOGGER.info(
            "job=%s ignored duplicate complete after terminal=%s",
            job_id,
            TERMINAL_JOB_TYPES[job_id],
        )
        return False
    emit_event({
        "type": "complete",
        "event": "completed",
        "jobId": job_id,
        "message": "下载完成，已输出 MP4。",
        "outputPath": str(output_path),
        "fileSize": probe.get("fileSize", 0),
        "duration": probe.get("duration", 0),
        "width": probe.get("width", 0),
        "height": probe.get("height", 0),
        "videoStreams": probe.get("videoStreams", 0),
        "audioStreams": probe.get("audioStreams", 0),
        "hasAudio": probe.get("hasAudio", False),
        "videoCodec": probe.get("videoCodec", ""),
        "audioCodec": probe.get("audioCodec", ""),
        "warningCount": probe.get("warningCount", 0),
        "warnings": probe.get("warnings", []),
        "unverifiedOutput": False,
        "verificationFailure": False,
        "validationPending": False,
        "stage": "completed",
        "error": "",
        "details": "",
    }, notify=notify)
    TERMINAL_JOB_TYPES[job_id] = "complete"
    LOGGER.info("JOB_TERMINAL: job=%s -> COMPLETED attempt=%s", job_id,
                JOB_CONTEXT.get(job_id, {}).get("attemptId"))
    return True


def fail(job_id, message, reason="", details=""):
    if job_id in TERMINAL_JOB_TYPES:
        LOGGER.info(
            "job=%s ignored late error after terminal=%s error=%s",
            job_id,
            TERMINAL_JOB_TYPES[job_id],
            str(reason or message).split("\n", 1)[0],
        )
        return False
    emit_event({
        "type": "error",
        "event": "failed",
        "jobId": job_id,
        "message": message,
        "error": reason or message,
        "details": diagnostic_details(details or reason or message),
    })
    TERMINAL_JOB_TYPES[job_id] = "error"
    LOGGER.info("JOB_TERMINAL: job=%s -> FAILED attempt=%s", job_id,
                JOB_CONTEXT.get(job_id, {}).get("attemptId"))
    return True


def sanitize_filename(value):
    value = value or "video"
    value = re.sub(r"[\x00-\x1f]", " ", value)
    value = re.sub(r'[\\/:*?"<>|]+', " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if not value:
        value = "video"
    return value[:150]


def validate_url(url):
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise RuntimeError("站点不支持或 yt-dlp 无法解析当前页面/视频流。")
    return url


def tool_path(name):
    if name in TOOL_CACHE:
        return TOOL_CACHE[name]
    candidates = list(bundled_tool_candidates(name))
    if os.environ.get("VIDEO_HELPER_ALLOW_EXTERNAL_TOOLS") == "1":
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
        candidates += [Path(prefix) / name for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")]
    for candidate in dict.fromkeys(candidates):
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        try:
            check = subprocess.run([str(candidate), "-version" if name in ("ffmpeg", "ffprobe") else "--version"],
                                   capture_output=True, timeout=60 if name == "yt-dlp" else 15)
            if check.returncode != 0:
                LOGGER.warning("tool=%s unusable candidate=%s exit=%s", name, candidate, check.returncode)
                continue
        except (OSError, subprocess.TimeoutExpired):
            continue
        TOOL_CACHE[name] = str(candidate)
        output = getattr(check, "stdout", None)
        TOOL_VERSIONS[name] = output.decode(errors="replace").splitlines()[0] if output and isinstance(output, bytes) else ""
        LOGGER.info("tool=%s verified path=%s version=%s", name, candidate, TOOL_VERSIONS[name])
        return str(candidate)
    raise FileNotFoundError(name)


def quality_selector(quality):
    value = str(quality or "best").lower()
    if value == "best":
        return "bv*+ba/best"
    match = re.search(r"(\d{3,4})", value)
    if not match:
        return "bv*+ba/best"
    height = int(match.group(1))
    return f"bv*[height<={height}]+ba/best[height<={height}]/best"


def build_ytdlp_command(message, target_url, output_dir, output_name):
    ytdlp = tool_path("yt-dlp")
    tool_path("ffmpeg")

    url = validate_url(target_url)
    page_url = message.get("pageUrl") or ""
    headers = message.get("headers") or {}
    settings = message.get("settings") or {}
    direct_media = message.get("kind") in ("hls_master", "hls_media", "mp4", "webm")
    auto_cookies = settings.get("autoCookies", True) and not direct_media and not headers.get("cookie")
    selected_quality = message.get("qualityPreference") or settings.get("defaultQuality") or "best"
    selector = quality_selector(selected_quality)
    if message.get("renditionUrl"):
        url_value = validate_url(message["renditionUrl"]).replace('"', '%22')
        video = f'bv*[url="{url_value}"]'
        if message.get("renditionAudioUrl"):
            audio_value = validate_url(message["renditionAudioUrl"]).replace('"', '%22')
            selector = f'{video}+ba[url="{audio_value}"]'
        else:
            selector = f'b[url="{url_value}"]/{video}'

    command = [
        ytdlp,
        "--ignore-config",
        "--newline",
        "--ffmpeg-location",
        tool_path("ffmpeg"),
        "--no-playlist",
        "--continue",
        "--retries",
        "5",
        "--fragment-retries",
        "8",
        "--retry-sleep",
        "fragment:exp=1:10",
        "--socket-timeout",
        "20",
        "--no-write-thumbnail",
        "--no-write-info-json",
        "--no-write-playlist-metafiles",
        "--no-embed-thumbnail",
        "--no-write-description",
        "--no-write-comments",
        "--no-write-subs",
        "--no-embed-metadata",
        "--no-embed-chapters",
        "--merge-output-format",
        "mp4",
        "--fixup",
        "never",
        "--keep-video",
        "--hls-prefer-native",
        "--compat-options",
        "no-direct-merge",
        "--referer",
        headers.get("referer") or message.get("referer") or page_url or url,
        "-f",
        selector,
        "-P",
        str(output_dir),
        "-P",
        f"temp:{output_dir}",
        "-o",
        output_name,
    ]

    if message.get("kind") in ("hls_master", "hls_media"):
        command[command.index("--retries") + 1] = "0"
        command[command.index("--fragment-retries") + 1] = "2"
        command.append("--abort-on-unavailable-fragments")
    if auto_cookies:
        command.extend(["--cookies-from-browser", "chrome"])

    user_agent = headers.get("user-agent")
    if user_agent:
        command.extend(["--user-agent", user_agent])

    add_headers = []
    cookie = headers.get("cookie")
    origin = headers.get("origin")
    accept = headers.get("accept")
    accept_language = headers.get("accept-language")
    if cookie:
        add_headers.append(f"Cookie: {clean_header_value(cookie)}")
    if origin:
        add_headers.append(f"Origin: {origin}")
    if accept:
        add_headers.append(f"Accept: {accept}")
    if accept_language:
        add_headers.append(f"Accept-Language: {accept_language}")

    for header in add_headers:
        command.extend(["--add-header", header])

    command.append(url)
    return command


def matching_files(output_dir, stems, since):
    # Literal matching: titles may contain [brackets], which are glob syntax.
    return [p for p in output_dir.iterdir() if p.is_file() and not p.is_symlink()
            and any(p.name == stem + ".mp4" or p.name.startswith(stem + ".") for stem in stems)]


def exact_mp4_file(output_dir, stem, since):
    # Ownership comes from the fixed job ledger, never filesystem mtime.
    path = output_dir / f"{stem}.mp4"
    return path if path.is_file() and not path.is_symlink() else None


def job_temp_dir(output_dir, stem):
    return output_dir / ".darren-video-helper" / hashlib.sha256(stem.encode()).hexdigest()[:24]


def resume_sidecar(suffix):
    return re.fullmatch(r"(?:\.f[\w-]+)?\.(?:mp4|m4a|webm)\.(?:part|ytdl)", suffix)


def cleanup_sidecars(output_dir, stems, since, keep_path=None, discard_resume=False):
    removed = []
    if not keep_path:
        return removed
    for stem in set(stems):
        temp = job_temp_dir(output_dir, stem)
        candidates = matching_files(output_dir, [stem], since)
        if temp.is_dir() and not temp.is_symlink() and not temp.parent.is_symlink():
            candidates.extend(matching_files(temp, [stem], since))
        for path in candidates:
            suffix = path.name[len(stem):]
            fragment = re.fullmatch(r"(?:\.f[\w-]+)?\.(?:mp4|m4a|webm)\.part-Frag\d+(?:\.part)?", suffix)
            success_temp = resume_sidecar(suffix) or re.fullmatch(r"(?:\.f[\w-]+)?\.(?:mp4|m4a|webm)\.(?:temp|tmp)", suffix)
            intermediate = re.fullmatch(r"\.f[\w-]+\.(?:mp4|m4a|webm)", suffix)
            disposable = success_temp or intermediate or suffix == ".temp.mp4" or (path.parent == temp and suffix == ".mp4")
            if not (fragment or ((keep_path or discard_resume) and disposable)):
                continue
            try:
                path.unlink()
                removed.append(path.name)
            except OSError as error:
                LOGGER.warning("cleanup failed basename=%s error=%s", path.name, error)
        if not temp.parent.is_symlink():
            for folder in (temp, temp.parent):
                try:
                    folder.rmdir()
                except OSError:
                    pass
    LOGGER.info("cleanup stems=%s success=%s removed=%s", stems, bool(keep_path), removed)
    return removed


def ffprobe_info(path):
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("输出文件不存在或不是普通文件。")
    if path.stat().st_size < 32:
        raise RuntimeError("输出文件过小，不能算下载成功。")
    ffprobe = tool_path("ffprobe")
    process = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_packets",
            "-show_entries",
            "packet=stream_index",
            "-read_intervals",
            "%+#128",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=60,
    )
    if process.returncode != 0 or process.stderr.strip():
        raise RuntimeError(process.stderr or process.stdout or "ffprobe failed.")

    data = json.loads(process.stdout or "{}")
    video_streams = [
        stream for stream in data.get("streams", [])
        if stream.get("codec_type") == "video" and not stream.get("disposition", {}).get("attached_pic")
    ]
    if not video_streams:
        raise RuntimeError("输出文件没有 video stream，不能算下载成功。")

    video = video_streams[0]
    if not any(packet.get("stream_index") == video.get("index") for packet in data.get("packets", [])):
        raise RuntimeError("MP4 开头没有可读取的视频数据。")
    audio_streams = [
        stream for stream in data.get("streams", [])
        if stream.get("codec_type") == "audio"
    ]
    fmt = data.get("format") or {}
    if not any(x in (fmt.get("format_name") or "").split(",") for x in ("mov", "mp4")):
        raise RuntimeError("输出容器不是已封装的 MP4。")
    duration = float(fmt.get("duration") or video.get("duration") or 0)
    size = int(fmt.get("size") or path.stat().st_size)
    if duration <= 0.5:
        raise RuntimeError("输出文件时长无效，不能算下载成功。")
    return {
        "fileSize": size,
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "videoStreams": len(video_streams),
        "audioStreams": len(audio_streams),
        "hasAudio": bool(audio_streams),
        "videoCodec": str(video.get("codec_name") or ""),
        "audioCodec": str(audio_streams[0].get("codec_name") or "") if audio_streams else "",
    }


def remux_to_mp4(job_id, input_path):
    if input_path.suffix.lower() == ".mp4":
        return input_path

    ffmpeg = tool_path("ffmpeg")
    output_path = input_path.with_suffix(".mp4")
    if output_path.exists():
        output_path = input_path.with_name(f"{input_path.stem}.{int(time.time())}.mp4")

    progress(job_id, "正在用 ffmpeg 转封装为 MP4...", stage="merging")
    command = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-i",
        str(input_path),
        "-c",
        "copy",
        str(output_path),
    ]
    process = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    if process.returncode != 0:
        raise RuntimeError(classify_failure(process.stdout, fallback="ffmpeg remux failed."))

    try:
        input_path.unlink()
    except OSError:
        pass
    return output_path


def requires_audio(message):
    return bool(message.get("renditionAudioUrl") or message.get("kind") == "bilibili_dash")


def verify_video_decode(job_id, path, duration):
    ffmpeg = tool_path("ffmpeg")
    positions = (0, max(0, duration - min(3, duration * 0.2))) if duration >= 10 else (0,)
    with job_log(job_id) as record:
        for position in positions:
            command = [ffmpeg, "-v", "error", "-xerror", "-nostdin", "-threads", "2",
                       "-an", "-sn", "-dn", "-ss", str(position), "-i", str(path),
                       "-map", "0:V:0", "-frames:v", "1", "-progress", "pipe:1", "-f", "null", "-"]
            for timeout in (15, 45):
                try:
                    checked = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                             text=True, errors="replace", timeout=timeout)
                except subprocess.TimeoutExpired:
                    record("decode_timeout", position=position, seconds=timeout)
                    if timeout == 45:
                        raise OutputValidationTimeout(f"成品已保存，FFmpeg 在 {position:.1f}s 取样两次超时。可重新校验。")
                    continue
                record("decode_sample", position=position, exitCode=checked.returncode,
                       stderr=redacted_output(checked.stderr))
                if checked.returncode or not re.search(r"^frame=\s*1\s*$", checked.stdout, re.M):
                    raise RuntimeError(checked.stderr.strip() or f"无法解码 {position:.1f}s 的视频帧。")
                break


def legacy_decode_timeout(error):
    return "成品视频解码失败" in error and "timed out after 45 seconds" in error


def verify_saved_output(job_id, saved, notify=True):
    legacy_timeout = saved.get("verifyDecode") and legacy_decode_timeout(saved.get("error") or "")
    if not saved.get("outputPath") or not (saved.get("validationPending") or legacy_timeout):
        return False
    target = Path(saved["outputPath"])
    if target.suffix.lower() != ".mp4" or not target.parent.is_dir():
        return False
    existing = exact_mp4_file(target.parent, target.stem, 0)
    exit_code = saved.get("exitCode")
    if not existing and legacy_timeout and job_log_path(job_id).is_file():
        # Older retries renamed the verifiable MP4 before starting another download.
        prefix = target.stem + ".unverified-"
        archives = [path for path in target.parent.iterdir()
                    if path.name.startswith(prefix) and re.fullmatch(r"\d+\.mp4", path.name[len(prefix):])
                    and path.is_file() and not path.is_symlink()]
        # Multiple retained outputs are ambiguous. Leave them all available to the user.
        if len(archives) == 1:
            existing = archives[0]
            with job_log_path(job_id).open(encoding="utf-8") as log:
                successful = set()
                for line in log:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    attempt = entry.get("attemptId")
                    if entry.get("event") == "process_exit" and entry.get("exitCode") == 0:
                        successful.add(attempt)
                    if attempt in successful and entry.get("event") == "incomplete" and legacy_decode_timeout(entry.get("error") or ""):
                        exit_code = 0
                        break

    if not existing or (saved.get("verifyDecode") and exit_code != 0):
        return False

    if notify:
        emit_event({"type": "finalizing", "jobId": job_id, "message": "正在重新校验已下载的 MP4…", "outputPath": str(target)})
    _, probe = validate_final_output(job_id, existing, saved.get("expectedDuration"), saved.get("requireAudio"),
                                     saved.get("enforceDuration", False), saved.get("expectedHeight", 0),
                                     saved.get("verifyDecode", False))
    if existing != target:
        os.link(existing, target)
        existing.unlink()
    cleanup_sidecars(target.parent, [target.stem], 0, keep_path=target)
    write_state(job_id, {"exitCode": exit_code})
    complete(job_id, target, probe, notify=notify)
    return True


def recover_legacy_outputs():
    recovered = 0
    for ledger in STATE_DIR.glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{64}\.json", ledger.name) or ledger.is_symlink():
            continue
        try:
            saved = json.loads(ledger.read_text())
            if not isinstance(saved, dict):
                continue
            job_id = saved.get("jobId")
            if not job_id or state_path(job_id) != ledger or not legacy_decode_timeout(saved.get("error") or ""):
                continue
            with job_lock(job_id):
                saved = read_state(job_id)
                if saved.get("status") == "incomplete" and verify_saved_output(job_id, saved, notify=False):
                    print(f"Recovered verified MP4: {saved['outputPath']}")
                    recovered += 1
        except (OSError, ValueError, JobBusy, OutputValidationError) as error:
            LOGGER.warning("Skipped legacy recovery ledger=%s: %s", ledger.name, error)
    if recovered:
        print(f"Recovered {recovered} download(s) from earlier validation timeouts.")


def validate_final_output(job_id, output_path, expected_duration=0, require_audio=False, enforce_duration=False, expected_height=0, verify_decode=False):
    with job_log(job_id) as record:
        try:
            progress(job_id, "正在完整验证已保存的 MP4…", stage="validating")
            probe = local_processor(job_id, record).validate(job_id, output_path, expected_duration,
                           require_audio, expected_height, bool(enforce_duration))
            write_state(job_id, {"validationPending": False, "unverifiedOutput": False})
            return output_path, probe
        except Exception as error:
            record("validation_exception", error=str(error), stack=traceback.format_exc())
            write_state(job_id, {"validationPending": True})
            raise OutputValidationError(f"成品验证未通过，文件已保留：{error}") from error


def cookie_store_failed(output):
    return bool(re.search(
        r"(?im)^ERROR:.*(?:cookies? database|could not copy chrome cookie|failed to decrypt|CookieLoadError)",
        output or "",
    ))


def http_failure_status(output):
    failures = re.findall(r"(?:HTTP(?: Error)?[ :]+|server returned[ :]+)([45]\d\d)\b", output or "", re.I)
    return int(failures[-1]) if failures else None


def classify_failure(output, fallback="下载失败。"):
    output = output or ""
    errors = [line.strip() for line in output.splitlines() if line.lstrip().startswith("ERROR:")]
    text = "\n".join(errors).lower() if errors else output.lower()
    if cookie_store_failed(output):
        return "本地助手无法读取 Chrome Cookie 数据库。请在原页面重新播放后重试。"
    if re.search(r"\bdrm(?:[- ]protected)?\b|widevine|fairplay|playready|unsupported encryption", text):
        return "此媒体使用 DRM 或不受支持的加密，无法下载。"
    status = http_failure_status(text)
    http_messages = {
        401: "服务器要求授权（HTTP 401）。请确认你能在原页面播放该视频。",
        403: "服务器拒绝媒体请求（HTTP 403）。请确认播放权限及当前链接是否仍有效。",
        404: "服务器找不到媒体资源（HTTP 404）。请重新播放并检测。",
        410: "媒体链接已过期（HTTP 410）。请重新播放并检测。",
        429: "服务器限制请求频率（HTTP 429）。请稍后重试。",
    }
    if status:
        return http_messages.get(status, f"媒体服务器请求失败（HTTP {status}）。")
    if re.search(r"timed out|timeout|connection reset|remote end closed|connection refused|"
                 r"temporary failure|name resolution|nodename nor servname|network is unreachable", text):
        return "网络连接失败或超时，请稍后重试。"
    if any(marker in text for marker in ("ffmpeg: command not found", "unable to execute ffmpeg", "no such file or directory: 'ffmpeg")):
        return "ffmpeg 无法运行，请检查本地安装。"
    if any(marker in text for marker in ("requested format is not available", "unsupported url", "no video formats", "unable to extract")):
        return "yt-dlp 无法解析当前视频流或所选格式。"
    if errors:
        return errors[-1][:360]
    exit_code = re.search(r"yt-dlp exited with code (-?\d+)", output)
    if exit_code:
        return f"yt-dlp 退出（退出码 {exit_code.group(1)}），未生成有效的 MP4。"
    return fallback


def parse_progress_line(line):
    percent = speed = eta = ""
    percent_match = re.search(r"(\d{1,3}(?:\.\d+)?)%", line)
    if percent_match:
        percent = percent_match.group(1)

    speed_match = re.search(r"\bat\s+([^\s]+/s)", line)
    if speed_match:
        speed = speed_match.group(1)

    eta_match = re.search(r"\bETA\s+([0-9:]+)", line)
    if eta_match:
        eta = eta_match.group(1)

    return percent, speed, eta


def worker_python():
    bundled = app_dir() / "runtime/bin/python3"
    if bundled.is_file():
        return str(bundled)
    # Development only: use the Python environment owning the verified yt-dlp.
    executable = Path(tool_path("yt-dlp"))
    try:
        first = executable.read_text().splitlines()[0]
        interpreter = Path(first[2:].strip())
        if first.startswith("#!/") and interpreter.is_file():
            return str(interpreter)
    except (OSError, UnicodeError):
        pass
    return sys.executable


def local_processor(job_id, record):
    from reliability import PostProcessor
    return PostProcessor(tool_path("ffmpeg"), tool_path("ffprobe"), BUILD_ID,
                         read_state, write_state, record,
                         lambda stage, message: progress(job_id, message, stage=stage),
                         lock_dir=STATE_DIR / "merge-locks")


def load_receipt(path, root):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024 * 1024:
        return None
    receipt = json.loads(path.read_text())
    if not receipt.get("downloadComplete") or not receipt.get("inputs"):
        return None
    for item in receipt["inputs"]:
        source = Path(item["path"])
        if source.is_symlink() or not source.is_file() or source.resolve().parent != root.resolve():
            raise OutputValidationError("下载回执输入不存在或路径不安全；缓存保留。")
    return receipt


def postprocess_receipt(job_id, message, receipt, output_path):
    # A successful receipt exists only after every selected track finished.
    write_state(job_id, {"downloadComplete": True, "downloadInputs": receipt["inputs"],
                         "downloadMode": receipt.get("mode", "single"),
                         "mediaDuration": receipt.get("duration", 0), "downloadExitCode": 0})
    with job_log(job_id) as record:
        try:
            return local_processor(job_id, record).process(
                job_id, receipt["inputs"], output_path,
                expected_duration=receipt.get("duration") or message.get("expectedDuration") or 0,
                require_audio=requires_audio(message), expected_height=message.get("expectedHeight", 0),
                mode=receipt.get("mode", "single"), enforce_duration=True)
        except Exception as error:
            record("postprocess_exception", error=str(error), stack=traceback.format_exc())
            raise OutputValidationError(str(error)) from error


def run_ytdlp_attempt(job_id, message, target_url, output_dir, stem, label):
    expected_output_path = output_dir / f"{stem}.mp4"
    temp = job_temp_dir(output_dir, stem)
    # Metadata/source media stay private in a job-owned directory. No MP4 is
    # exposed at the final path until local verification and atomic publication.
    output_name = stem.replace("%", "%%") + ".%(ext)s"
    command = build_ytdlp_command(message, target_url, temp, output_name)
    if temp.is_symlink() or temp.parent.is_symlink():
        raise OSError("下载临时目录是符号链接。")
    temp.mkdir(parents=True, exist_ok=True, mode=0o700)
    for path in matching_files(output_dir, [stem], 0):
        destination = temp / path.name
        if resume_sidecar(path.name[len(stem):]) and not (destination.exists() or destination.is_symlink()):
            path.rename(destination)
    receipt_path = temp / "download-complete.json"
    receipt = load_receipt(receipt_path, temp)
    if receipt and message.get("_deferPostprocess"):
        return Path(receipt["inputs"][0]["path"]), "Resumed complete local track", time.time()
    if receipt:
        final, _ = postprocess_receipt(job_id, message, receipt, expected_output_path)
        return final, "Resumed local postprocessing without network", time.time()
    command = [worker_python(), str(app_dir() / "download_worker.py"), str(receipt_path), *command[1:]]
    started_at = time.time()
    free = shutil.disk_usage(temp).free
    required = max(64 * 1024 * 1024, int(message.get("expectedFileSize") or 0))
    with job_log(job_id) as record:
        record("download_disk_preflight", freeBytes=free, requiredBytes=required)
    if free < required:
        raise OutputValidationError("磁盘空间不足，未开始下载，已有缓存保留。")
    progress(job_id, f"{label}：正在下载所选媒体，合并将在下载完成后独立执行…")
    output_lines = []
    last_progress_sent = 0.0
    process = None

    return_code = None
    pending = queue.Queue()
    readers = []
    with job_log(job_id) as record:
        record("process_start", command=redacted_command(command), toolVersions=TOOL_VERSIONS)
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                start_new_session=(os.name != "nt"),
            )
            LOGGER.info("job=%s yt-dlp started pid=%s", job_id, process.pid)

            def drain(source, pipe):
                try:
                    for line in pipe:
                        pending.put((source, line))
                finally:
                    if hasattr(pipe, "close"):
                        pipe.close()
                    pending.put((source, None))

            pipes = {"stdout": process.stdout, "stderr": getattr(process, "stderr", None)}
            active = {source for source, pipe in pipes.items() if pipe is not None}
            readers = [threading.Thread(target=drain, args=(source, pipes[source]), daemon=True) for source in active]
            for reader in readers:
                reader.start()

            last_output = time.monotonic()
            while active:
                if os.name != "nt" and NATIVE_INPUT is not None and select.select([NATIVE_INPUT], [], [], 0)[0]:
                    # A download owns its port. Chrome closes stdin on cancellation.
                    if not NATIVE_INPUT.peek(1):
                        raise NativePipeClosed("Chrome disconnected during download.")
                try:
                    source, line = pending.get(timeout=0.25)
                except queue.Empty:
                    if time.monotonic() - last_output >= DOWNLOAD_IDLE_TIMEOUT:
                        raise DownloadTimedOut(f"yt-dlp produced no output for {DOWNLOAD_IDLE_TIMEOUT}s (timeout).")
                    continue
                if line is None:
                    active.remove(source)
                    continue
                last_output = time.monotonic()
                line = redacted_output(line)
                record(source, line=line)
                # Progress stays out of the failure tail while remaining available in the full log.
                if not line.lstrip().startswith("[download]") or re.search(r"error|fail|timed out", line, re.I):
                    output_lines.append(line)
                    if len(output_lines) > 300:
                        del output_lines[0]
                percent, speed, eta = parse_progress_line(line)
                stage = "merging" if re.search(
                    r"\[(?:Merger|FixupM3u8|VideoRemuxer)\]|merging formats|remuxing video", line, re.I
                ) else "downloading"
                now = time.monotonic()
                if source == "stdout" and percent and now - last_progress_sent >= 0.5:
                    last_progress_sent = now
                    progress(job_id, f"下载中... {percent}%", percent=percent,
                             speed=speed, eta=eta, line=line, stage=stage)
                elif source == "stdout" and not line.lstrip().startswith("WARNING:") and now - last_progress_sent >= 1.8:
                    last_progress_sent = now
                    progress(job_id, line.strip()[:240] or "yt-dlp 正在处理...", line=line, stage=stage)

            return_code = process.wait(timeout=5) if hasattr(process, "poll") else process.wait()
        except (DownloadTimedOut, subprocess.TimeoutExpired, OSError) as error:
            stop_process(process)
            return_code = process.returncode if process else None
            error_line = redacted_output(f"ERROR: {error}\n")
            record("process_error", line=error_line)
            output_lines.append(error_line)
        except BaseException as error:
            stop_process(process)
            return_code = process.returncode if process else None
            record("process_interrupted", reason=str(error))
            cleanup_sidecars(output_dir, [stem], started_at)
            if isinstance(error, NativePipeClosed):
                write_state(job_id, {"status": "incomplete", "message": "下载中断；有效缓存已保留，可续传。"})
            raise
        finally:
            # The child has exited. Preserve any last lines buffered during cancellation.
            for reader in readers:
                reader.join(timeout=0.25)
            while not pending.empty():
                source, line = pending.get_nowait()
                if line is not None:
                    record(source, line=redacted_output(line))
            record("process_exit", exitCode=return_code, stage="downloading")
            codes = read_state(job_id).get("stageExitCodes", {})
            codes["downloading"] = return_code
            write_state(job_id, {"exitCode": return_code, "downloadExitCode": return_code, "stageExitCodes": codes})
            LOGGER.info("job=%s yt-dlp exited code=%s", job_id, return_code)

    combined_output = "".join(output_lines)
    receipt = load_receipt(receipt_path, temp)
    if return_code == 0 and receipt:
        if message.get("_deferPostprocess"):
            return Path(receipt["inputs"][0]["path"]), combined_output, started_at
        output_path, _ = postprocess_receipt(job_id, message, receipt, expected_output_path)
        return output_path, combined_output, started_at
    # No guessing from an old filename or a partial MP4 when the downloader failed.
    combined_output += f"\nDownloader exit={return_code}; no complete selected-input receipt. Cache retained."
    return None, combined_output, started_at


def expired_media_status(output):
    status = http_failure_status(output)
    return status if status in (403, 410) else None


def media_url_diagnostics(url):
    parsed = urlsplit(url)
    expiry = {key: value if value.isdigit() else "present" for key, value in parse_qsl(parsed.query)
              if key.lower() in ("e", "exp", "expire", "expires", "expiry")}
    return {"host": parsed.hostname, "expiry": expiry,
            "urlHash": hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]}


def is_retryable_failure(output):
    text = (output or "").lower()
    return any(marker in text for marker in (
        "timed out",
        "timeout",
        "connection reset",
        "remote end closed",
        "temporary failure",
        "http error 429",
        "http error 500",
        "http error 502",
        "http error 503",
        "http error 504",
        "unable to download video data",
        "fragment",
    ))


def run_ytdlp_with_retries(job_id, message, target_url, output_dir, stem, label, attempts=2):
    combined = []
    earliest_started_at = time.time()
    allow_cookie_fallback = (message.get("settings") or {}).get("autoCookies", True) and message.get("kind") not in ("hls_master", "hls_media", "mp4", "webm")
    for attempt in range(1, max(1, attempts) + 1):
        attempt_label = label if attempts == 1 else f"{label}（尝试 {attempt}/{attempts}）"
        output_path, output, started_at = run_ytdlp_attempt(
            job_id,
            message,
            target_url,
            output_dir,
            stem,
            attempt_label,
        )
        earliest_started_at = min(earliest_started_at, started_at)
        combined.append(output)
        if output_path:
            return output_path, "\n".join(combined), earliest_started_at
        if allow_cookie_fallback and cookie_store_failed(output):
            allow_cookie_fallback = False
            progress(job_id, "无法读取 Chrome Cookie，正在尝试使用页面已捕获的请求上下文…")
            message = {**message, "settings": {**(message.get("settings") or {}), "autoCookies": False}}
            output_path, output, _ = run_ytdlp_attempt(job_id, message, target_url, output_dir, stem, "页面请求上下文")
            combined.append(output)
            if output_path:
                return output_path, "\n".join(combined), earliest_started_at
            # Keep all attempts on disk and classify the actual request failure after fallback.
            combined = [output]
        if http_failure_status(output) in (401, 403, 404, 410) or attempt >= attempts or not is_retryable_failure(output):
            break
        progress(job_id, f"网络或 HLS 分片暂时失败，准备重试 {attempt + 1}/{attempts}...")
        time.sleep(min(2, attempt))
    return None, "\n".join(combined), earliest_started_at


def clean_header_value(value):
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


def ffmpeg_http_headers(message):
    headers = message.get("headers") or {}
    page_url = message.get("pageUrl") or ""
    values = {
        "Referer": headers.get("referer") or message.get("referer") or page_url,
        "User-Agent": headers.get("user-agent") or "Mozilla/5.0 DarrenVideoHelper/1.2.0",
        "Cookie": headers.get("cookie") or "",
        "Origin": headers.get("origin") or "",
        "Accept-Language": headers.get("accept-language") or "",
    }
    return "".join(
        f"{name}: {clean_header_value(value)}\r\n"
        for name, value in values.items()
        if clean_header_value(value)
    )


def build_ffmpeg_dash_command(message, video_url, audio_url, output_path):
    ffmpeg = tool_path("ffmpeg")
    video_url = validate_url(video_url)
    audio_url = validate_url(audio_url)
    header_block = ffmpeg_http_headers(message)
    command = [ffmpeg, "-hide_banner", "-y", "-loglevel", "info"]
    if header_block:
        command.extend(["-headers", header_block])
    command.extend(["-i", video_url])
    if header_block:
        command.extend(["-headers", header_block])
    command.extend([
        "-i", audio_url,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c", "copy",
        "-movflags", "+faststart",
        str(output_path),
    ])
    return command


def run_bilibili_dash_attempt(job_id, message, output_dir, stem):
    direct = message.get("directMedia") or {}
    tracks = []
    logs = []
    started = time.time()
    for role in ("video", "audio"):
        urls = list(dict.fromkeys(u for u in [direct.get(role + "Url"), *(direct.get(role + "BackupUrls") or [])] if u))[:3]
        if not urls:
            return None, f"Missing {role} URL", started
        path = None
        for url in urls:
            payload = {**message, "kind": "mp4", "renditionUrl": None, "_deferPostprocess": True,
                       "settings": {**(message.get("settings") or {}), "autoCookies": False}}
            path, output, _ = run_ytdlp_attempt(job_id, payload, url, output_dir, stem + "." + role, role)
            logs.append(output)
            if path:
                break
        if not path:
            return None, "\n".join(logs), started
        tracks.append({"path": str(path), "role": role})
    receipt = {"inputs": tracks, "mode": "av", "duration": message.get("expectedDuration") or 0}
    path, _ = postprocess_receipt(job_id, message, receipt, output_dir / (stem + ".mp4"))
    return path, "\n".join(logs), started


def run_download(message):
    job_id = message.get("jobId") or "job"
    settings = message.get("settings") or {}
    saved = read_state(job_id)
    output_dir = Path(os.path.expanduser(settings.get("outputDir") or message.get("outputDir") or DEFAULT_OUTPUT_DIR))
    title = message.get("sourceTitle") or message.get("pageTitle") or "video"
    stem = sanitize_filename(title).encode("utf-8")[:160].decode("utf-8", errors="ignore")
    stem += " " + hashlib.sha256(job_id.encode()).hexdigest()[:24]
    if saved.get("outputPath"):
        target = Path(saved["outputPath"])
        output_dir, stem = target.parent, target.stem
    output_dir.mkdir(parents=True, exist_ok=True)
    if output_dir.is_symlink():
        raise OutputValidationError("输出目录为符号链接，缓存保留。")
    if not saved.get("outputPath"):
        output_dir = output_dir.resolve()
        import cache_policy as policy
        if shutil.disk_usage(output_dir).free < policy.RESERVE or policy.usage(sys.modules[__name__], output_dir) >= policy.LIMIT:
            raise OutputValidationError("可用空间低于 5 GiB 或缓存已达 20 GiB。请先回收缓存再开始新任务。")
        write_state(job_id, {"expireCache": True})
    if saved.get("cacheCleanedAt") and saved.get("cacheExpired"):
        write_state(job_id, {"cacheCleanedAt": None, "cacheExpired": False, "postprocess": {}})
    target = output_dir / (stem + ".mp4")
    expected = message.get("expectedDuration") or saved.get("expectedDuration") or 0
    require_audio = requires_audio(message) or saved.get("requireAudio", False)
    expected_height = message.get("expectedHeight") or saved.get("expectedHeight") or 0
    message = {**message, "expectedDuration": expected, "expectedHeight": expected_height}
    write_state(job_id, {"outputPath": str(target), "expectedDuration": expected,
                         "requireAudio": require_audio, "expectedHeight": expected_height,
                         "buildId": BUILD_ID, "sourceHash": SOURCE_HASH})
    # Recover the latest durable local stage before parsing any expired URL.
    if saved.get("engine") == "checkpoint-hls" and saved.get("workDir") and not saved.get("downloadComplete"):
        from legacy_cache import import_checkpoint
        progress(job_id, "校验旧检查点与每个本地分片…", stage="preflight")
        receipt = import_checkpoint(job_id, saved["workDir"], job_temp_dir(output_dir, stem) / "legacy-import")
        output_path, probe = postprocess_receipt(job_id, message, receipt, target)
        complete(job_id, output_path, probe)
        return
    if saved.get("downloadComplete") and saved.get("downloadInputs"):
        receipt = {"inputs": saved["downloadInputs"], "mode": saved.get("downloadMode", "single"),
                   "duration": saved.get("mediaDuration") or expected}
        output_path, probe = postprocess_receipt(job_id, message, receipt, target)
        complete(job_id, output_path, probe)
        return
    if target.is_file() and not target.is_symlink():
        if saved.get("downloadExitCode", saved.get("exitCode")) != 0 and not (saved.get("postprocess") or {}).get("published"):
            raise OutputValidationError("已有 MP4 缺少完整下载成功证据，不能仅凭可解码判定完整；文件保留，请导出诊断。")
        _, probe = validate_final_output(job_id, target, expected, require_audio,
                       saved.get("enforceDuration", False) or message.get("enforceDuration", False), expected_height, True)
        complete(job_id, target, probe)
        return
    if message.get("_localOnly"):
        raise OutputValidationError("没有足够的完整本地输入；保留旧缓存，未发起网络下载。")
    emit_event({"type": "download_started", "event": "download_started", "jobId": job_id,
                "outputPath": str(target), "message": "开始下载或续传…"})
    for name in ("yt-dlp", "ffmpeg", "ffprobe"):
        tool_path(name)
    stream_url = validate_url(message.get("url"))
    if message.get("renditionMasterUrl"):
        stream_url = validate_url(message["renditionMasterUrl"])
        message = {**message, "headers": message.get("renditionMasterHeaders") or {}}
    page_url, kind = message.get("pageUrl") or "", message.get("kind") or ""
    first_target = page_url if (message.get("preferPageUrl") or kind == "segment") and page_url else stream_url
    if kind == "bilibili_dash" and message.get("directMedia"):
        output_path, output, started = run_bilibili_dash_attempt(job_id, message, output_dir, stem)
    else:
        output_path, output, started = run_ytdlp_with_retries(job_id, message, first_target,
                         output_dir, stem, "下载", attempts=1 if message.get("refreshAttempt") else 2)
    if not output_path and expired_media_status(output) and kind in ("hls_master", "hls_media"):
        # Expired transport credentials do not invalidate already saved bytes.
        if message.get("refreshAttempt", 0) < 1 and not message.get("exactSelection"):
            write_state(job_id, {"status": "incomplete", "message": "有效缓存保留，等待更新媒体链接。"})
            send_message({"type": "refresh_required", "jobId": job_id, "status": expired_media_status(output),
                          "exitCode": read_state(job_id).get("exitCode"), "buildId": BUILD_ID,
                          "details": classify_failure(output), "message": "正在更新媒体链接以续传…"})
            return
    if not output_path and message.get("allowPageFallback") is True and page_url and page_url != first_target:
        output_path, second, _ = run_ytdlp_with_retries(job_id, message, page_url, output_dir, stem, "页面资源")
        output += "\n" + second
    if not output_path:
        incomplete(job_id, "下载未完成，已保留缓存。" + classify_failure(output), output[-8000:])
        return
    post = read_state(job_id).get("postprocess") or {}
    if not post.get("published") or not post.get("probe"):
        raise OutputValidationError("本地发布状态未确认；缓存保留。")
    complete(job_id, output_path, post["probe"])


def cleanup_completed_job(job_id):
    from reliability import fingerprint
    saved = read_state(job_id)
    post = saved.get("postprocess") or {}
    final = Path(saved.get("outputPath") or "")
    if saved.get("status") != "completed" or not post.get("published") or not final.is_file() or final.is_symlink():
        raise RuntimeError("仅允许清理已完成并验证发布的任务缓存。")
    if fingerprint(final)["sha256"] != post.get("publishedSha256"):
        raise RuntimeError("成品已变化或损坏，缓存保留。")
    owned = job_temp_dir(final.parent, final.stem)
    owned_roots = [owned, job_temp_dir(final.parent, final.stem + ".video"), job_temp_dir(final.parent, final.stem + ".audio")]
    if any(folder.is_symlink() or folder.parent.is_symlink() for folder in owned_roots):
        raise RuntimeError("缓存目录不安全，未清理。")
    removed = []
    for entry in saved.get("downloadInputs") or []:
        path = Path(entry["path"])
        if path.is_symlink() or not path.is_file() or not any(path.resolve().is_relative_to(folder.resolve()) for folder in owned_roots):
            continue
        if path.suffix.lower() in (".m3u8", ".m3u"):
            # Imported HLS aliases are in our dedicated directory; the original
            # beta checkpoint and .bin media are never included in this list.
            from reliability import PostProcessor
            manifest = local_processor(job_id, lambda *a, **k: None)._playlist(path)
            for fragment in manifest["references"]:
                fragment.unlink(); removed.append(str(fragment))
        path.unlink(); removed.append(str(path))
    receipt = owned / "download-complete.json"
    if receipt.is_file() and not receipt.is_symlink():
        receipt.unlink(); removed.append(str(receipt))
    write_state(job_id, {"downloadComplete": False, "downloadInputs": [], "cacheCleanedAt": time.time()})
    return {"jobId": job_id, "removed": removed, "finalPreserved": str(final), "legacySourcePreserved": True}


def guarded_download(message):
    job_id = message.get("jobId") or "job"
    try:
        run_download(message)
        return True
    except NativePipeClosed:
        LOGGER.warning("job=%s response pipe closed", job_id)
        return False
    except OutputValidationError as error:
        with job_log(job_id) as record:
            record("job_exception", error=str(error), stack=traceback.format_exc())
        saved = read_state(job_id)
        path = Path(saved.get("outputPath") or "")
        if path.parent.is_dir() and saved.get("outputPath"):
            cleanup_sidecars(path.parent, [path.stem], 0)
        write_state(job_id, {"status": "incomplete", "verificationFailure": True, "error": redacted_output(error)})
        incomplete(job_id, str(error))
        return True
    except FileNotFoundError as error:
        missing = str(error)
        LOGGER.exception("job=%s required tool missing: %s", job_id, missing)
        if missing in ("yt-dlp", "ffmpeg", "ffprobe"):
            fail(job_id, "yt-dlp、ffmpeg 或 ffprobe 缺失。请重新安装 Darren Video Helper。", details=missing)
        else:
            fail(job_id, f"内置下载工具缺失：{missing}", details=missing)
        return True
    except Exception as error:
        message_text = redacted_output(str(error))
        with job_log(job_id) as record:
            record("job_exception", error=message_text, stack=traceback.format_exc())
        LOGGER.exception("job=%s failed: %s", job_id, message_text.split("\n", 1)[0])
        fail(
            job_id,
            classify_failure(message_text, fallback=message_text.split("\n", 1)[0]),
            details=message_text,
        )
        return True


def handle_message(message):
    job_id = message.get("jobId") or "job"
    action = message.get("action")
    LOGGER.info("received action=%s job=%s", action or "", job_id)
    try:
        if action == "cacheSweep":
            import cache_policy
            send_message({"type": "cacheSummary", **cache_policy.sweep(sys.modules[__name__], True, managed_only=True)})
            return True
        if action == "ping":
            for name in ("ffmpeg", "ffprobe", "yt-dlp"):
                tool_path(name)
            send_message({
                "type": "pong",
                "jobId": job_id,
                "ok": True,
                "version": HOST_VERSION,
                "buildId": BUILD_ID, "sourceHash": SOURCE_HASH, "toolVersions": TOOL_VERSIONS,
                "logPath": str(LOG_PATH),
            })
            return True
        if action == "diagnostics":
            page = diagnostic_page(job_id, max(0, int(message.get("offset") or 0)))
            send_message({"type": "job_diagnostics", "jobId": job_id, **page})
            return True
        if action == "status":
            saved = read_state(job_id)
            active = False
            try:
                with job_lock(job_id):
                    pass
            except JobBusy:
                active = True
            summary = dict(saved)
            summary.pop("downloadInputs", None)
            if summary.get("postprocess"):
                summary["postprocess"] = {k: v for k, v in summary["postprocess"].items()
                                          if k not in ("inputs", "inputProbe", "inputTimelines")}
            send_message({"type": "job_status", "jobId": job_id, "state": scrub_diagnostic(summary),
                          "active": active, "buildId": BUILD_ID, "sourceHash": SOURCE_HASH})
            return True
        if action != "download":
            raise RuntimeError("Unknown native host action.")
        if message.get("extensionBuildId") != BUILD_ID:
            send_message({"type": "error", "event": "failed", "jobId": job_id, "errorCode": "BUILD_MISMATCH",
                          "message": "插件与本地助手构建不一致，请完整升级并重启浏览器。",
                          "error": "BUILD_MISMATCH", "buildId": BUILD_ID, "stage": "preflight"})
            return True
        with job_lock(job_id):
            JOB_CONTEXT[job_id] = {"attemptId": message.get("attemptId") or str(time.time_ns())}
            write_state(job_id, {"currentAttemptId": JOB_CONTEXT[job_id]["attemptId"]})
            TERMINAL_JOB_TYPES.pop(job_id, None)
            return guarded_download(message)
    except JobBusy as error:
        send_message({"type": "incomplete", "jobId": job_id, "message": str(error), "active": True})
        return True
    except NativePipeClosed:
        return False
    except Exception as error:
        fail(job_id, str(error))
        return True


def main():
    global NATIVE_INPUT
    setup_logging()
    def interrupted(_signum, _frame):
        raise NativePipeClosed("Native host stopped")
    signal.signal(signal.SIGTERM, interrupted)
    LOGGER.info(
        "host start version=%s pid=%s ppid=%s executable=%s frozen=%s cwd=%s",
        HOST_VERSION,
        os.getpid(),
        os.getppid(),
        sys.executable,
        bool(getattr(sys, "frozen", False)),
        os.getcwd(),
    )
    if len(sys.argv) > 1 and sys.argv[1] in ("--cache-audit", "--cache-sweep"):
        import cache_policy
        print(json.dumps(cache_policy.sweep(sys.modules[__name__], sys.argv[1] == "--cache-sweep")))
        return
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        print(json.dumps({
            "ok": True,
            "version": HOST_VERSION,
            "buildId": BUILD_ID, "sourceHash": SOURCE_HASH,
            "yt-dlp": tool_path("yt-dlp"),
            "ffmpeg": tool_path("ffmpeg"),
            "ffprobe": tool_path("ffprobe"),
            "toolVersions": TOOL_VERSIONS,
            "outputDir": str(DEFAULT_OUTPUT_DIR),
            "logPath": str(LOG_PATH),
        }))
        LOGGER.info("host exit reason=self-test")
        return
    if len(sys.argv) > 2 and sys.argv[1] == "--cleanup-job":
        with job_lock(sys.argv[2]):
            print(json.dumps(cleanup_completed_job(sys.argv[2]), ensure_ascii=False))
        return
    if len(sys.argv) > 2 and sys.argv[1] == "--recover-job":
        job_id = sys.argv[2]
        # Explicit local-only CLI recovery never opens expired remote resources.
        with job_lock(job_id):
            JOB_CONTEXT[job_id] = {"attemptId": str(time.time_ns())}
            write_state(job_id, {"currentAttemptId": JOB_CONTEXT[job_id]["attemptId"]})
            TERMINAL_JOB_TYPES.pop(job_id, None)
            run_download({"jobId": job_id, "_localOnly": True})
        return
    if len(sys.argv) > 1 and sys.argv[1] == "--recover-legacy-outputs":
        recover_legacy_outputs()
        return

    NATIVE_INPUT = sys.stdin.buffer
    try:
        while True:
            message = read_message()
            if not message:
                LOGGER.info("host exit reason=stdin-eof")
                return
            if not handle_message(message):
                LOGGER.info("host exit reason=response-pipe-closed")
                return
    except Exception as error:
        LOGGER.exception("host fatal framing error: %s", error)
        LOGGER.info("host exit reason=fatal-framing-error")
    finally:
        NATIVE_INPUT = None


if __name__ == "__main__":
    main()
