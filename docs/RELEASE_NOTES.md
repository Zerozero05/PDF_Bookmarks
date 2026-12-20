# v3.1.0

这次更新让选书、核对页码和写入前的对照更清楚。打开书后，点顶栏「搜索目录工具」或按 **Ctrl+K**，可以直接查找需要的操作。

- **选对书。** 窄书单优先保留卷号，同名书用年份、作者或所在目录区分。状态有文字和图形标记，筛选后立即操作会按最新范围处理。
- **看清落点。** 预览显示 PDF 实际页和总页数。切换目录原页与目标页时显示相应的页码信息，手动翻页后清除不相关的印刷页。写入前可辨认原书签与将写入的内容。
- **保留手改。** 草稿和后台识别结果同时存在时，可以决定从哪一份继续。换用其他 JSON 时隔离旧结果。整批任务均在本机处理时，确认框会明确说明。
- **三种外观。** 日间用瓷白与靛蓝，夜间用墨蓝与雾蓝，护眼用暖纸与青松。PDF 书页保持原色。减少多选滚动、拖动窗口和切换主题时的重复绘制，共享缓存预算从 40 MiB 调至 32 MiB。
- **更新说明。** 程序内只显示本版正文，去掉重复版本号和下一条记录的链接标记。

## 兼容与升级

支持 Windows 10/11 x64。沿用 v3.0.0 的书单、草稿、设置、目录 JSON 和 CLI 参数。向 AI 发送书页、写入 PDF 前仍需确认。离线校对无需配置 API。

在「帮助 → 版本与更新…」检查更新，或退出旧程序后使用下方同类型的新版。便携版请完整解压到新目录。需要回退时，退出新版并运行[上一正式版](https://github.com/Zerozero05/PDF_Bookmarks/releases/tag/v3.0.0)。回退程序不会撤销已写入 PDF 的书签。

试用版用合成 PDF 验证了三种主题、三档字号、草稿恢复和书签写入。AI 使用模拟响应，未调用个人账户。缓存预算仅适用于共享缓存，实际内存和速度随书籍及运行环境变化。[本机验证记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.1.0/VALIDATION.md#release-310)

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v3.1.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/PDF_Bookmarks_v3.1.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v3.1.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/PDF_Bookmarks_v3.1.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v3.1.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/PDF_Bookmarks_v3.1.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v3.1.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/PDF_Bookmarks_v3.1.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v3.1.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/PDF_Bookmarks_v3.1.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.1.0/update-manifest.json) | 供程序检查本版更新。 |

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.1.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.1.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
