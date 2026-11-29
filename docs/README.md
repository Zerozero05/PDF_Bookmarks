# 文档导航

## 使用程序

| 要做的事 | 从这里开始 |
| --- | --- |
| 下载程序并写入第一本 PDF | [下载正式版](https://github.com/Zerozero05/PDF_Bookmarks/releases/latest) · [快速使用](../README.md#快速使用) |
| 识别双栏目录、选择编号、确认目标页 | [从 PDF 生成目录与校对](USAGE.md#从-pdf-生成目录与校对) |
| 配置视觉 API，复核一段扫描文字 | [AI 复核步骤](USAGE.md#vision-review) |
| 准备自己的目录 JSON | [格式说明](USAGE.md#准备目录文件) · [固定偏移示例](../examples/toc.json) · [分段映射示例](../examples/toc.segmented.json) |
| 自动更新或查看本版变化 | [更新与恢复](AUTO_UPDATE.md) · [本版发行说明](RELEASE_NOTES.md) · [历次更新](../CHANGELOG.md) |

## 开发与维护

| 位置 | 内容 |
| --- | --- |
| [源码模块索引](USAGE.md#项目文件) | 根目录保留 GUI、CLI 和识别入口；[updater/](../updater) 负责升级与回滚 |
| [scripts/](../scripts) · [打包与验证](USAGE.md#打包与验证) | 构建、资源和版本检查、冻结包升级验证、性能测量 |
| [tests/](../tests) · [验证记录](../VALIDATION.md) | 按功能组织的回归用例、实际验证条件与限制 |
| [维护流程](MAINTENANCE.md) · [发布检查](RELEASE_CHECKLIST.md) · [更新验收矩阵](UPDATE_ACCEPTANCE.md) | 版本、附件命名、发布及兼容检查 |
| [界面设计](UI_DESIGN.md) · [assets/](../assets) | 界面、交互、图标及设计参考 |
| [项目许可](../LICENSE.txt) · [第三方声明](../THIRD_PARTY_NOTICES.md) · [licenses/](../licenses) | 源码、运行库与模型的许可 |
