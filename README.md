# Darren Video Helper

**A free Chrome extension for saving direct MP4 and WebM videos.** On a page with several clips, Lite puts the playing video first so you can check the thumbnail and save the right file.

**[Download Lite ZIP](https://github.com/savieri/DarrenVideoHelper/releases/download/lite-v1.0.0/DarrenVideoHelper-Lite-v1.0.0.zip)** · [Release & checksum](https://github.com/savieri/DarrenVideoHelper/releases/tag/lite-v1.0.0) · [中文安装指南](README.zh-CN.md) · [Full Mac edition](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4)

## Set up Lite

1. Unzip the Lite download. Keep the folder containing `manifest.json` somewhere permanent.
2. Open `chrome://extensions` in desktop Chrome 119+ and enable **Developer mode**.
3. Click **Load unpacked** and select the **DarrenVideoHelper-Lite** folder. No extra application, terminal command or account is needed.

Play a clip on a web page. Click the extension in Chrome’s toolbar, check **Now playing**, then click **Save**. If you switch clips, reopen the popup or click the refresh arrow. Chrome keeps downloading after the popup closes. Check `chrome://downloads` for progress.

<img src="docs/lite-popup.png" width="370" alt="The Chrome popup detects three clips, lists High Tide as now playing and offers a Save button for each video.">

If you downloaded **Code → Download ZIP** instead, unzip and select the **lite** directory inside the repository. The separate **extension** directory is for the full Mac edition and requires its native helper.

## Which edition do I need?

| | Lite 1.0.0 | [Full Mac 1.2.4](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4) |
|---|---|---|
| Setup | Load the unpacked folder in desktop Chrome | Apple Silicon, macOS 26+, bundled helper installation |
| Downloads | Direct MP4 and WebM files via Chrome | Supported HLS and DASH workflows, local merging, job queue and recovery |
| YouTube | Shortcut to YouTube Studio for your own eligible uploads | Experimental page extraction for authorized videos. Sign-in may be required and availability varies. |
| Access | On-demand page scan and Chrome downloads | Website and network observation, native messaging and optional browser cookies |

**YouTube creators** can download eligible uploads for free in [YouTube Studio](https://studio.youtube.com/). Open **Content**, find your video and choose **⋮ → Download**. Lite provides a shortcut to Studio. It does not download YouTube streams itself. [YouTube’s eligibility guidance](https://support.google.com/youtube/answer/56100?hl=en)

**Limitations and privacy.** Lite scans accessible video elements and direct file links on request. It has no always-on background service, analytics or remote backend. Chrome contacts the selected media host when you download. Some cross-origin players, login-dependent links, protected videos and streams may be unavailable. A preview can be missing even when a direct link works. Neither edition is intended to bypass DRM. Only save media you have permission to download.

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

- Lite runs from [lite/](lite) without a build. Run `node --test test/lite.test.js` and package with `python3 scripts/package-lite.py`.
- Full Mac uses [extension/](extension) and [native/](native). Copy the matching release’s native/runtime, native/bin and THIRD-PARTY directories before building with `./build-macos-package.command`. Run `node --test test/extension_reliability.test.js`, `native/runtime/bin/python3 -m unittest discover -s test` and `native/runtime/bin/python3 test/integration_reliability.py`.

[Report a problem](https://github.com/savieri/DarrenVideoHelper/issues) with the edition, Chrome version and a reproducible example. Omit private URLs, cookies and tokens. · [MIT license](LICENSE)
