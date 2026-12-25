# DarrenVideoHelper v1.2.4

Chrome 视频下载助手，适用于 Apple Silicon、macOS 26 及以上。仅下载你有权保存的媒体。此版本未提供 Windows 安装包。

## 安装与升级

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
