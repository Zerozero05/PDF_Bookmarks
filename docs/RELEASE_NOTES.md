# v2.3.0

书单支持按书名、路径和状态组合查找，校对目录时可以在匹配条目之间跳转，并返回刚才读过的 PDF 页。

## 这次更新

- 在书单按 Ctrl+F 查书，Enter 进入结果，Ctrl+A 选中匹配的书。退出查找后可回到完整书单。
- 在目录中输入标题即可筛选。「下一疑点」在当前结果内跳转。全选和批量操作先应用最新筛选，提交改名后会更新选区。
- 按 Alt+← 或 Alt+→ 回到本书浏览过的位置，恢复对应的缩放和滚动位置。窄窗中编辑页码时，确认框按可用宽度换行。

- 设置备份与便携版解包支持较长的 Windows 临时路径，适用于系统仍使用传统路径长度限制的设备。

## 兼容与升级

支持 Windows 10/11 x64 和原有 CLI 参数。继续读取 v1 目录 JSON、带扩展定位信息的 v2 目录、已有书单和本机草稿。升级沿用已有写入偏好。全新配置默认跳过已有书签、启用备份、保留缓存。离线识别可直接使用，AI 目录功能按需配置。可在「帮助 → 版本与更新…」检查新版；更新健康检查失败时会恢复旧程序和旧配置。

## 下载文件

| 文件 | 用途 |
| --- | --- |
| [PDF_Bookmarks_v2.3.0_win_x64.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/PDF_Bookmarks_v2.3.0_win_x64.exe) | 单文件图形版。只想留一个可运行文件时，下载这一项。 |
| [PDF_Bookmarks_v2.3.0_win_x64_portable.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/PDF_Bookmarks_v2.3.0_win_x64_portable.zip) | 便携图形版。完整解压后，运行 `PDF_Bookmarks\PDF_Bookmarks.exe`。 |
| [PDF_Bookmarks_v2.3.0_win_x64_cli.exe](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/PDF_Bookmarks_v2.3.0_win_x64_cli.exe) | 命令行版，用于脚本、预览和批量写入。 |
| [PDF_Bookmarks_v2.3.0_win_x64_full.zip](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/PDF_Bookmarks_v2.3.0_win_x64_full.zip) | 含图形版、命令行版、完整源码、测试、示例和许可。 |
| [PDF_Bookmarks_v2.3.0_win_x64_portable.zip.sha256](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/PDF_Bookmarks_v2.3.0_win_x64_portable.zip.sha256) | 便携 ZIP 的独立 SHA-256 校验值。 |
| [SHA256SUMS.txt](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/SHA256SUMS.txt) | 程序包和更新清单的 SHA-256 清单。 |
| [update-manifest.json](https://github.com/Zerozero05/PDF_Bookmarks/releases/download/v2.3.0/update-manifest.json) | 供程序检查本版更新。 |

[使用与 AI 设置](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.3.0/docs/USAGE.md) · [全部版本记录](https://github.com/Zerozero05/PDF_Bookmarks/blob/v2.3.0/CHANGELOG.md) · [Windows 构建与升级验收](https://github.com/Zerozero05/PDF_Bookmarks/actions/workflows/windows-build.yml)

项目使用 GNU AGPL v3，完整包及便携包附第三方许可。
