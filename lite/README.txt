Darren Video Helper Lite 1.2.0   /   Desktop Chrome 119+
https://github.com/savieri/DarrenVideoHelper

1. Unzip once. Keep the folder containing manifest.json in a permanent location.
2. Open chrome://extensions in desktop Chrome and turn on Developer mode.
3. Click Load unpacked. Select that folder, not the ZIP. Pin the extension if you like.
4. Play a video or audio file. Open the extension, then choose Save or Save audio.
   Refresh the list after switching clips. See chrome://downloads for direct downloads.

Select the DarrenVideoHelper-Lite folder. If you already have Lite installed,
update its files and click Reload. Disable any separate beta copy.
Open Test details in the popup to copy the site and result code. It never
contains page links, media links, titles, account information or cookies.
Direct files include MP4, WebM, MP3, M4A, AAC, WAV, FLAC, OGG, Opus and audio WebM.
Audio only reads a supported direct video locally (up to 256 MiB) and copies the main
audio track without re-encoding. AAC exports as M4A, Opus or Vorbis as OGG. Keep the
popup open until export finishes. Extra login requirements or cross-origin restrictions
may prevent audio extraction. The size limit does not apply to ordinary direct saves.
Media processing uses the bundled Mediabunny module. See vendor/NOTICE.txt and
vendor/MPL-2.0.txt for the source, copyright and license.

No external installer, account or background scanner. The popup reads the current page
on request (activeTab + scripting) and starts the chosen file with the downloads API.
No analytics or external backend. Downloading contacts the media origin and appears in
Chrome's download history. Keep signed URLs private. Only save content you may download.

Save a Bilibili video
Open a specific video and play it. Keep the popup open during site-specific
downloads (up to 256 MiB total input). Scan again after switching videos.
Choose a quality if available. Save merges compatible video and audio tracks
locally into MP4. Audio only saves the audio track. If a file exceeds the limit,
try a lower quality. Refresh the list after switching to another part.

Experimental support for YouTube, Douyin web and TikTok
YouTube requires a readable file or compatible MP4 tracks. TikTok and Douyin
need an identifiable post and an available download option. End-to-end
downloads on these three live sites are unconfirmed.
A site can deny access even after a link is found. No guarantee for every post.

Record playback is optional. Only use it with permission. It records the selected
player from the current position into a WebM with sound in real time. Stop and
save, pause, seek or let playback end. Discard cancels. Keep the popup open.
Both tracks must be available. Recording stops around 248 MiB. No microphone
or desktop capture. For your own eligible uploads, open YouTube Studio, choose
Content and select Download in the video's menu.

Lite skips protected media, HLS playlists, and sources that require extra
credentials or unsupported streaming protocols. Never use it to bypass DRM.
Some embedded or authenticated players cannot be read. Try the original video page.
The optional, separate Mac edition has its own installation steps. Keep existing
installations and job data separate. To remove Lite, remove it from chrome://extensions.

中文安装
1. 解压，保留含 manifest.json 的文件夹，不要在加载后移动或删除。
2. 在桌面 Chrome 中打开 chrome://extensions，开启开发者模式。
3. 点击“加载已解压的扩展程序”，选中上述文件夹。无需运行脚本或安装其他工具。
4. 在普通网页播放视频或音频，打开扩展，点击“保存”或“保存音频”。切换后可重新扫描。
   关闭弹窗后，可在 chrome://downloads 查看进度。

在 B 站打开视频详情页并播放，切换作品或分 P 后重新扫描。可选清晰度时，选择合适的一档。
“保存”会将兼容的音视频轨在本地合并为 MP4。“仅音频”会单独保存音轨。超过大小限制时可降低清晰度。
YouTube、网页版抖音、TikTok 为实验性支持，尚未在真实网站完成下载验证。
YouTube 需要可读取的完整文件或兼容的分离音视频轨。抖音和 TikTok 需要能匹配作品且允许下载。
站点专用下载每次最多读取 256 MiB，保存完成前保持弹窗开启。
部分播放器可选“录制当前播放”。确认有权录制后，从当前位置实时录制为带声音的 WebM。
点击停止并保存、暂停、跳转或播放结束时收尾。约 248 MiB 自动停止。点击放弃可取消。
只录制选定播放器，不使用麦克风，不录桌面。请保持弹窗开启。
自己的合格 YouTube 视频可在 YouTube 工作室的“内容”中点击 ⋮ → 下载。
正式版文件夹为 DarrenVideoHelper-Lite。已有正式版可更新原目录并点击“重新加载”。若另外加载过测试版，请先停用。
如需反馈，展开弹窗底部的“测试信息”，复制网站和状态码即可。信息中不含标题、网址、账号或 Cookie。
支持 MP4、WebM、MP3、M4A、AAC、WAV、FLAC、OGG、Opus 等直链。
“仅音频”可在本地从最大 256 MiB 的兼容视频中提取音轨。AAC 输出 M4A，Opus 或 Vorbis
输出 OGG。提取过程中请保持弹窗开启。跨域限制或登录要求可能导致提取失败。
普通直链原文件下载不受上述大小限制。不支持 HLS 播放列表或绕过 DRM。
部分跨域嵌入和需要特殊登录凭证的播放器可能无法使用。仅下载你有权保存的内容。
Lite 在点开、重新扫描或确认操作时读取当前页，由 Chrome 下载选中的文件。无外部统计或后台服务。
完整版是另一套独立安装。请勿覆盖原来的扩展目录。
