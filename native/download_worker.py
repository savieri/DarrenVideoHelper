#!/usr/bin/env python3
"""Pinned yt-dlp download adapter. All local postprocessing belongs to reliability.

post_process is a version-dependent yt-dlp API, exercised against the bundled
version in integration tests. Never run its implicit merger or remove inputs.
"""
import json
import os
from pathlib import Path
import sys

import yt_dlp


def main():
    receipt = Path(sys.argv[1])
    parsed = yt_dlp.parse_options(sys.argv[2:])
    parsed.ydl_opts.update(fixup="never", keepvideo=True, postprocessors=[],
                           compat_opts={"no-direct-merge"}, allow_unplayable_formats=False,
                           skip_unavailable_fragments=False)

    class DownloadOnly(yt_dlp.YoutubeDL):
        def post_process(self, filename, info, files_to_move=None):
            if info.get("has_drm"):
                raise RuntimeError("DRM protected media is unsupported")
            formats = info.get("requested_formats") or [{**info, "filepath": filename}]
            inputs = []
            for fmt in formats:
                path = Path(fmt.get("filepath") or filename)
                if not path.is_file() or path.is_symlink():
                    raise RuntimeError("Downloaded input is missing or unsafe")
                audio = fmt.get("vcodec") == "none"
                video = fmt.get("acodec") == "none"
                inputs.append({"path": str(path.resolve()),
                               "role": "audio" if audio else "video" if video else "media"})
            data = {"schema": 1, "downloadComplete": True, "inputs": inputs,
                    "duration": info.get("duration") or 0,
                    "mode": "av" if len(inputs) > 1 else "single"}
            temporary = receipt.with_suffix(".tmp")
            with temporary.open("w") as stream:
                json.dump(data, stream); stream.flush(); os.fsync(stream.fileno())
            temporary.chmod(0o600)
            os.replace(temporary, receipt)
            info["filepath"] = str(inputs[0]["path"])
            return info

    with DownloadOnly(parsed.ydl_opts) as downloader:
        return downloader.download(parsed.urls)


if __name__ == "__main__":
    sys.exit(main())
