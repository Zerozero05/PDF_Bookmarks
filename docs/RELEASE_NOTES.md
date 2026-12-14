# v2.4.0

打开 PDF 后可以从上次校对的位置继续，补全缺失的目标页，再对照原书签确认写入。

## 这次更新

- **继续校对**。在首页接着处理上次暂存的书。切书时先保护当前修改，筛选条件只对当前书生效。指定配套 JSON 时优先使用该文件。
- **减少重复识别**。没有可复用结果时，先在本机尝试从带明确标题的文字目录起稿。扫描页仍由你启动 OCR。AI 复核优先选取多选、筛选结果或疑点对应的目录页，发送前可核对范围。
- **写入前只看差异**。在全目录视图补全目标页后直接预览，仍有缺页时定位到该项。展开「写入详情」对照原书签与新目录，确认后才修改 PDF。
- **窄窗更易读**。长文件名优先显示书名，原目录页自动适宽，小页面居中，手动缩放随草稿保留。三种主题简化页眉和工具栏，拖动窗口时合并布局更新。

## 兼容与升级

支持 Windows 10/11 x64，保留原有 CLI 参数、v1/v2 目录 JSON、书单、草稿和写入偏好。可从「帮助 → 版本与更新…」升级，更新健康检查失败时恢复旧程序和旧配置。手动安装可按下表选择单文件或便携版。

自动适宽下限为 50%，极窄窗口仍可横向滚动。离线校对无需 API，在线识别依赖所配置服务的权限和网络。发布前使用合成书及本机模拟视觉服务验证，未测试个人账户。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v2.4.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/PDF_Bookmarks_v2.4.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v2.4.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/PDF_Bookmarks_v2.4.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v2.4.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/PDF_Bookmarks_v2.4.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v2.4.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/PDF_Bookmarks_v2.4.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v2.4.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/PDF_Bookmarks_v2.4.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.4.0/update-manifest.json) | 供程序检查本版更新。 |

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.4.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.4.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
