# 界面设计与兼容约定

<a name="review-fixes"></a>

## 小窗口的校对顺序 · 2026-12-30 · v3.2.0

- 书名与状态保持两列。系列书名优先露出能分清卷次的数字。状态图标、当前书指针和批量框各自表示一种含义。隔行底色不能产生第三种勾选状态。
- 筛选改变可见范围，主动选择才改变操作范围。临时筛选不替换记住的书。即使刚取消选择就退出查找、收起书单或关闭程序，下一次展开仍应保持零选。
- 右栏按实际行高和工具条尺寸排布。原页、建议原行、两侧文字与页码、替换保护优先。清单先收表头，再减行数。高度恢复后重新展开到最多三行。窄窗仍可复看保留项、查看完整说明并用键盘换行。
- 返回时按文件身份、条目及落点核对保存的位置。条目提示跟随选择更新，保存错误单独保留。更改全书规则前，可以在影响预览中查看哪些页码将保持原值。

<a name="interaction-review"></a>

## 校对细节 · 2026-12-30 · v3.2.0

**一次只解决一个定位问题。** 书单固定四字状态宽度。当前书、焦点、选择和任务结果各有标记。图形在固定槽位内微调，图标和文字随实际状态同时替换。长文件名保留能识别卷次的信息，完整路径仍可查阅。参考 [Primer 的文字截断建议](https://primer.style/accessibility/patterns/truncation/) 和 [Apple 图标设计](https://developer.apple.com/design/human-interface-guidelines/icons)。

**让操作可预判。** 横拖只在跨级时计算新上级。首次预告可用约 100 毫秒描出短线，继续拖动、取消、减少动态效果时直接显示结果或收起。短线表示归属，不表示插入位置。按章总览复用目录区，退出后恢复条目与筛选。参考 [Atlassian 拖放设计](https://atlassian.design/components/pragmatic-drag-and-drop/design-guidelines)、[Windows 语义缩放](https://learn.microsoft.com/en-us/windows/apps/design/controls/semantic-zoom) 和 [滚动锚定](https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Scroll_anchoring/Overview)。

**把证据放在决定旁。** 局部建议使用现有裁图缓存和带标记的文本，行框不推算单字位置。印刷页、PDF 目标和相对调整量分开说明。按当前字体测量标题和页码提示，空间不足时先把页码依据换到下一行。应用前保留验证，发送和写入各自确认。参考 [Acrobat 可疑文本复核](https://helpx.adobe.com/acrobat/desktop/create-documents/scan-documents-to-pdfs/fix-scanned-text.html) 和 [Microsoft HAX 局部解释](https://www.microsoft.com/en-us/haxtoolkit/pattern/g11-a-local-explanations/)。

以上采用交互思路，使用既有 Tk、Pillow 和 PDF 渲染路径实现。没有引入网页运行时、后台循环动画或新服务。

<a name="parallel-review"></a>

## 并排校对 · 2026-12-26 · v3.2.0

**一个工作台。** 先识别正在改哪本书，再看左侧目录与右侧页面。书单标记当前书和批量选择，单书写入预览始终标明目标。标题行保留书签形标记，主体用分隔线、对齐和留白区分层次。日间用瓷白与靛蓝，夜间用墨蓝与雾蓝，护眼用暖纸与青松。页码右对齐，原书图像保持原色。

**逐项核验。** 进入疑点时记住搜索、类别、条目和滚动位置。候选页保留推算依据，必须能区分“正在看”和“已设置”。AI 差异在预览侧展开，左侧仍可查看章节。差异用删除线、下划线和字段名称表达，颜色只作补充。关联调整先展开再采纳。收起后回到正文，不重发识别请求。保留用户自定义键位。

**尺寸和速度。** 沿用现有 Tk/ttk，按实际可用宽度收纳次要操作。拖动分隔线时延迟重算目录原页，手动缩放不触发自动适宽。反复选行复用筛选统计。验收要比较同一批合成书的可见行数、窄窗、大字、滚动尾延迟、内存和最后显示的页面，不能用设计预览替代运行结果。

**参考与取舍。** 借鉴 [Linear 的界面重排](https://linear.app/now/how-we-redesigned-the-linear-ui)整理对齐和工作区层次，参考 [Carbon 表格操作](https://www.carbondesignsystem.com/building-blocks/core/components/data-table/guidelines)分开批量选择与单项操作。参照 [Transkribus 的行与图像对照](https://help.transkribus.org/transcribing-manually-0)组织来源联动，结合 [Codex 的改动复核](https://openai.com/index/introducing-the-codex-app/)保留逐项判断和撤销。另从[扫描书签应用案例](https://www.douyin.com/video/7569566972753546505)的公开文字与[目录校准演示](https://www.bilibili.com/video/BV1U7vqBuEWG/)的简介提炼操作场景。这些材料不作为速度或准确性证据。没有引入外部界面运行库或复制第三方素材。

## 工作台与页码对照 · 2026-12-20

日间用瓷白与靛蓝，夜间用墨蓝与雾蓝，护眼用暖纸与青松。暖色表示目录原页和原书签，青色表示目标页和修改结果。书单用文字和形状同时标记状态，当前打开的书与批量选中的书分别标记。标题缩略时优先保留卷号。PDF 原页不换色。

书单按行高复用选中背景，滚动时收起书名提示。工具分组随可用宽度换行，无印刷页的书自动收起空列。三种外观、字号与滚动的实测范围见[验证记录](../VALIDATION.md#release-310)。

## 窄窗对照 · 2026-12-14

工作台把当前书名与操作提示放在同一块文档栏。标题区按日间、夜间和护眼三种外观调成浅青灰、深青灰和浅绿，用一条书签色细线连接标题与提示。原有蓝色或绿色仍标记所选条目与写入操作。文件名按原文搜索，窄书单只为屏幕上可见的行测量文字。

参照 [Fluent 2 工具栏](https://fluent2.microsoft.design/components/web/react/core/toolbar/usage) 的分组方式，预览顶部只保留对照、翻页和页码输入，缩放及页面工具集中在下方。任务进行时在页眉显示取消按钮，避免正文上下跳动。

原目录页在请求渲染前确定比例。纸张比画布窄或矮时，分别沿对应方向居中，保持页面坐标原点不变。窗口连续变化期间复用当前页面，等 Tk 处理完排队的尺寸事件，再一起更新顶栏、外框和正文。

## 目录工作台配色 · 2026-12-13

日间采用雾蓝与白色，夜间采用深蓝灰与浅蓝，护眼采用浅鼠尾草绿与松绿。渐变只留在首页插图附近。章节行使用浅色差和加粗标题，待定位项用琥珀色并保留文字提示。AI 对照中的原文与修改分别沿用目录原页和目标页的配色，变更片段加下划线。

书单数量靠近批量操作，给顶部查找留足空间。预览上方只留原页、目标页和翻页，页面工具与缩放同组。主工作台底行左侧显示草稿状态，右侧保存目录或预览写入。窄窗允许工具按组换行，PDF 保留原始颜色。

这种搭配借鉴 Fluent 对中性背景和强调色的分工，以及 Apple、Material 按组件用途和外观分别配色的做法。取色后按 WCAG 的相对亮度算法核对文字与底色，并在 Windows 窗口观察色块衔接。[Fluent 颜色](https://fluent2.microsoft.design/color/) · [Apple 颜色](https://developer.apple.com/design/human-interface-guidelines/color) · [Material 颜色角色](https://m3.material.io/styles/color/the-color-system/) · [W3C 对比度](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)

<a name="review-navigation"></a>

## 查找与跨页核对 · 2026-12-06

书单的查找入口挂在标题行，按需展开。书名、路径和显示状态可以组合匹配；数量留在原处，空结果区直接提供清除。目录工作台在输入停顿后应用标题筛选，保留章节上下文，下一疑点与当前搜索范围一致。书单搜索只读现有行，避免每次击键读取书库或 PDF。设计对照了 Zotero 的库内检索、GNOME 的即时结果、Fluent 的搜索范围提示和 Ant Design 的空结果处理。[Zotero 检索](https://www.zotero.org/support/searching) · [GNOME 搜索](https://developer.gnome.org/hig/patterns/nav/search.html) · [Fluent 搜索框](https://fluent2.microsoft.design/components/web/react/core/searchbox/usage) · [Ant Design 数据列表](https://ant.design/docs/spec/data-list-cn/)

「上一页」继续用于翻相邻页。要回看上一个核对位置，可用 Alt+← 或现有页面显示菜单。只给实际渲染成功的页登记位置，保留本书最近 48 个页码、缩放和滚动坐标；重绘和同页缩放共用一条记录。页面类型沿用主题强调色的短线，目录和预览仅在溢出时显示滚动条。[Okular 浏览历史](https://docs.kde.org/stable_kf6/en/okular/okular/navigating.html) · [SumatraPDF 快捷键](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts)

| GitHub 项目 | 2026-12-06 查阅状态 | 检查范围与采用理由 |
| --- | --- | --- |
| SumatraPDF | 18,131 星，未归档。与本次相关的 DisplayModel 最近更新于 2026-12-05。Windows 原生 C++ 阅读器；GitHub 标记 GPL-3.0，项目另列组件许可。 | 查阅页面滚动状态、导航点及快捷键，用于定义跨页返回和连续重复页的行为。[项目与许可证](https://github.com/sumatrapdfreader/sumatrapdf) · [对应源码](https://github.com/sumatrapdfreader/sumatrapdf/blob/46ee371956d0391e170ff62db016a317a667d864/src/shared/DisplayModel.cpp) |
| Mozilla PDF.js | 54,245 星，未归档。与本次相关的 pdf_history.js 最近更新于 2026-09-20。Apache-2.0，浏览器 JavaScript，源码构建使用 Node.js 与 gulp。 | 查阅位置提交、后退和前进接口，用于区分浏览历史和目录编辑撤销。两项均在现有 Tk 桌面代码内实现，未安装或运行参考软件。[项目与许可证](https://github.com/mozilla/pdf.js) · [对应源码](https://github.com/mozilla/pdf.js/blob/accd78d0e4d8c48febf756b6cbf674a33aae5c69/web/pdf_history.js) |

中文交互文章补充了搜索入口和结果反馈的设计背景。B 站查阅了 Zotero 检索教程的标题与简介，小红书查阅了公开案例索引与设计师的组件案例，抖音查阅了开放平台的交互建议。视频和图片内容未作逐帧验证，上述具体操作以可核对的阅读器文档及源码为据。[优设搜索设计](https://www.uisdc.com/4-skill-master-search-design) · [B 站检索教程](https://www.bilibili.com/video/BV1aT411r7hB) · [小红书组件案例](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese) · [抖音开放平台](https://developer.open-douyin.com/docs/resource/zh-CN/live-interactive-tools/design/interactive-tools-tips)

## 既有工作台设计

目录表默认把空间留给标题、印刷页和实际页。按疑点跳转时，目标仍在筛选结果内就保留筛选。需要逐项确认时才显示整列校对标记和进度线。此处借鉴 GitHub 对审阅进度的独立记录，以及 VS Code 在文档内跳到问题位置的做法。[GitHub 审阅](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/reviewing-proposed-changes-in-a-pull-request) · [VS Code 问题导航](https://code.visualstudio.com/docs/reference/default-keybindings)

底部把「保存 JSON」做成直接动作，箭头收纳另存和位置选项。原地写入前展示实际书名、数量和替换策略。可就地修正的错误留在编辑现场，减少切断操作的弹窗。[Microsoft 拆分按钮](https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/buttons) · [Microsoft 确认提示](https://learn.microsoft.com/en-us/windows/win32/uxguide/mess-confirm)

批量页和工作台共享同一个窗口。切页时隐藏工具栏收到的尺寸可能来回变化。工具栏在重新显示时按实际宽度安排分组，编辑区和提示文字也在可见时更新尺寸。

书单顶部显示标题和数量，下一行提供添加与管理。底部只有随选择变化的主要操作。完整路径和任务细节按需展开，列表装得下时把滚动条的位置留给书名。工作台将默认值收进识别设置，调节单本书时再展开规则。[Apple 侧栏](https://developer.apple.com/design/human-interface-guidelines/sidebars) · [Fluent 2 工具栏](https://fluent2.microsoft.design/components/web/react/core/toolbar/usage)

AI 对照在 PDF 原页下方默认显示一条差异。标题相同时只显示一次，仅列变化的层级或页码。「清单」按需展开，保留跳选、多选与批量操作。采纳后转到下一项，结束时只留结果提示。筛选采用 VS Code 差异编辑器收起相同内容的思路。结果反馈靠近操作位置。[Word 逐项接受修订](https://support.microsoft.com/en-us/word/accept-or-reject-tracked-changes-in-word) · [VS Code 差异编辑器配置](https://github.com/microsoft/vscode/blob/main/src/vs/editor/common/config/editorConfigurationSchema.ts) · [Ant Design 轻量操作](https://ant.design/docs/spec/lightweight/) · [小红书设计指南「清晰」](https://miniapp.xiaohongshu.com/doc/DC772457)

窄窗将次要操作收入短菜单。页码和前后翻页排成一组，输入页码时直接使用右边的「前往」，固定按钮宽度。这两处沿用原生主题和键盘操作，复用已显示的 PDF 页和本次识别结果。[Apple 工具栏指南](https://developer.apple.com/design/human-interface-guidelines/toolbars) · [Windows 命令栏](https://learn.microsoft.com/en-us/windows/apps/design/controls/command-bar)

工作台根据当前书显示生成、校对或继续对照。范围选择放在发送清单中，列出实际涉及的目录页。书单管理、目录编辑和页面工具各用一级分组，保留原有快捷键。[Fluent 2 菜单](https://fluent2.microsoft.design/components/web/react/core/menu/usage)

书单借鉴用户给出的侧栏示例，在相邻单选行之间移动细短线。多选沿用系统高亮，滚动时标记直接跟随行位置。拖动内侧边缘时只更新分隔线，松手后一次调整 PDF 区域。鼠标双击或分隔线获得键盘焦点后按 Home 可恢复自动宽度。

窄侧栏每本书占两行，书名和状态各用整行。空间充足时恢复带标题的双列表格。切换宽度或字号只改变树控件的显示列，保留所选书籍和滚动位置。打开侧栏时标题下的短线在固定位置伸展，合上即停止，系统选择减少动态效果时直接显示终态。

2.0 将三个命令菜单与工作页导航排在一行，中间以短分隔线区分。菜单沿用系统弹出列表与禁用状态。折叠控件在标签左侧用向右、向下的箭头标记状态，打开菜单的箭头位于右侧。标题栏图钉带动作文字，最小化、最大化及关闭由 Windows 绘制。菜单分组与状态参考 [Fluent 2 菜单](https://fluent2.microsoft.design/components/web/react/core/menu/usage)，展开方向参考 [Apple 折叠控件](https://developer.apple.com/design/human-interface-guidelines/disclosure-controls)，系统窗口操作参考 [Windows 标题栏](https://learn.microsoft.com/en-us/windows/apps/develop/title-bar)。

更新于 2026-12-04。本页记录工作台的校对与输出流程、2.0 的配色和交互，以及历史版本的校对辅助。验证范围见[验证记录](../VALIDATION.md)。

## 2.0 工作区与校对流程

书单占用一侧时，正文按实际宽度排版。保存与写入留在可见页底，窄表优先给标题让出空间，较次要的可信信息可通过行提示读取。预览与识别工具按按钮实际宽度换行。夜间章标题用字重突出，选中行保留底色。夜间顶部命令菜单在各项均可用时使用深底，含禁用项时沿用系统菜单色，以适应 Tk 在 Windows 绘制禁用文字的方式。[Tk 的原生菜单绘制](https://raw.githubusercontent.com/tcltk/tk/core-8-6-branch/win/tkWinMenu.c)

普通窗口、最大化和全屏均默认采用内嵌书单。书单与当前工作页正文的上下边缘对齐，方便一边查看多书进度，一边校对眼前这本书或预览书签。内嵌时共用主窗口，顶栏的书单和设置入口始终留在原位。布局借鉴 Microsoft Fluent 2 的 inline drawer 交互，程序沿用 Tk 实现，无需引入 Fluent 组件库。[Fluent 2 Drawer 使用指南](https://fluent2.microsoft.design/components/web/react/core/drawer/usage)

「操作 → 优先贴靠窗外」供希望利用桌面空余位置的用户选择。普通窗口外侧可完整放下书单时，以主窗口可见外框为基准对齐顶边和底边。空间不足时采用同窗并排布局。停靠方向与窗外贴靠偏好分别记忆，默认方向为左侧。

### 已确认的设置与工作区分工（2026-11-28）

v2.2.0 以目录工作台作为主入口。对一本书的写入确认贴近校对结果，批量队列和识别设置按需打开，返回时保留目录位置。确认区采用短任务就地完成的做法，队列单独提供多书选择所需的空间。参考 [Apple 的 Sheets 指南](https://developer.apple.com/design/human-interface-guidelines/sheets) 和 [Fluent 2 的 Drawer 指南](https://fluent2.microsoft.design/components/web/react/core/drawer/usage)。

可以先配服务，再打开第一本书。服务地址、视觉模型、新书默认栏数及编号属于长期设置。本书可临时覆盖规则，旧草稿、手改标题和当前选择分别保留。API Key 默认仅在本次程序会话使用，主动勾选后由 Windows 凭据管理器保存，并提供忘记入口。

工作台按任务显示工具。空工作台突出打开文件与配置入口，载入目录后才展开条目编辑。选择 AI 复核后先明确裁图与目的服务，由用户决定发送；模型候选继续逐项采纳。两种布局已做示意比较，采用主窗口内按需设置页。

Apple 对通用设置与任务选项的区分，以及 VS Code 的用户级与工作区级设置，为“新书默认值／本书覆盖”提供了依据。PowerToys 的设置分组、小红书设计师的轻量组件案例用于组织字段；抖音参考作者公开介绍，B 站参考课程章节。未逐帧核验视频。[Apple 设置指南](https://developer.apple.com/design/human-interface-guidelines/settings) · [VS Code 设置](https://code.visualstudio.com/docs/configure/settings) · [Microsoft 的 PowerToys 文档](https://github.com/MicrosoftDocs/windows-dev-docs/blob/docs/hub/powertoys/general.md) · [小红书设计师案例](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese) · [抖音浮层设计介绍](https://www.douyin.com/video/7699199951179418907) · [B 站工具台与表单课程](https://www.bilibili.com/video/BV1U44y1x7ra/)

写入页按“文件队列 → 书签与目标页 → 写入清单”组织。批量写入前可逐本查明添加、替换和跳过的原因。校对页将“筛查疑点”和“原文对照”放到目录旁，框选和重新识别集中在预览工具中。目录栏数与标题编号继续常显，双页共用专注状态。

2.0 首版用杏色、暗玫瑰色、麦色区分校对页。现行三套配色见篇首。书册和缩进目录图形分别表示写入和校对，选中行有独立底色，章标题用粗体。每种主题首次使用时生成两张 216×74 的静态插图，切页和调整窗口宽度时复用。

用任务角色决定配色，标题文字置于纯色区域以保证阅读；同一组输入、提示和主动作使用一套随内容排布的入口组件。实屏以两页并排复核。参考 [Apple 颜色指南](https://developer.apple.com/design/human-interface-guidelines/color)、[小红书 B 端 UI Kit 作者案例](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese) 与 [Taste Skill](https://github.com/Leonxlnx/taste-skill) 的视觉审阅方法。图形和渐变由项目自行绘制。

候选面板紧邻原图，宽窗并排展示条目与字符差异，窄窗分两行展示，也可收起面板继续读原页。标题改变的字符、调整前后的层级和页码均可直接读出。多选仅决定本次采纳范围。未读出、受保护与匹配不唯一的条目分别显示处理依据。

**参考与取舍（2026-11-28）**

- 参考 Apple 与 Microsoft 的动效指南，让切页反馈短暂、可中断。对持续阅读的目录和 PDF 页面采用稳定布局。[Apple Motion](https://developer.apple.com/design/human-interface-guidelines/motion) · [Fluent Motion](https://fluent2.microsoft.design/motion)
- 参考 Carbon 数据表的批量操作分组，将当前选中、勾选写入和实际处理结果分别表达。对照小红书 B 端组件库设计师案例，减少同一工作区内工具和背景的视觉竞争。[Carbon Data Table](https://carbondesignsystem.com/components/data-table/usage/) · [设计师项目页](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese)
- 浏览了 B 站课程章节与抖音作者对不同打扰程度提示的介绍。普通筛查使用就地提示，显式外发前才展示裁图。这里采用的是公开章节及介绍所述原则，未逐帧查验视频。[B 站课程](https://www.bilibili.com/video/BV1U44y1x7ra/) · [抖音作者介绍](https://www.douyin.com/video/7699199951179418907)
- 查阅 Taste Skill 的视觉层级与实屏复核方法，以及 UI UX Pro Max 的对比度、焦点和反馈建议。两者均为 MIT、未归档。查询时分别为 122,314 和 155,115 星，所阅技能说明和检索脚本最近相关提交分别为 2026-11-07 和 2026-11-23。它们面向设计与代码生成，本程序只采用设计方法，继续使用本机 Tk 界面。实际审阅覆盖说明与相关文件，未安装或运行其工具。[Taste Skill](https://github.com/Leonxlnx/taste-skill) · [UI UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill)

<a name="paper-teal"></a>

## 三种外观的工作区与内容面

| 外观 | 窗口背景 | 目录及内容面 | 选中行 | 主按钮底色 / 文字 |
| --- | --- | --- | --- | --- |
| 日间 | `#F3F1EB` | `#FFFEFB` | `#DAEAE7` | `#204F50` / `#FFFFFF` |
| 夜间 | `#202529` | `#2B3236` | `#304E51` | `#91CBC2` / `#162927` |
| 护眼 | `#C9CCBE` | `#E5E3D9` | `#BED3CB` | `#345955` / `#FFFFFF` |

日间用冷灰表头衬托偏暖的内容面。夜间提亮正文与主按钮，同时让长列表维持石墨底色。护眼模式降低大面积底色的亮度与饱和度，输入区稍浅，PDF 保持原色。章节靠字重与底色建立层次，海青细线指示选择，勾号表示写入或确认，梅色错误提示同时给出可读原因。

把背景、悬停、选中、描边和文字分别定义，可以在三种外观中独立校准对比度。两个标签页沿用同一套颜色含义。[Radix 在 GitHub 上的色阶说明](https://github.com/radix-ui/website/blob/main/data/colors/docs/palette-composition/understanding-the-scale.mdx) · [Fluent 2 颜色规范](https://fluent2.microsoft.design/color) · [Apple 深色模式指南](https://developer.apple.com/cn/design/human-interface-guidelines/dark-mode) · [小红书设计师的暗色模式案例](https://hellofuxiao.com/project-2)

中文密集列表优先区分主次文字，主色集中用于当前选择和主要操作。公开的配色演示和排版案例用于取舍强调色与文字明暗。[抖音作者的配色演示说明](https://jingxuan.douyin.com/m/video/7602541414081170726) · [B 站中文界面排版案例](https://www.bilibili.com/opus/1006615522476818441)

<a name="review-viewport"></a>

## 本地试用 · 工具栏、校对与读页（2026-11-27）

用户选择三条流程全部优化，采用轻层次工具栏和细腻过渡。目录与 PDF 放在实色内容面上，页签指示线和来源轮廓只在切换时短暂变化，使用 Windows 关闭动画的设置时直接显示终态。滚动和缩放不加入惯性动画。原 PDF 用自身颜色渲染。

同页选择复用已显示页面，缩放保留指针或视口中心处的纸面位置。待确认筛选中只移除已完成且没有匹配子条目的行，低可信筛选仍显示已人工确认的低可信项。写入本数取自执行时采用的勾选集合。

设计参考了抖音的控件反馈、B 端筛选流程、小红书的操作一致性以及 Apple 的工具层和内容层分离。[抖音开放平台](https://partner.open-douyin.com/docs/resource/zh-CN/mini-app/design/design-specification/visual-specification/Common-Control) · [B 站设计案例](https://www.bilibili.com/opus/1041535054009860099) · [小红书易用指南](https://miniapp.xiaohongshu.com/doc/DC993962) · [Apple 设计讲解](https://developer.apple.com/videos/play/wwdc2025/219/)

WinUI Gallery 的局部动效和 SumatraPDF 的渲染队列用于对照设计与请求取消策略，代码在原有 Tk/ttk 和 PDF 工作线程内实现。[控件示例](https://github.com/microsoft/WinUI-Gallery/commit/12f5a44af8781ef2ce4a5c7d5d61b4d3600c4256) · [渲染队列](https://github.com/sumatrapdfreader/sumatrapdf/blob/c0b84002b975e772fef7041973fcc16c6e449609/src/shared/RenderCache.cpp#L844)

实屏用同一条目比较日间、夜间与护眼两页，另以 1000 × 720 和程序字号 125% 检查普通及专注模式。连续切页交由窗口事件循环绘制，指示线只更新变化的像素范围。长目录的撤销历史在内存中压缩，两项实测见[同机试用验证](../VALIDATION.md#review-viewport-validation)。

## 设计方向

v2.2.0 的单书流程为「选择 PDF → 生成或导入目录 → 校对 → 确认写入」。以下记录保留此前双工作页设计的布局与验证背景。

- 工作区、目录内容面和书页衬底分层配色。当前标签有下划线，选中项有整行底色，主要操作有实色按钮。次要操作与提示在三种主题中各自保持可读。
- 写入设置、范围和执行反馈集中在底部。目录工作台的查找、筛选和显示方式贴近目录，翻页和缩放贴近书页。界面提供三档字号。
- 两页共用外观选择，默认浅色；本地优化版在左上“视图 → 外观”统一日间/夜间/护眼，原设置文件保存light/dark/eye_care，schema仍为1。主题覆盖本程序控件、编辑区、预览背景及帮助窗口；PDF页面图片保留原像素，Windows文件选择和系统提示框由系统绘制。
- 切页共用当前窗口位置、大小和最大化状态，启动时统一最小1000×760；连续拖宽期间合并内部布局，停止变化约80毫秒后以最终尺寸排版，排版本身仍需额外时间。短暂保持旧内容布局是避免每像素重排的取舍。

- 原有交互优先：目录列表Enter仅确认用户选中的条目并定位下一待核对项，支持多选、撤销和草稿；搜索框Enter查找，编辑框Enter只提交编辑。无效目标页或空标题整批拒绝，外观整理不取消人工确认或自动写入PDF。

<a name="workspace-review-design"></a>

## v1.13.0 界面与连续校对改版（2026-11-24）

用户试用初稿后指出，两页的轮廓与旧版太相似。本轮沿实际阅读次序重新分区。写入页左侧集中选文件、筛选和处理队列，中间列出书签，右侧显示只读原页。设置、勾选数量、处理结果与写入放在底部。两个工作页以同一文档栏显示当前任务和书名，一级条目用较重字形，与正文等大小。原页采用独立衬底。日间使用墨青文档栏与浅灰纸面，夜间使用深青与石墨灰，护眼使用深灰绿与浅灰绿。标题、分区名和正文按系统字体派生，随三档字号缩放。

校对页在目录表上方右侧固定放置「目录栏数」和「标题编号」。专注模式和来源折叠时均可选择，左侧状态提示随可用宽度换行。首次成功载入目录后收起文件来源、页范围和识别按钮。左侧进度条显示全书确认数，查找结果数和下一待核对遵循当前筛选。右侧上沿用于翻页与定位，下沿用于缩放与识别。保存到原目录时显示目标路径，选择自定义时显示目录编辑框。

工作台的进度针对整份目录，下一待核对仍按当前可见范围定位。问题清单复用诊断及条目定位；查无匹配时的清除筛选复用原浏览上下文。暂存提示和保存原因各占自己的状态区。当当前书已有暂存且尚未载入目录时，提供清楚的恢复入口；恢复仍执行原 PDF 身份验证，确认状态及未完成输入随草稿恢复。保存被拦住后可继续在底部查看原因。

- 参考 Apple 的桌面阅读布局和工具栏分组、Microsoft 的 Windows 命令位置与状态规则，让目录导航贴近列表、翻页与缩放贴近预览，并沿用 Windows 原生菜单。 [Apple「预览」](https://support.apple.com/guide/preview/view-pdfs-and-images-prvw11470/mac) · [Microsoft 命令规范](https://learn.microsoft.com/en-us/windows/apps/design/basics/commanding-basics)
- 从《Refactoring UI》和 Taste Skill 借鉴以内容组织边界、留白和文字权重的设计方法。评审方式参考 Impeccable 和 Design Architect，优先核对真实画面、重要任务和既有约束。 [Refactoring UI](https://www.refactoringui.com/) · [Taste Skill](https://github.com/Leonxlnx/taste-skill) · [Impeccable](https://github.com/pbakaus/impeccable) · [Design Architect](https://github.com/directiveforge/directiveforge/blob/main/templates/skills/design/design-architect/SKILL.md)
- 参考抖音团队对控件和不同反馈方式的说明。书名或路径的补充信息用悬停提示，校对和暂存进度在区域内更新，保存受阻时持续显示原因；实际写入仍需原有确认。抖音视频可核对公开简介，此处依据也包括可直接阅读的组件文档。[抖音公开案例](https://www.douyin.com/video/7699199951179418907) · [Semi Design 工具提示](https://semi.design/zh-CN/show/tooltip) · [Semi Design 确认反馈](https://semi.design/zh-CN/feedback/popconfirm)
- 参考 Ruoxi Wang 公开的小红书 B 端 UI Kit 案例中按内容自动分配空间、同类控件统一处理的做法。两页共用文档栏，进度用计数和细条一起表达。阅读区的分栏参考 Apple 的列表与详情关系。[设计师的项目记录](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese) · [Apple 分栏指南](https://developer.apple.com/design/human-interface-guidelines/split-views)

上述来源用于设计和验收，代码由本项目既有 Tk/Ttk 控件和回调承接。使用步骤见[操作说明](USAGE.md#workspace-review-usage)。对比度检查与 Windows 实窗验收分开记录。

### 三种外观的阅读与定位（2026-11-24，本地第三稿）

上一稿护眼实屏中，目录正文和纸面的配色已经有 9.92∶1，原页空白区的提示只有 4.46∶1。字号较小时，表头、章节、正文都挤在相近的灰绿底色上，阅读仍然费力。三种主题分别配色；写入、校对、专注模式、详细表格和目录树共用相同的文字层级。

| 主题 | 目录正文与纸面 | 空白预览提示与衬底 | 选中行文字与底色 |
| --- | --- | --- | --- |
| 日间 | 16.22 → 16.40 | 4.90 → 7.51 | 6.45 → 9.19 |
| 夜间 | 10.98 → 12.45 | 9.20 → 11.36 | 6.70 → 7.51 |
| 护眼 | 9.92 → 13.49 | 4.46 → 7.77 | 7.82 → 10.28 |

表中为前后两稿配色按 sRGB 相对亮度计算的比值。正文、提示、待核对项与选择态以 7∶1 为设计目标。日间用白色内容面与墨蓝选择态；夜间用石墨内容面、浅色文字、亮蓝焦点边和深蓝勾选底；护眼以深墨绿文字配灰绿工作区，目录纸面和输入区逐级提亮。各主题以字重和整行底纹标出一级条目，普通条目留出行间距。Windows 上优先选本机的微软雅黑 UI，保留系统回退，行高随实际字体和三档字号调整。原生菜单沿用系统菜单色，PDF 页面沿用原始渲染。

| 实际读到的材料 | 采用的设计与操作 |
| --- | --- |
| [Microsoft Fluent UI 的文字颜色定义](https://github.com/microsoft/fluentui/blob/master/packages/theme/src/types/ISemanticTextColors.ts) 与 [Fluent 2 排版](https://fluent2.microsoft.design/typography) | 分开设计正文、次要、禁用与按钮文字。夜间把勾号底色和焦点轮廓拆开，让白勾和外边缘同时可见。 |
| [Ant Design 表格源码](https://github.com/ant-design/ant-design/blob/master/components/table/style/index.ts) 与[数据展示指南](https://ant.design/docs/spec/data-display-cn) | 表头、章行和选择行各有底色。缺目录和失败沿用明确文字，分别配待处理色和错误色；文件列表优先把伸缩宽度留给书名。 |
| [IBM Carbon 表格](https://carbondesignsystem.com/components/data-table/usage/) 与[抖音后台表格案例](https://www.douyin.com/video/7648662581969071707) | 搜索和状态筛选紧贴所作用的列表。查找框有可见的「标题」，筛选生效时提供就地清除。抖音采用[聚合页可读的公开视频文稿](https://www.douyin.com/shipin/7276650967637100579)中关于订单表搜索、筛选和状态的段落。 |
| [小红书聚光报表手册](https://ad.xiaohongshu.com/next_help/docs/eae1a1c3fbf7b7390e7aa5657161638a)、[小红书无障碍实践](https://developer.android.com/stories/apps/xiaohongshu)与[设计师的 B 端 UI Kit](https://www.ruoxiwang.net/ui-kit-xiaohongshu-chinese) | 把局部结果放回所属区域，筛选有匹配或无匹配都能退出。书名框、目录查找框用同一个 Esc 操作；表格加底纹后仍用文字明确确认与失败状态。 |
| [SumatraPDF 导航快捷键](https://www.sumatrapdfreader.org/docs/Keyboard-shortcuts) | 借鉴浏览后返回阅读位置的操作。在已有「定位」菜单加入「回到所选目标页」，由当前选中条目确定页码。写入页的原页栏标出对应书签，悬停可读完整长标题。 |
| [WCAG 增强文字对比度](https://www.w3.org/WAI/WCAG22/Understanding/contrast-enhanced.html)与[非文字对比度](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html) | 分别检查文字和控件边缘。验收还须看真实 Windows 字形、焦点、滚动和缩放时的显示。 |

第三稿的实屏和操作回归进展见[验证记录](../VALIDATION.md#workspace-review-validation)。

### 第四稿 · 控件与纸面

两页的文档栏改用接近工作区的底色，让长书名、目录和原页先进入视线。日间用暖白和灰蓝，夜间用石墨灰和柔和的鼠尾草绿，护眼用略深的灰橄榄工作区，目录面和输入区逐级提亮。外观应用到完整与专注布局、表格与树形显示及弹出的帮助窗口。PDF 原页一直按原色渲染。

| 三主题设计色对比度 | 目录正文 / 内容面 | 预览提示 / 衬底 | 选中文字 / 行底 |
| --- | ---: | ---: | ---: |
| 日间 | 15.01∶1 | 7.56∶1 | 8.84∶1 |
| 夜间 | 12.37∶1 | 10.66∶1 | 8.04∶1 |
| 护眼 | 11.21∶1 | 7.19∶1 | 9.14∶1 |

按钮和输入框使用小圆角，正常、悬停、键盘聚焦和按下各有对应的绘制状态。只读下拉框与菜单按钮使用相同形状的箭头，输入错误仍保留错误色边缘。两页的缩放放在一个连续的小工具组内，依次为缩小、当前比例、放大。比例按钮沿用各页原有的重置操作；全书校对进度使用细线并配确认数。

- GitHub 上的两套桌面主题提供了同一个 Tk 控件按状态更换外观的实现例子。本项目自行绘制小尺寸控件，沿用 Tk 的按钮、下拉、滚动条和输入行为。主操作和次要操作的区分参考 Fluent。[Sun Valley 主题源文件](https://github.com/rdbende/Sun-Valley-ttk-theme/blob/main/sv_ttk/theme/light.tcl) · [Azure 主题源文件](https://github.com/rdbende/Azure-ttk-theme/blob/main/theme/light.tcl) · [Fluent 按钮指南](https://fluent2.microsoft.design/components/web/react/core/button/usage)
- 小红书开放平台的设计指南分别讲操作反馈、层级和一致性。两页在同一位置表达缩放顺序，选中用下划线或行底色，悬停与键盘聚焦分别反馈。[清晰](https://miniapp.xiaohongshu.com/doc/DC772457) · [易用](https://miniapp.xiaohongshu.com/doc/DC993962) · [一致](https://miniapp.xiaohongshu.com/doc/DC357043)
- 抖音教程公开页里，Natt 的可读文稿用一个开关的两种状态讲解交互，相关条目还展示了按钮状态组件。本项目据此逐项处理可点击、已选择与键盘焦点。此处参考范围为公开文稿及作品介绍。[抖音公开文稿和作品列表](https://www.douyin.com/shipin/7294191145331148839)

### 第五稿 · 工作页和操作反馈

2026-11-24 查阅时，Apple 的正式版本列表标示 iOS 27.2.1。此次借鉴的是 Apple 持续维护的交互指南，其中的分组、即时响应和减弱动态都适合桌面校对。[Apple 版本列表](https://support.apple.com/en-us/100100) · [分段控件](https://developer.apple.com/design/human-interface-guidelines/segmented-controls) · [工具栏](https://developer.apple.com/design/human-interface-guidelines/toolbars) · [动效](https://developer.apple.com/design/human-interface-guidelines/motion)

- 两个工作页构成一组互斥选择，当前页同时显示圆角选中面和短线。页内标签使用较轻的底线。翻页与缩放按作用分组，控制位置及鼠标、键盘命中区域固定。下拉箭头响应原生弹出状态，按钮文字在按下时移动一个像素。
- 工具区用实色表面和细边线与原页分层。长时间阅读时，书页周围有稳定的衬底。列表与原页可以完整显示时隐去滚动滑块，出现溢出时恢复滚动提示。[Apple 材质指南](https://developer.apple.com/design/human-interface-guidelines/materials)
- 已确认数立即刷新。用户在同一本书上改变确认数时，进度线可用约 120 毫秒过渡，连续操作会接续最新进度。离开工作页即结束过渡。关闭 Windows「动画效果」时直接呈现最终进度。[Windows 动画参数](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-systemparametersinfow)
- Windows 上的 Tk 按图块平铺控件底图。使用宽实色中心并单独保留圆角，减轻大面积重绘。主题资源按使用建立并在本次会话内复用。[Tk 图像元素绘制实现](https://github.com/tcltk/tk/blob/core-8-6-branch/generic/ttk/ttkImage.c)

<a name="balanced-review-design"></a>

## 均衡清爽与校对辅助（2026-10-24，v1.12.0）

采用已确认的“均衡清爽”：目录与PDF预览兼顾，常用操作位置稳定，低频新增能力放入现有局部菜单或按需打开的非模态窗口。顶部继续只有编辑、视图、帮助；共享专注/置顶、分栏记忆、三主题和快捷键配置保持。默认界面不常驻问题清单、详情、标题批量和候选对照等大面板，不用弹窗报告每次成功。

### 字号、反馈和连续浏览

“视图 → 界面字号”的100/110/125%按首次记录的Tk命名字体基线调整，保持字体家族，不叠加缩放误差；ttk间距、行高和勾号跟随。它与系统DPI、PDF图像缩放独立，不主动修改窗口几何。日志和F1使用共享命名字体；保留Windows原生菜单的系统颜色及真实禁用状态，避免夜间文字叠影。

三主题提供清楚的正文、辅助、待核对、选中、焦点、悬停及错误状态；字段错误有文字说明，不能只靠颜色。说明和设置窗口先预留关闭/应用底栏，再让中间内容滚动。F1检索只改变帮助内的命中标记和快捷表显示；帮助内Ctrl+F不接管工作台查找，不新增全局键位。

目录刷新用稳定条目标识关联折叠、选择和视口，避免行号改变后把旧状态套到另一项；筛选临时展开祖先，退出恢复浏览。确认优先局部行更新，保留多选、下一待核对及80步撤销。“问题清单”和“下一问题”按明确原因定位；页码映射影响预览只读，真正应用仍执行原重核规则。诊断提示可能缺项，不生成原文不存在的目录。

### 对照与批量处理

“定位 → 同时对照原目录行”在开启后显示原行裁图。裁图采用识别时的归一化坐标，支持旋转页面，并限制输出像素数。来源视口随窗口高度在 40 至 80 px 间调整，高出的内容可用滚轮或滚动条查看。关闭对照会释放裁图，目标页保留自己的缩放比例和确认状态。

“目录操作 → 批量修改所选标题…”要求明确选择、预览和应用。只处理所选标题，文字替换不引入正则或自动符号改写；空标题、草稿变化或任务忙碌时拒绝应用。改变项撤销确认状态，整次修改对应一次撤销；范围外条目的全部字段保持。

主列表增加紧凑书名输入与状态筛选，处理详情放在状态双击和右键中。筛选不改变配对、顺序或勾选；全勾仍包含隐藏项，Ctrl+A明确清除筛选再选中全列表，原工作台Ctrl+A仍选匹配目录项。隐藏勾选数量出现在总数和写入确认中。只读详情分开记录预览与写入结果，完整保留错误、实际备份与清理提示；它不扫描或修改用户文件。

小窗口展开映射时，左侧编辑辅助区按需滚动，为目录表保留浏览行；Tab定位被遮住字段自动滚入可见区域，原菜单与快捷键保持。

### 局部候选与可测性能

“识别工具”中的当前页/区域重识别和强制本地OCR只生成对照候选，默认不选择替换。未识别旧项、范围外、未采纳项保持；歧义不能强配。已确认及手工修改项受保护，只有明确允许所选受保护项才替换。候选与PDF/草稿状态绑定，过期时重新识别；单页解析结合完整章节上下文与原映射，实际接受的子集按最终完整上下文补号，其他字段保持，整次可撤销且变化项仍待人工确认。

2026-10-24的C10实屏暴露了“保留编辑”和“展示候选”的混淆：仅因两次 source_titles 相同，旧逻辑便把后来手工修改的显示标题写入新候选，掩盖了真实OCR差异。修复后仅为仍等于原自动格式的旧标题保持等价格式，手工标题不回填候选；真实候选继续呈现，受保护项是否允许采纳仍由用户明确选择，采纳后重新确认并保留一次撤销。保护机制不能通过抹掉比较差异来实现。

r3冻结试用的9条合成草稿已验证默认拒绝、明确采纳1项及一次撤销；独立读取隔离草稿，核对其余8项和撤销后的完整编辑状态。r2中已实屏查看的三主题、100%/125%字号、F1和辅助区操作，其对应UI源码与r3相同，但不能推定r3未操作的场景已实测。110%字号、150px溢出来源滚动仍只有36组合真实Tk离屏/源码证据；真实跨屏DPI与全书OCR未穷举。

识别、目标页预览及来源裁图共享64 MiB会话数据缓存预算；PDF身份、页码、区域、布局或渲染参数参与对应缓存键。缓存不保存用户编辑草稿，不持有打开的PDF，超预算逐出，文档变化失效，主程序关闭释放；64 MiB不表示程序或OCR模型总内存上限。继续串行访问PDF和保留80步撤销；“最近识别与缓存诊断…”在草稿/设置内按需查看，不占常驻空间。

PDF预览的可见区域裁剪渲染本轮仅作测量评估：默认缩放收益较小，高倍有收益，但需要额外验证滚动、框选与高亮坐标；本轮保留有界整页渲染与共享缓存。源码检查、合成样本、冻结构建、实屏操作、系统DPI和真实全书OCR分别报告；具体前后耗时及范围见[验证记录](../VALIDATION.md)，不宣称所有DPI实屏或通用识别准确率已通过。

沿用下文既有Microsoft命令/布局/可访问性及Sun Valley/ttkbootstrap的视觉方法参考；实现仍为项目Tk/ttk代码，无新增外部代码、组件依赖、模型下载或框架迁移。具体菜单步骤见[使用说明](USAGE.md#balanced-review-usage)，完整更新见[本版记录](../CHANGELOG.md#v1-12-0)。当前稳定下载为v1.12.0，历史附件保持；下方早期设计条目保留当时的背景。

<a name="compact-menus-design"></a>

## 菜单与页头精简（2026-10-22，开发记录，纳入v1.11.0）

按用户确认的 A＋B 方案，顶部保留三个菜单：“编辑”只显示当前页适用的选择、移除或目录编辑操作；“视图”只有外观、共享专注和恢复本页默认布局；“帮助”只有 F1 说明与快捷键及“版本与更新…”。文件浏览、草稿、目录校对、展开折叠、页码定位和切页由页面内控件、局部菜单与原快捷键承接，保持焦点、选择、忙碌和有效性检查。

移除主界面重复的项目名与生成目录、更新按钮整行，内容从来源标签和输入区开始；程序名仍在窗口标题中，工作台由相邻标签进入，更新入口位于共用帮助菜单。保留原三主题、字号、分栏及窗口几何行为，不增加侧栏、“更多”总菜单或新弹窗。菜单精简是入口去重，不改变写入、备份、OCR、JSON、配置或更新事务。

本轮没有新增外部借鉴、代码或依赖，沿用项目现有控件和已采纳的命令组织方法。源码、包内检查与真实界面的实际验证仍分别记录，见[验证记录](../VALIDATION.md)。

<a name="keyboard-shortcuts-design"></a>

## 快捷键设置集中在 F1（2026-10-22，开发记录，纳入v1.11.0）

添加及上下移动复用原目录操作，默认 Ctrl+N、Alt+↑/↓ 仅绑定到目录列表，菜单同时显示键位；照顾无 Insert 键的98键等键盘，新增操作无需 Fn 组合。F1 快捷键表兼作常用工作台命令的设置入口，选中可修改项后录入组合并保存，提供恢复所选和全部默认值；不新增顶部菜单或主界面常驻设置按钮。

可修改范围限定为15项工作台命令，保留文字编辑、窗口系统组合及鼠标手势。冲突或保留键位在保存前拒绝；更换触发键不能改变命令原有的焦点、选择、忙碌、有效性、撤销及校对规则。键位使用原设置文件的 `editor_shortcuts` 可选字段，schema 仍为1，菜单与帮助以当前配置显示。三主题、共享专注、置顶和布局继续沿用原实现。

本轮没有新增外部借鉴、代码或依赖。键盘录入、冲突拒绝、保存/恢复、旧设置兼容与原快捷操作需按实际实现分别验证，结果见[验证记录](../VALIDATION.md)，不把操作说明当作已执行的验收。

帮助布局先为修改、恢复及关闭栏预留空间，再填充标签内容，避免长详情将底部操作挤出；默认窗口尺寸保持。两尺寸、三主题的几何回归和实际冻结长详情/关闭检查分别记录；冻结自定义组合录入/应用尚未验收，不用宿主代码检查替代。F1查看说明不写用户资料，用户应用或恢复键位时才更新对应设置。

<a name="app-icon-design"></a>

## 图标 A 精修（2026-10-22，纳入v1.10.0）

用户从三款候选中选择 A，并要求继续美化。沿用蓝色文档、白色 V 形书签和右上折角，减少装饰，调整轮廓、留白及书签边距；透明背景不随日间、夜间或护眼主题改色，保持应用身份一致。

资源由本次调用的内置 ImageGen 生成与精修，没有复制第三方图标或引入新的组件库、字体、运行依赖。`assets/PDF_Bookmarks.png` 是光栅母版，不是 SVG 或其他矢量源；`assets/PDF_Bookmarks.ico` 从母版生成16至256像素的九档 Windows 图标。两者用途为应用标识，不能替代勾选、置顶等操作控件的状态反馈。生成提示词保存在本次本地交付目录 `PDF_Bookmarks_图标A精修_20261022` 的 `icon_prompts.md`，原始候选也随本地记录保留，不混入用户 PDF 或程序设置。

窗口图标及 Windows 单文件/便携 GUI 使用同一资源，保持已有标题、入口与命名。资源检查、冻结程序实际显示及尚未覆盖的 Windows 显示条件分别记入[验证记录](../VALIDATION.md)；资源存在或构建成功不能代替实屏检查，Windows 图标缓存与固定快捷方式也可能延迟显示。

<a name="help-menus-design"></a>

### 帮助与键盘导航的收纳（2026-10-22）

F1由用户主动打开非模态说明，不在主面板增设按钮、不抢占数据处理流程。两标签分别放操作说明和按作用区域整理的快捷键表；窄窗口中选中条目可阅读换行详情，保留原字号。帮助按owner复用，Esc或关窗释放；主题跟随现有刷新，外部独立宿主的主题不被重设。版本与更新功能保留，F1本身不联网或写文件。

v1.10.0 当时按文件/编辑/视图/帮助四个顶层菜单收纳命令；其后按用户确认改为上文的三个菜单，目录校对留在页面原入口。菜单动作复用既有方法，并按活动页/选择/忙碌状态禁用。Ctrl+Tab和反向组合仅导航工作页；针对程序内Notebook采用类绑定之前的局部绑定，先经过未完成编辑与busy校验，帮助窗口自己的标签不被接管。没有新增组件库、外部代码或运行依赖；沿用本页已注明的低干扰分级与命令组织方法。验证层次见[验证记录](../VALIDATION.md)。

<a name="shared-focus-polish-design"></a>

## 共享专注与界面精简（2026-10-21，开发阶段记录，纳入v1.10.0）

视图菜单的专注是整个双标签窗口的一份状态；两个页面共用BooleanVar，显隐不提交用户输入、不改变目录/历史/预览或窗口几何，新建/重开工作台继承。旧双页偏好通过统一focus_mode兼容读取，不建立第二套专注逻辑。独立Toplevel仍保留可恢复菜单。

工具按任务分组对齐，减少外层装饰边框，使用主要/辅助按钮和小标题形成层次；预览页码/翻页、缩放与识别工具清楚组织，比例显示去重。书名与可编辑真实路径分开，辅助操作保留完整路径；空态提示只在无内容时出现，选择/勾选/确认的语义保持。布局恢复只影响pane/column记忆，不能重置业务数据或设置。

来源与采用内容：[Microsoft布局间距](https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics)用于一致留白/分组，[命令设计](https://learn.microsoft.com/en-us/windows/apps/design/basics/commanding-basics)用于主要操作与菜单组织；[Sun Valley ttk theme](https://github.com/rdbende/Sun-Valley-ttk-theme)与[ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap)用于参考轻量控件轮廓、主次视觉状态和扁平层次。实现为本项目原有Tk/ttk代码，不复制库实现、不安装依赖、不替换树表/菜单/勾号或三主题。不采用CustomTkinter迁移路线；此次没有新增外部代码许可义务或资源打包要求。

新增快捷操作限制到活动工作台及适用焦点，F2复用原标题编辑，Ctrl+F/Ctrl+L只改变焦点；原快捷键和保存/确认保护保留。三主题、最小窗口、布局恢复、未完成输入、busy、关闭回调等需与原回归一起验证；真实冻结界面与源码/包内证据分别记录。

<a name="focus-menu-design"></a>

## 专注入口集中（2026-10-21，开发阶段记录，纳入v1.10.0）

两页专注模式只保留左上视图菜单入口；当时按活动页更新勾选和分别记忆；后续按用户要求改为上文的全局共享状态，v1.10.0以共享状态为准。移除重复页面复选框，独立Toplevel提供自己的视图菜单，恢复辅助区不再依赖已移除控件的pack锚点。默认值、数据处理及原控件保留。

方法参考[Microsoft命令设计](https://learn.microsoft.com/en-us/windows/apps/design/basics/commanding-basics)与[布局间距](https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics)，只采用集中低频视图命令、减少重复入口的原则。另只读比较[Sun Valley ttk theme](https://github.com/rdbende/Sun-Valley-ttk-theme)、[ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap)、[CustomTkinter](https://github.com/TomSchimansky/CustomTkinter)，用于后续方案讨论；没有复制库代码、引入依赖、变更三主题或迁移框架。

<a name="focus-layout-design"></a>

## 首批界面升级（2026-10-21，开发阶段记录，纳入v1.10.0）

在原两页与菜单上增量加入专注布局、手动分栏/列宽记忆和局部右键。专注是原控件的可逆显示状态，不是第二套业务界面；常显退出入口，默认完整，不在选中行时自动反复展开/收起。操作位置稳定，切换不改窗口几何、数据、未完成输入或撤销/草稿。高级设置仍可找到。本段是首批实现记录；后续共享专注覆盖分别保存状态，v1.10.0以共享状态为准。

右键与原按钮调用同一方法；已选行保留多选，未选行须先通过现有编辑校验。菜单键只绑定列表，不截获输入框；忙碌、无目录或无选择时按真实上下文禁用。原生菜单保留Windows系统色与真disabled状态，不为外观重新实现菜单框架。

布局记忆只记录用户改变的分隔条和表头分隔线，自动stretch不回写；首次默认0/空映射保持原布局。恢复使用当前尺寸与相对比例，忽略隐藏页，关闭取消自有回调。字体/字号/三主题色值与勾号算法不动，统一单层边界和Tab留白；不采用装饰动画或额外侧边栏。

设计方法沿用已采用的[Microsoft导航原则](https://learn.microsoft.com/en-us/windows/apps/design/basics/navigation-basics)：减少常驻低频入口，保持常用目的地明确；并沿用[可访问性设计](https://learn.microsoft.com/en-us/windows/apps/design/accessibility/designing-inclusive-software)的标准控件、系统字体和焦点可见要求。实际实现是本项目Tk/ttk代码，无第三方代码复制、新依赖、安装或框架迁移。

<a name="本地简化与提示分级2026-10-21未发布"></a>

## 本地简化与提示分级（v1.9.0，2026-10-21）

主界面保留输入、预览、写入和生成目录入口，将详细写入选项收起，同时始终显示策略/备份/清理摘要。工作台保留高频操作，低频操作进入四个有文字标签的菜单；不是移除功能，也不改变用户选择。目录列表增加 Delete 与目录树 + / -，输入框键盘语义和原 Enter、数字改层级、鼠标拖动、撤销及草稿保留。

本轮按用户提出的 tooltip、toast、alert、popconfirm、modal 分级要求取舍，复用 Tk/ttk，不增加新依赖或通用弹窗框架：

| 需要 | 本程序采用方式 |
| --- | --- |
| 不熟悉的低频菜单或快捷操作 | 少量延迟出现的悬停/焦点提示，不抢焦点，离开/点击/隐藏/关闭即消失。 |
| 删除、暂存或写入完成 | 界面内状态摘要；写入完整说明保留在处理记录，减少重复成功弹窗。 |
| 需要用户解决的问题 | 保留原就地校验提示，以及实际失败/警告消息；不把错误仅放在会自动消失的提示里。 |
| 多项删除 | 默认简短确认，可由用户关闭；可撤销、取消不删除。 |
| 写入 PDF、覆盖文件、未保存资料或安装更新 | 保留原需要决定的确认及任务互锁，不能因简化跳过保护。 |

具体实现依据是本项目原流程和用户明确要求。未恢复到的外部聊天解说、未读取的视频或未核实的第三方设计，不当作已采用来源。主界面设置展开状态仅作用于本次窗口，删除询问选择使用原设置文件并兼容 schema 1。

<a name="全局入口与选择语义2026-10-21未发布"></a>

## 全局入口与选择语义（v1.9.0，2026-10-21）

按用户示例采用左上文字菜单，集中全局外观、低频文件和上下文编辑入口；高频按钮保留，菜单操作尊重当前列表焦点，输入框保持原文字快捷键。日间、夜间和暖色护眼共用同一偏好；不是改变PDF像素或医学效果承诺。

目录选择只影响当前筛选匹配行；灰色上下文祖先不自动加入全选，避免删除用户未筛出的条目。清除选择后，树加减号递归所有显示层级；选中时保留原节点操作。主处理列表把高亮选择和写入勾号明确分开，移除只改变会话列表，不删磁盘文件；保留原写入确认和后续安全检查。

主预览补上与工作台一致的滚轮/缩放习惯，限定在图像区域，不全局绑定。请求防抖、排队取消和token拒绝旧结果复用原线程结构。本次没有新增外部借鉴、依赖或框架；用户截图只作为菜单位置示例。

## 实际借鉴来源

<a name="菜单清晰度与悬停反馈修复2026-10-21本地未发布"></a>

### 菜单清晰度与悬停反馈修复（v1.9.0，2026-10-21）

Windows Tk 8.6.12 在非XP主题平台对禁用文字及快捷键绘制系统白色偏移高光；暗色菜单使双层文字明显。本地菜单修复版对原生菜单使用系统菜单色，保持真实disabled、原生命令和键盘语义，不伪造为可用项，不更换运行框架。其余控件、Combobox弹层和PDF周边仍跟随日间/夜间/护眼主题；PDF像素保持。

置顶附属按钮同步使用NOOWNERZORDER，且忽略经根窗口传播的子控件FocusIn，保留真正根激活和变量变更同步，以减少下拉期间的窗口重排。按钮/菜单按钮/下拉框增加悬停和焦点边框反馈，不改尺寸或再绑重复post。护眼改为更深的米绿分层底色，并检验辅助文字可读性。

首帧菜单透出在修后也可能出现，稳定后消失，不能仅据这一现象断言置顶遮挡；Windows淡入动画不在本程序修改范围。实际稳定画面、重复点击与置顶取消分别验证，不能用主题参数读取代替鼠标检查。

| 核对来源 | 实际采用内容 |
| --- | --- |
| [Tk 8.6.12 Windows菜单绘制](https://raw.githubusercontent.com/tcltk/tk/core-8-6-12/win/tkWinMenu.c) | 核对DrawMenuEntryLabel及DrawMenuEntryAccelerator禁用高光；按系统菜单色改善可读性，无代码复制。 |
| [Microsoft SetWindowPos](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowpos) | 核对SWP_NOOWNERZORDER语义，保持owner层次和原按钮晋降，不改变系统设置。 |
| [Tk 8.6.12 控件状态](https://raw.githubusercontent.com/tcltk/tk/core-8-6-12/generic/ttk/ttkWidget.c) | 核对Combobox进入/离开时使用原生hover状态，直接设置样式映射，不增加重复鼠标绑定。 |

本轮没有下载、安装或新增依赖；原有其他来源继续保留。

这里只借鉴设计方法，主题与布局代码由本项目自行实现，未复制第三方实现、安装新技能或增加运行依赖。现有GNU AGPL v3及第三方许可文件继续保留。参考文本不覆盖用户要求、当前项目接口和数据保护约定。

| 来源与固定版本 | 实际阅读范围与许可核验 | 本次采用 |
| --- | --- | --- |
| [UI UX Pro Max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/tree/56ea9cf174ed86786187daa9de0e6247cb0747e4) | README相关章节、[完整SKILL.md](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/56ea9cf174ed86786187daa9de0e6247cb0747e4/.claude/skills/ui-ux-pro-max/SKILL.md)、[MIT许可](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/56ea9cf174ed86786187daa9de0e6247cb0747e4/LICENSE) | 可访问性优先；统一语义颜色；紧凑布局保持文字完整、焦点与结果稳定。 |
| [Anthropic frontend-design](https://github.com/anthropics/skills/tree/dbd4588f9e1033efb41dad4bef2f7947c8993d44/skills/frontend-design) | [完整SKILL.md](https://github.com/anthropics/skills/blob/dbd4588f9e1033efb41dad4bef2f7947c8993d44/skills/frontend-design/SKILL.md)、[该技能Apache-2.0许可](https://github.com/anthropics/skills/blob/dbd4588f9e1033efb41dad4bef2f7947c8993d44/skills/frontend-design/LICENSE.txt) | 围绕PDF校对任务建立层级；减少装饰；动作名称直观，并用实际窗口复查。 |
| Microsoft Windows设计 | [布局与间距](https://learn.microsoft.com/en-us/windows/apps/design/basics/content-basics)、[Windows 11字体](https://learn.microsoft.com/en-us/windows/apps/design/signature-experiences/typography)、[设计原则](https://learn.microsoft.com/en-us/windows/apps/design/design-principles) | 清楚的分组、留白和左对齐；保留熟悉的系统字体、窗口与键盘习惯。 |
| Microsoft官方检查方法 | [可访问性清单](https://learn.microsoft.com/en-us/windows/apps/design/accessibility/accessibility-checklist)、[文字对比度](https://learn.microsoft.com/en-us/windows/apps/design/accessibility/accessible-text-requirements)、[测试方法](https://learn.microsoft.com/en-us/windows/apps/design/accessibility/accessibility-testing) | 检查主要文字、提示、选中和禁用状态；状态仍有文字说明，不能只靠颜色；自动回归与实际窗口检查结合。 |

skills.sh排行榜只作为发现入口，动态排名不是适用性或安全保证。“interaction design”“ui checker”并未唯一指定某个仓库，这里采用上表明确来源的交互与检查方法。未阅读上述仓库的全部脚本、数据和引用文件，不将这次参考阅读称为完整代码或安全审计。没有安装或运行Accessibility Insights、AccChecker或其他新检查工具。

未采用网页Hero、网页动画、玻璃特效、在线字体、React/Tailwind或框架迁移。Windows风格主要体现在配色、层次和操作一致性，当前仍使用项目已有Tk/ttk。

## 交付检查

必要检查包括：日间、夜间及护眼的主要文字、提示、待核对与选中项对比度；已打开和后创建的下拉菜单；最小1000×760共享窗口和原独立工作台1000×720的控件可见性；切页/缩放/拖动与关闭；草稿、预览、识别、JSON/CLI、更新与PDF写入回归。Windows标题栏、原生菜单栏和系统文件选择区域可能由系统外观绘制，不保证与Tk主题完全一致。实际通过、失败、跳过与未验证范围以[验证记录](../VALIDATION.md)为准，不能用设计清单代替执行结果。

## 共用置顶的增量设计（v1.8.1，2026-10-19）

只将两个内容区置顶开关合并到窗口级入口。两个标签使用同一BooleanVar，启动以旧主窗口topmost为准；保留旧配置字段和独立工作台默认接口，不改变其他默认选项及业务处理。

保留系统标题栏，不接管系统边框或窗口过程。使用现有Tk/ttk和Python标准库ctypes，让一个无独立任务栏/Alt+Tab入口、不激活的附属按钮依照系统报告的最小化按钮位置显示在其左侧。坐标来自当前窗口而非固定屏幕偏移；支持程序化移动、缩放、最大化和恢复检查，未验证的跨显示器DPI条件另行注明。主窗口被模态窗口禁用时拒绝置顶，关闭时释放自有回调。只有初始化不可用时才采用标签栏右侧单一入口，不复制到两个页面。

本次新增参考如下，仅核对接口和框架行为，没有复制第三方实现、安装技能或新增依赖；此前设计来源继续适用。

用户试用进一步暴露了置顶后的命中缺陷：Tk将主窗口置顶后，原生附属按钮仍在非置顶组，按钮被主窗口遮住，button.invoke检查无法发现。修正时显式用SetWindowPos同步按钮的TOPMOST/NOTOPMOST，保持不激活/不移动/不改尺寸；同一轮变量回调和激活处理结束后再合并同步，避免owner后执行的排列再次覆盖按钮，主窗口重新获得焦点时也同步。关闭取消待执行同步。按钮显示“置顶 / 取消置顶”。补验原生置顶组和按钮中心WindowFromPoint命中，并另行验证真实鼠标反复点击。本次修复沿用以下既有接口与来源，没有新增外部借鉴或依赖。

| 来源 | 实际采用内容 |
| --- | --- |
| Microsoft：[WM_GETTITLEBARINFOEX](https://learn.microsoft.com/en-us/windows/win32/menurc/wm-gettitlebarinfoex)、[TITLEBARINFOEX](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-titlebarinfoex) | 分配正确结构，读取最小化按钮的屏幕坐标，保留原生系统按钮。 |
| Microsoft：[窗口归属](https://learn.microsoft.com/en-us/windows/win32/winmsg/window-features#owned-windows)、[扩展样式](https://learn.microsoft.com/en-us/windows/win32/winmsg/extended-window-styles)、[SetWindowPos](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowpos) | 附属窗口跟随主窗口、TOOLWINDOW/NOACTIVATE、移动时不改变激活和排列层次。 |
| [Tk 8.6.12 Windows窗口管理源码](https://github.com/tcltk/tk/blob/core-8-6-12/win/tkWinWm.c) | 只核对UpdateWrapper/TkpWmSetState相关行为：隐藏窗口首次映射才创建原生外层，override-redirect配合transient会成为裁剪子窗口。自有实现以不可见初始化取得真实外层并设置原生owner，不改Tk或复制其代码。 |
