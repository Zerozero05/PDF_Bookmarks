# v2.2.0

打开 PDF 后就能校对已有书签、查看目标页，并将目录保存为 JSON 或直接写回当前书。没有书签的 PDF 可以从目录页识别。

## 这次更新

- **一个目录工作台。** 书单支持批量拖入、切书和重启恢复。处理多本已有目录的书时，从「视图 → 批量写入…」预览并勾选。
- **AI 生成与校对。** 连接自己的视觉服务后，可从目录原页生成目录，也可对照原书签或本地 OCR 结果修改标题、层级和页码。可逐条采纳、按页续接，也可只复核一个选区。
- **只处理需要关注的条目。** 有效目录可直接保存。缺失或越界的目标会定位到对应行，供补全后再试。喜欢逐项确认的用户可在「识别设置 → 目录规则」开启。
- **写入偏好集中设置。** 在「识别设置 → 书签写入」设定是否替换已有书签、备份原 PDF、清理茉莉花缓存。写入当前书时还能调整本次选项。启用缓存清理前须退出 Zotero。

## 兼容与升级

支持 Windows 10/11 x64 和原有 CLI 参数。继续读取 v1 目录 JSON、带扩展定位信息的 v2 目录、已有书单和本机草稿。升级沿用已有写入偏好。全新配置默认跳过已有书签、启用备份、保留缓存。离线识别可直接使用，AI 目录功能按需配置。可在「帮助 → 版本与更新…」检查新版；更新健康检查失败时会恢复旧程序和旧配置。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v2.2.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/PDF_Bookmarks_v2.2.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v2.2.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/PDF_Bookmarks_v2.2.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v2.2.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/PDF_Bookmarks_v2.2.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v2.2.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/PDF_Bookmarks_v2.2.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v2.2.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/PDF_Bookmarks_v2.2.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.2.0/update-manifest.json) | 供程序检查本版更新。 |

## 验证范围

Windows 源码回归覆盖 1,054 项，含单独在两个盘之间补测的便携版移动。使用合成 PDF 核对了 42 项书签的标题、层级和实际目标页，以及备份、取消、重启和缓存选项。独立试用版检查覆盖三种主题、三档字号、窄窗与常规窗口共 18 种组合。发布流程会从标签源码构建 Windows 程序，验证升级、回滚及附件哈希后公开。

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.2.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.2.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
