# v3.2.0

打开 PDF 后，点「筛查疑点」，再点计数旁的「按章」，先看哪几章最需要校对。核完一处可以回到原来的筛选与查看位置。已有书签可直接编辑，无需重新识别。

- **对照原页。** 在预览旁查看 AI 建议，分别核对标题、层级和页码。可只采纳有用的修改，也可保留原文。接着看下一条或重开同一次对照，无需再次发送。
- **保留手改页。** 调整全书或分段映射时，先列出手工指定的落点，默认保留。导出再读回时，印刷页与 PDF 实际页都能保留。
- **校对扫描书。** 有倒置迹象的目录会在内存中尝试转正重读，页码依据更充分时才采用。框线仍对应原图。窄窗口优先给原页和关键差异留出空间。
- **看清写入范围。** 书单不再把已取消的选择自动选回。单本点「预览写入…」检查改动。批量处理可查看筛选外仍将写入的书，部分失败时可只重新预览失败项。

## 兼容与升级

支持 Windows 10/11 x64。沿用原书单、草稿、设置及 CLI 参数。普通目录继续保存为 v1，需保留独立印刷页和实际页时使用已有的 v2 格式。向 AI 发送书页、写入 PDF 前仍需确认。离线校对无需 API。

可在「帮助 → 版本与更新…」检查更新，或退出旧程序后运行同类型新版。便携版请完整解压到新目录。如需回退，请退出新版再运行[上一正式版](https://github.com/Zerozero05/PDF_Bookmarks/releases/tag/v3.1.0)。回退程序不会撤销已写入 PDF 的书签。

本机试用覆盖三种主题、书单恢复、跨盘更新、合成 PDF 写入和倒置扫描。AI 对照使用模拟响应。复杂版式或页码依据不足时仍需手工校对。实际速度和内存随书籍及设备变化。详见[验证记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.2.0/VALIDATION.md#release-320)。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v3.2.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/PDF_Bookmarks_v3.2.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v3.2.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/PDF_Bookmarks_v3.2.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v3.2.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/PDF_Bookmarks_v3.2.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v3.2.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/PDF_Bookmarks_v3.2.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v3.2.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/PDF_Bookmarks_v3.2.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v3.2.0/update-manifest.json) | 供程序检查本版更新。 |

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.2.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v3.2.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
