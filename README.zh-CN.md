# Darren Video Helper

**免费开源的 Chrome 音视频下载扩展。** 同一页有多个播放器时，Lite 会把正在播放的内容排在前面。无需安装其他应用。

**[下载 Lite 压缩包](https://github.com/savieri/DarrenVideoHelper/releases/download/lite-v1.1.0/DarrenVideoHelper-Lite-v1.1.0.zip)** · [发布说明与校验值](https://github.com/savieri/DarrenVideoHelper/releases/tag/lite-v1.1.0) · [English](README.md) · [Mac 完整版](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4)

## 安装 Lite

1. 解压 Lite ZIP，把含有 `manifest.json` 的文件夹放在固定位置，以后不要移动或删除。
2. 在桌面 Chrome 119 或更新版本中打开 `chrome://extensions`，开启**开发者模式**。
3. 点击**加载已解压的扩展程序**，选择 **DarrenVideoHelper-Lite** 文件夹。无需运行安装脚本，也不用另装工具。

**已安装 Lite 的用户**请用新包中的文件更新原 Lite 目录，然后在扩展管理页点击“重新加载”。Mac 完整版请保留在独立目录。

## 如何下载

先播放想保存的内容，再打开扩展，找到“正在播放”的条目。换片后重新打开弹窗或点击右上角刷新。

- **保存**下载原始 MP4 或 WebM 视频。
- **保存音频**直接下载 MP3、M4A、AAC、WAV、FLAC、OGG、Opus 和音频 WebM 等文件。以上两种直链下载交给 Chrome 后即可关闭弹窗。
- **仅音频**从支持的视频中提取主音轨，保留原编码。AAC 输出 M4A，Opus 和 Vorbis 输出 OGG。提取完成前请保持弹窗开启，处理过程中可以取消。

<img src="docs/lite-popup.png" width="342" alt="Chrome 弹窗将播放中的视频置顶，视频可选保存或仅音频，独立音频可点保存音频。"> <img src="docs/lite-audio.png" width="342" alt="播放中的独立音频排在列表顶部，点击保存音频下载原文件。">

提取时需在本地读取整个直链视频，单个源文件上限为 **256 MiB**。普通直链下载不受此限制。Chrome 有时会根据源站提供的媒体类型调整后缀，例如把 M4A 音频保存为 .mp4，文件内容保持不变。若视频需要额外登录凭证、源站不允许读取，或音轨不兼容，可尝试保存原文件。在 `chrome://downloads` 查看结果。

如果你从 **Code → Download ZIP** 下载了整个源码，请解压后选择其中的 **lite** 目录。`extension` 目录属于 Mac 完整版，需另外安装本地助手。

| 功能 | Lite 1.1.0 | Mac 完整版 1.2.4 |
|---|---|---|
| 安装 | 桌面 Chrome 直接加载 | Apple Silicon、macOS 26 及以上，需安装包内的助手 |
| 下载 | 下载音视频直链、本地提取音轨 | 支持部分 HLS、DASH，提供本地合并、队列和恢复 |
| YouTube | 提供工作室入口，方便下载自己上传的合格视频 | 可尝试解析获准下载的视频，可能要求登录，部分视频不可用 |
| 权限 | 按需读取当前页，使用 Chrome 下载功能 | 观察页面和网络请求，与本地助手通信，可选用浏览器 Cookie |

**YouTube 创作者**可以在 [YouTube 工作室](https://studio.youtube.com/) 的“内容”中找到自己的视频，点击 **⋮ → 下载**。该免费功能由工作室提供，Lite 仅提供快捷入口，不在浏览器里解析 YouTube 视频流。[可下载范围见 YouTube 说明](https://support.google.com/youtube/answer/56100?hl=zh-Hans)。

**隐私与限制**　Lite 仅在打开弹窗和重新扫描时读取可访问的音视频元素及文件链接，没有常驻后台、数据统计或远程服务。发起下载时 Chrome 会联系视频源站。跨域播放器、需要额外验证的链接及流媒体可能无法识别，有些直链可以下载但没有缩略图。两个版本都不用于绕过 DRM。请仅下载你获准保存的内容。

**开发 Lite**　直接加载 `lite/` 即可。运行 `node --test test/lite.test.js` 测试，使用 `python3 scripts/package-lite.py` 打包。音轨提取使用包内的 [Mediabunny 1.66.8](lite/vendor/NOTICE.txt)，按 [MPL-2.0](lite/vendor/MPL-2.0.txt) 分发。

## Mac 完整版 v1.2.4 安装与升级

完整版采用临时签名，未经过 Apple 公证。Lite 和完整版相互独立，请勿用 Lite 覆盖原版目录。

从 [Releases](https://github.com/savieri/DarrenVideoHelper/releases/tag/v1.2.4) 下载 AppleSilicon ZIP，核对 SHA-256 后解压。源码 ZIP 不包含运行库。等待当前任务结束，退出 Chrome，运行 install.command。打开 chrome://extensions，启用开发者模式，加载 ~/Library/Application Support/DarrenVideoHelper/extension 。旧用户若原来从下载目录加载，请用新版 extension 内容更新原目录，再点重新加载，保留原扩展 ID 和任务记录。不要卸载原扩展。安装程序支持 --rollback 回退本地助手，手工更新的扩展也须同步回退。

## 缓存与恢复

完成后核对成品 SHA-256，清除该任务可确认的下载输入和临时文件。Chrome 启动、扩展安装及每小时尝试补扫。浏览器关闭时没有后台定时服务。自动检查仅处理此版本起新建的任务。手动命令也会检查旧版已验证的成品。旧失败任务、旧检查点、活跃任务、未知文件及成品缺失或变化的任务均保留。

新版新建的失败或未完成任务在账本和缓存均静置 72 小时后可自动清理，届时需要重新下载。新任务启动时，若该输出目录新版管理的缓存达 20 GiB 或磁盘可用空间低于 5 GiB，将暂停接收新下载。正在运行的任务可能超过该阈值。

在终端运行以下命令只统计可回收内容。将 --cache-audit 改为 --cache-sweep 会清理通过检查的缓存，包括旧版已验证成品的下载副本。

```sh
"$HOME/Library/Application Support/DarrenVideoHelper/current/native/host-source" --cache-audit
```

## 开发

Git 中保留应用源码及测试。完整依赖、许可证和校验清单随 Release 分发。开发时从同版本完整包复制 native/runtime、native/bin、THIRD-PARTY，运行 ./build-macos-package.command 生成完整包。使用 node --test test/extension_reliability.test.js 和 native/runtime/bin/python3 -m unittest discover -s test 测试，另运行 native/runtime/bin/python3 test/integration_reliability.py 进行本地媒体集成测试。
