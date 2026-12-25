"""Read-only import of complete beta.18 plain MPEG-TS checkpoints.

Never infer ordering from glob/lexical filenames. Never modify the old checkpoint.
Encrypted or initialization-map caches require the original downloader and are
explicitly left untouched. This adapter performs no network operations.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil


def sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def import_checkpoint(job_id, source_root, destination):
    source_root, destination = Path(source_root), Path(destination)
    checkpoint = source_root / "checkpoint.json"
    if source_root.is_symlink() or checkpoint.is_symlink() or not checkpoint.is_file():
        raise RuntimeError("旧缓存目录或检查点不安全；未修改缓存。")
    if checkpoint.stat().st_size > 32 * 1024 * 1024:
        raise RuntimeError("旧检查点过大；未修改缓存。")
    data = json.loads(checkpoint.read_text())
    if data.get("schema") != 1 or data.get("jobId") != job_id:
        raise RuntimeError("旧缓存格式或任务身份不匹配；未修改缓存。")
    if data.get("resumeBlocked"):
        raise RuntimeError("旧缓存已标记不可恢复；不会绕过此保护。")
    tracks = data.get("tracks") or []
    if not 1 <= len(tracks) <= 2 or not data.get("muxReady"):
        raise RuntimeError("旧任务尚未完整下载，需原版本继续下载缺失分片；有效缓存保留。")
    records = dict(data.get("completed") or {})
    receipts = source_root / "receipts.jsonl"
    if receipts.is_file() and not receipts.is_symlink():
        with receipts.open() as stream:
            for line in stream:
                item = json.loads(line)
                records[item["key"]] = item["record"]
    checked = []
    for ti, track in enumerate(tracks):
        segments = track.get("segments") or []
        if not segments:
            raise RuntimeError("旧缓存媒体轨为空。")
        for index, segment in enumerate(segments):
            if segment.get("key") or segment.get("map") or segment.get("range"):
                raise RuntimeError("此旧缓存含密钥、初始化片段或字节范围；此版本不自动迁移，原始数据保留。")
            if index and segment.get("sequence") != segments[index-1].get("sequence", -2) + 1:
                raise RuntimeError("旧缓存分片顺序不连续。")
            duration = float(segment.get("duration") or 0)
            if not math.isfinite(duration) or duration <= 0:
                raise RuntimeError("旧缓存分片时长无效。")
            key = f"{ti}:{index}"
            record = records.get(key) or {}
            path = source_root / f"segment-{ti}-{index}.bin"
            if path.is_symlink() or not path.is_file() or path.stat().st_size != record.get("bytes"):
                raise RuntimeError(f"旧缓存分片 {key} 缺失或大小不匹配；有效缓存保留。")
            if not re.fullmatch(r"[0-9a-f]{64}", str(record.get("sha256", ""))) or sha_file(path) != record["sha256"]:
                raise RuntimeError(f"旧缓存分片 {key} 哈希校验失败；未发布任何成品。")
            checked.append((ti, index, path))
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    if destination.is_symlink():
        raise RuntimeError("迁移目录不安全。")
    for ti, index, source in checked:
        target = destination / f"media-{ti}-{index}.ts"
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_file() or sha_file(target) != records[f"{ti}:{index}"]["sha256"]:
                raise RuntimeError("迁移目标与原始缓存冲突。")
            continue
        try:
            os.link(source, target)
        except OSError:
            if shutil.disk_usage(destination).free < source.stat().st_size + 64 * 1024 * 1024:
                raise RuntimeError("迁移磁盘空间不足，原始缓存保留。")
            with source.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    inputs = []
    for ti, track in enumerate(tracks):
        segments = track["segments"]
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:" + str(math.ceil(max(float(x["duration"]) for x in segments))),
                 "#EXT-X-MEDIA-SEQUENCE:" + str(segments[0]["sequence"])]
        prior = segments[0].get("discontinuity")
        for index, segment in enumerate(segments):
            if segment.get("discontinuity") != prior:
                lines.append("#EXT-X-DISCONTINUITY")
                prior = segment.get("discontinuity")
            lines += [f"#EXTINF:{float(segment['duration']):.6f},", f"media-{ti}-{index}.ts"]
        lines.append("#EXT-X-ENDLIST")
        target = destination / f"local-{ti}.m3u8"
        if target.is_symlink():
            raise RuntimeError("迁移清单路径不安全。")
        target.write_text("\n".join(lines) + "\n")
        inputs.append({"path": str(target), "role": "media" if len(tracks) == 1 else "video" if ti == 0 else "audio"})
    return {"schema": 1, "downloadComplete": True, "inputs": inputs,
            "duration": sum(float(x["duration"]) for x in tracks[0]["segments"]),
            "mode": "single" if len(tracks) == 1 else "av", "legacyImport": True}
