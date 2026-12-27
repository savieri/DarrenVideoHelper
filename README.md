# Darren Video Helper

**Save Bilibili videos as MP4 or just keep the audio.** This free Chrome extension combines compatible tracks locally. On pages with several direct media files, Lite puts the playing one first. No extra app.

**[Download Lite ZIP](https://github.com/savieri/DarrenVideoHelper/releases/download/lite-v1.2.0/DarrenVideoHelper-Lite-v1.2.0.zip)** · [Release & checksum](https://github.com/savieri/DarrenVideoHelper/releases/tag/lite-v1.2.0) · [中文安装指南](README.zh-CN.md) · [Full Mac edition](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4)

## Set up Lite

1. Unzip the Lite download. Keep the folder containing `manifest.json` somewhere permanent.
2. Open `chrome://extensions` in desktop Chrome 119+ and enable **Developer mode**.
3. Click **Load unpacked** and select the **DarrenVideoHelper-Lite** folder. No extra application, terminal command or account is needed.

**Already using Lite?** Replace the contents of your existing Lite folder with the new files and click **Reload** on the extension’s card. Disable a separately installed beta copy. Keep the full Mac edition in its own folder.

## Download from Bilibili

1. Open a video detail page, start playback and click the extension. After changing videos or parts, scan again.
2. Choose a quality when available. **Save** combines compatible video and audio tracks into one MP4 locally. **Audio only** saves the audio track.
3. Keep the popup open until the save finishes. Both tracks together must fit within **256 MiB**. For larger videos, try a lower quality or audio only.

A Bilibili download was confirmed on the live site. Availability depends on the video, quality and permissions. Lite checks the video and part again before saving. If a homepage preview can be matched to a video, Lite offers a link to its detail page.

### Experimental support

End-to-end downloads on the following live sites are unconfirmed.

- **Douyin web and TikTok** require a matching post and an available download link or a source with an explicit download permission signal.
- **YouTube** requires a readable MP4 or WebM file or compatible separate MP4 tracks. Many players only offer streaming. For your own eligible uploads, use [YouTube Studio](https://studio.youtube.com/).

**Record playback** appears on eligible active players. Confirm you have permission before starting. This saves a real-time WebM with sound starting at the current position. Stop and save, pause, seek or let playback end. Keep the popup open. Discard cancels. Recording needs Chrome to expose both tracks, stops around 248 MiB and never uses your microphone or captures your desktop.

**Limits.** Site-specific transfers and audio extraction use up to 256 MiB of input per task. Ordinary direct saves still go through Chrome. Lite respects download restrictions and skips encrypted media and login challenges. The website may reject a file even if it lists the tracks. No extra extension permissions. Lite reads the active page’s player metadata on demand and processes media locally.

## Direct video and audio files

Play something on a web page, then click the extension icon. Look for **Now playing**. Refresh the popup after switching players.

- **Save** downloads the original direct MP4 or WebM video.
- **Save audio** downloads the original audio file, including MP3, M4A, AAC, WAV, FLAC, OGG, Opus and audio WebM. Chrome handles both direct download options after the popup closes.
- **Audio only** copies the main audio track from a compatible video without re-encoding. AAC becomes M4A. Opus and Vorbis become OGG. Keep the popup open until the export finishes. You can cancel while processing.

<img src="docs/lite-popup.png" width="342" alt="Chrome lists the playing video first, with a Save and an Audio only button. A separate audio player has a Save audio button."> <img src="docs/lite-audio.png" width="342" alt="When the audio player is active, its Save audio button appears first.">

Audio export reads the entire video locally, up to **256 MiB** per source. Ordinary direct saves have no Lite size cap. For direct audio, Chrome may choose an equivalent extension such as .mp4 for M4A audio. The original bytes are preserved. The server must allow the extension to read the file without login credentials. If export fails, try saving the original. Check `chrome://downloads` for finished files.

If you downloaded **Code → Download ZIP** instead, unzip and select the **lite** directory inside the repository. The separate **extension** directory is for the full Mac edition and requires its native helper.

## Which edition do I need?

| | Lite 1.2.0 | [Full Mac 1.2.4](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4) |
|---|---|---|
| Setup | Load the unpacked folder in desktop Chrome | Apple Silicon, macOS 26+, bundled helper installation |
| Downloads | Bilibili MP4 merging, direct files and audio extraction | Supported HLS and DASH workflows, local merging, job queue and recovery |
| YouTube | Experimental file support and a Studio shortcut for your uploads | Experimental page extraction for authorized videos. Sign-in may be required and availability varies. |
| Access | On-demand page scan and Chrome downloads | Website and network observation, native messaging and optional browser cookies |

**YouTube creators** can download eligible uploads for free in [YouTube Studio](https://studio.youtube.com/). Open **Content**, find your video and choose **⋮ → Download**. Lite can open Studio when no supported file is available. [YouTube’s eligibility guidance](https://support.google.com/youtube/answer/56100?hl=en)

**Limitations and privacy.** Lite scans accessible video and audio elements and direct file links on request. It has no always-on background service, analytics or remote backend. Chrome contacts the selected media host when you download. Some cross-origin players, login-dependent links, protected videos and streams may be unavailable. A preview can be missing even when a direct link works. Neither edition is intended to bypass DRM. Only save media you have permission to download.

## Install or upgrade the full Mac edition

Download the AppleSilicon ZIP from [v1.2.4](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4), verify the SHA-256 checksum and unzip. The source archive lacks the native runtime. The release is ad-hoc signed and not notarized. Let active jobs finish, quit Chrome and run `install.command`. Reopen Chrome, enable Developer mode and load the unpacked folder at `~/Library/Application Support/DarrenVideoHelper/extension`.

Existing users should keep the original extension ID and job records. If you loaded the extension from another folder, update its contents from the full package’s extension directory and click Reload. Avoid uninstalling the existing extension. The installer’s `--rollback` option rolls back the native helper. Revert manually copied extension files separately. Lite is independent and should stay in a separate folder.

### Full Mac cache and recovery

The helper verifies the finished MP4 before cleaning known temporary inputs. Automatic checks run at Chrome startup, extension installation and hourly while Chrome is running. They cover new v1.2.4 jobs. New failed or unfinished jobs can lose their recovery files after 72 hours of inactivity, requiring a fresh download. New downloads pause at 20 GiB of managed cache or under 5 GiB free space. Active jobs can exceed those thresholds. Legacy failures, unknown files and missing or changed outputs are protected.

For a read-only audit, run the following command. Replacing `--cache-audit` with `--cache-sweep` removes eligible temporary files, including verified legacy download copies.

```sh
"$HOME/Library/Application Support/DarrenVideoHelper/current/native/host-source" --cache-audit
```

## Development

- Lite runs from [lite/](lite) without a build. Run `node --test test/lite*.test.js` and package with `python3 scripts/package-lite.py`. Local media processing uses [Mediabunny 1.66.8](lite/vendor/NOTICE.txt) under [MPL-2.0](lite/vendor/MPL-2.0.txt). It runs only on request.
- Full Mac uses [extension/](extension) and [native/](native). Copy the matching release’s native/runtime, native/bin and THIRD-PARTY directories before building with `./build-macos-package.command`. Run `node --test test/extension_reliability.test.js`, `native/runtime/bin/python3 -m unittest discover -s test` and `native/runtime/bin/python3 test/integration_reliability.py`.

[Report a problem](https://github.com/savieri/DarrenVideoHelper/issues) with the edition, Chrome version and a reproducible example. Omit private URLs, cookies and tokens. · [MIT license](LICENSE)
