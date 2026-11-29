# v2.0.0

PDF_Bookmarks 可在 Windows 10/11 x64 上为普通 PDF 和 Zotero 附件生成、校对并写入多级书签。本版把目录原页、识别候选和目标页放进同一校对流程。离线 OCR 可直接使用，遇到难辨的局部扫描时也可调用自己的视觉服务。

## 更新内容

1. **双栏与换行标题。** 遇到横跨两栏的章标题时，按分段顺序读取左右栏，结合缩进和行距判断标题续行。在页顶可选自动、单栏或双栏布局，并指定标题编号方式。
2. **从疑点回到原页。** 从断档节号、重复项或异常页码定位原文。复读后在原图下方对照标题、层级与页码，可只采纳选中的变化，撤销后回到此前的校对位置。
3. **按需使用 AI。** 打开 PDF 前即可在「识别设置 → AI 服务」填写兼容的视觉模型、服务地址和密钥。框选后先看裁图，点击发送才请求服务。密钥默认仅在本次运行内使用，勾选记住后由 Windows 凭据管理器保存，可随时忘记。采纳结果仍需人工确认。
4. **书签写入与目录校对。** 单本书可收起队列，把空间留给原页。批量写入前可逐本查看勾选范围和跳过原因。「视图」集中管理字号、置顶与专注状态，「帮助」可直接打开快捷键表。三种主题共用相同操作。
5. **窗口与预览修正。** 载入目录前可独立查看 PDF；载入后继续使用当前专注模式。修复调整字号后切换工作页时标签文字截断，并减少切页时重复保存相同设置。

## 从旧版升级

沿用目录 JSON v1、命令行参数及设置 schema 1。单文件版和便携版均可从「帮助 → 版本与更新」检查更新。先保存草稿或目录并关闭工作台内容，按提示安装。手动更新便携版时请完整解压。PDF 的原路径写入、可选备份与两项独立的写后清理沿用现有设置。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v2.0.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/PDF_Bookmarks_v2.0.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v2.0.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/PDF_Bookmarks_v2.0.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v2.0.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/PDF_Bookmarks_v2.0.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v2.0.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/PDF_Bookmarks_v2.0.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v2.0.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/PDF_Bookmarks_v2.0.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.0.0/update-manifest.json) | 供程序检查本版更新。 |

## 验证范围

本地 Windows 回归共 922 个用例，其中一个跨盘用例另在 E 到 D 盘实测通过。使用合成中文扫描件验证了离线识别，并在写入后逐项读回书签。AI 的发送、候选采纳与撤销使用模拟服务验证。真实模型的速度、费用和识别质量取决于所配服务。[验证记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.0.0/VALIDATION.md#v2-local-regression)

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.0.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.0.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
