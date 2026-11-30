# v2.1.0

在「目录校对 → 书籍工作区」一次加入多本 PDF。其中一本生成目录后即可开始校对，其余任务继续在后台运行。

## 更新内容

1. 书单跨次保存。逐本记住页码范围、栏数、关联 JSON 和识别结果。支持多选、批量设置、开始、取消、移除与清空。
2. 按书选择本地识别、AI 识别或 AI 复核已有目录。发送前核对书籍、目录页、服务和模型。返回结果带原目录行位置，建议由用户采纳。最多两本同时处理，其中本地 OCR 同时一本。
3. 支持粘贴整章目录、批量校准目标页、设置书签页内落点及 PDF 页标。可用合成目录图测试视觉 API。连续选行合并预览请求。

## 兼容与升级

支持旧目录 JSON v1。含扩展定位信息的目录使用 v2，请用本版写入。退出程序后可重新提交中断任务，已完成结果保存在本机。工作区清空只移除书单和对应工作区结果，PDF、已有目录 JSON 与编辑器独立暂存草稿保留。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v2.1.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/PDF_Bookmarks_v2.1.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v2.1.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/PDF_Bookmarks_v2.1.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v2.1.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/PDF_Bookmarks_v2.1.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v2.1.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/PDF_Bookmarks_v2.1.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v2.1.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/PDF_Bookmarks_v2.1.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.1.0/update-manifest.json) | 供程序检查本版更新。 |

## 验证范围

已用三本合成 PDF 验证后台队列、持久书单和批量清空。AI 识别与 JSON 复核使用模拟服务验证，实际识别质量取决于所选视觉模型。

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.1.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.1.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
