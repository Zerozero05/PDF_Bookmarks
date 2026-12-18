# v3.0.0

打开书后优先复用原书签或草稿。可以按正文标题、样例或其他版本起稿，在同一工作台核对目录和实际落点，再看差异并确认写入。

- 书名和状态分列。窄窗保留卷号等区分信息，批量操作只作用于当前选择。按 Ctrl+K 查找不常用的目录工具。
- 支持同页不同落点、恢复整页定位、中文标题分级、成组修正页码偏移。合订时检查分册顺序和页数，每册最多抽查 5 页，文字不足时仍需人工核对。
- AI 校对按所选范围发送，跨页漏节会提示相邻目录页。支持裁图、分字段采纳和复用仍有效的结果。发送前保留确认。
- 写入前查看变化数量、净减少条数和备份选择。可另存带可点击目录的副本，也可导出 Markdown 和数学索引。

## 兼容与升级

支持 Windows 10/11 x64，保留原有 CLI 参数、书单、设置、草稿和 v1/v2 目录 JSON 读取。手动恢复整页定位后，导出的 v2 目录可能包含 `reset_point` 字段，旧版可能无法读取。需要交换这类目录时，请一并升级程序。

可在「帮助 → 版本与更新…」检查更新。离线校对无需 API，在线识别依赖服务权限和网络。发布前用合成 PDF 和模拟 AI 响应验证，未测试个人账户。连续拖动窗口、切换字号并同时筛选大量书籍时，仍可能出现短暂停顿。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v3.0.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/PDF_Bookmarks_v3.0.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v3.0.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/PDF_Bookmarks_v3.0.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v3.0.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/PDF_Bookmarks_v3.0.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v3.0.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/PDF_Bookmarks_v3.0.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v3.0.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/PDF_Bookmarks_v3.0.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.0.0/update-manifest.json) | 供程序检查本版更新。 |

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.0.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.0.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
