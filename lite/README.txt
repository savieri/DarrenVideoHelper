Darren Video Helper Lite 1.1.0   /   Desktop Chrome 119+
https://github.com/savieri/DarrenVideoHelper

1. Unzip once. Keep the folder containing manifest.json in a permanent location.
2. Open chrome://extensions in desktop Chrome and turn on Developer mode.
3. Click Load unpacked. Select that folder, not the ZIP. Pin the extension if you like.
4. Play a video or audio file. Open the extension, then choose Save or Save audio.
   Refresh the list after switching clips. See chrome://downloads for direct downloads.

Upgrading Lite? Update the files in the original Lite folder and click Reload.
Direct files include MP4, WebM, MP3, M4A, AAC, WAV, FLAC, OGG, Opus and audio WebM.
Audio only reads a supported direct video locally (up to 256 MiB) and copies the main
audio track without re-encoding. AAC exports as M4A, Opus or Vorbis as OGG. Keep the
popup open until export finishes. Extra login requirements or cross-origin restrictions
may prevent audio extraction. The size limit does not apply to direct saves.
Audio processing uses the bundled Mediabunny module. See vendor/NOTICE.txt and
vendor/MPL-2.0.txt for the source, copyright and license.

No external installer, account or background scanner. The popup reads the current page
on request (activeTab + scripting) and starts the chosen file with the downloads API.
No analytics or external backend. Downloading contacts the media origin and appears in
Chrome's download history. Keep signed URLs private. Only save content you may download.

On YouTube, Lite links to YouTube Studio. To download an eligible video you uploaded,
open Content, find your video and choose the three-dot menu > Download. This is a
free YouTube Studio feature. Lite does not extract YouTube streams.

Lite does not merge HLS/DASH, extract blob players or bypass DRM.
Some embedded or authenticated players cannot be read. Try the original video page.
The optional, separate Mac edition has its own installation steps. Keep existing
installations and job data separate. To remove Lite, remove it from chrome://extensions.

中文安装
1. 解压，保留含 manifest.json 的文件夹，不要在加载后移动或删除。
2. 在桌面 Chrome 中打开 chrome://extensions，开启开发者模式。
3. 点击“加载已解压的扩展程序”，选中上述文件夹。无需运行脚本或安装其他工具。
4. 在普通网页播放视频或音频，打开扩展，点击“保存”或“保存音频”。切换后可重新扫描。
   关闭弹窗后，可在 chrome://downloads 查看进度。

在 YouTube 页面上，Lite 提供 YouTube 工作室入口。可在工作室的“内容”里选择自己的视频，
点击 ⋮ → 下载。此免费功能由 YouTube 工作室提供，仅适用于符合条件的自有视频。
更新 Lite 时用新文件覆盖原 Lite 目录，再在扩展管理页点击重新加载。
支持 MP4、WebM、MP3、M4A、AAC、WAV、FLAC、OGG、Opus 等直链。
“仅音频”可在本地从最大 256 MiB 的兼容视频中提取音轨。AAC 输出 M4A，Opus 或 Vorbis
输出 OGG。提取过程中请保持弹窗开启。跨域限制或登录要求可能导致提取失败。
直链原文件下载不受上述大小限制。无法合并 HLS、DASH，也不提取 Blob、绕过 DRM。
部分跨域嵌入和需要特殊登录凭证的播放器可能无法使用。仅下载你有权保存的内容。
Lite 只在点开或重新扫描时读取当前页，由 Chrome 下载选中的文件。无外部统计或后台服务。
完整版是另一套独立安装。请勿覆盖原来的扩展目录。
