# 架构设计

> 当前架构见本文开头、ADR 0021 与后续语义调整 ADR 0022；M0–M12 的历史机制保留在后文。M13–M15 实施和未完成验收见 `docs/roadmap.md`。

## 目标（2026-11-17 调整）

以个人维护的信源、稍后阅读清单和知识库组织学习。阅读主要发生在原站、ChatGPT 等外部环境；本系统负责主动收集材料、记录学习结果，以及让 AI 增量维护可追溯、可编辑的知识网络。订阅过滤和时间预算推荐保留为辅助能力，不是主流程门槛。

## 数据流

```mermaid
flowchart LR
    S[主动关注主页<br/>RSS · 列表 · sitemap · 手动浏览] --> P[预览并逐篇选择]
    P --> A[统一添加材料]
    U[主动输入<br/>URL · 网站引用 · PDF · 论文名 · 文本] --> A
    A --> M[材料存档<br/>身份 · 原文 · 来源 · 完整性]
    M --> R[个人稍后清单<br/>外部阅读与讨论]
    R --> E[登记阅读<br/>学习笔记 · 讨论引用]
    E --> Q[已读待整理<br/>个人笔记可另存]
    Q -->|用户选一份或一批并确认| K[AI 增量整理<br/>Markdown 页面 · 依据 · 人工关联约束]
    K --> V[正式知识库<br/>网页图谱 · 页面 · 反向链接]
    S --> D[可选订阅过滤与推荐]
    D --> M
```

## 核心边界

- **材料库**：PDF、URL、论文名检索结果、文本和订阅内容最终进入同一个材料接口；身份、去重、原文、来源和正文完整性不依赖信源配置、推荐评分或每日预算。输入来源不是材料身份，同一论文可从多个入口补全。
- **阅读与机器处理分离**：未读 / 阅读中 / 已读是用户阅读状态；提取、分析、编入 wiki 是处理状态；推荐状态属于可选推荐流程。三者独立，不把机器生成页面等同于用户已读或掌握。
- **材料生命周期（ADR 0027、0028）**：schema v14追加material_lifecycle，隐藏仅影响材料默认列表；回收/恢复保留原件、身份、阅读事实、来源、清单意图和笔记。回收项不进入后续自动处理或模型调用，重复导入要求先恢复；不物理删除。回收/恢复及归并导致的主材料变化递增revision，按匹配revision确认同步，不吞掉期间的新操作。schema v15保留旧ID映射与归并记录，正式队列排除映射项，旧链接可访问，旧ID不能继续写入。
- **知识整理**：可以显式选择任意材料编入 wiki，不必先点“有收获”或运行 L2。博客与论文共用知识整理能力；原文、机器整理与用户笔记可区分，生成过程保留来源，不覆盖个人内容。
- **存储归属**：SQLite 保存材料身份、导入来源、处理记录和运行状态；Markdown wiki 保存知识页面与页面链接。图谱及反向链接由 wiki 派生，不维护另一份可独立编辑的图数据；暂不引入图数据库。
- **个人持久工作区**：本机经用户确认迁至 `~/Library/Application Support/SecondBrain`，data/config通过既有环境变量覆盖；源码worktree不存个人运行记录。迁移整体保留两份SQLite、wiki/原件/笔记、画像与配置，切换前停服校验，恢复副本集中放在该根目录的 `migration-backups/`。不自动复制原项目.env密钥、不改launchd，参见ADR 0026与README启动命令。
- **Obsidian 兼容**：wiki 是普通 vault，可直接打开与编辑；页面链接、别名和资源使用兼容的 Markdown / wikilink。Web 与 Obsidian 读取同一批文件，不承诺两者布局完全一致；外部编辑需能重新索引。
- **图谱是入口，不是内容替代品**：全局图用于概览，局部图围绕当前材料或概念展示直接邻居并逐步展开；点击节点可查看完整页面、关联页面、反向链接和原文来源。布局、预览面板与点击手势不在架构层锁死。
- **链接含义**：普通边只表示页面有关联，不自动声称引用、因果或前置关系。具体关系先在页面内容中说明并附来源；模型推断须可辨认。是否引入有类型、有方向的边另行讨论，不作为本轮前提。

## 外部阅读与人工知识控制（ADR 0022）

- **信源**是长期关注的生产者，材料是具体内容。ADR 0023 统一注册适配器，ADR 0024 将发现下载预算独立为单响应8MB/累计16MB（解压后、可配置），不再绑正文长度。最多8请求/每请求3跳，500链接/50预览；sitemap index 同源、深度2/6文档。公网逐跳检查，不执行脚本或绕过登录。预算不足标 incomplete，不覆盖配置或假称只能手动浏览。
- **默认关注为空**：缺少正式 `sources.yaml` 不订阅 example；只由用户主动输入主页关注，不再提供临时参考目录（ADR 0025）。已有正式文件及注释保持，example 保留为既有采集规则。信源中选中的文章记录 `item_sources.source_id`，但不借此进入推荐状态。
- **通用添加**覆盖 URL、只存引用的网站、PDF、文本和论文名。只存引用不请求原站；空正文的不同 URL 不因标题相同而合并。默认加入稍后清单，论文检索仍不使用 LLM。
- **清单独立**：schema v12 的 `reading_list(item_id, added_at)` 与推荐反馈分离；迁移仅接收最新仍为 `later` 的历史意图。加入/移出不生成反馈、不删除材料；普通偏好变化不取消已经登记的阅读事实。
- **登记阅读**由 CLI/Web 共用 `ops.register_read`：设置已读、移出清单，不调用模型。笔记和讨论引用独立可选，讨论链接不抓取，Web 保存校验记录版本。**整理**可在详情操作单项，或在知识库选择一批已读材料并确认；独立笔记默认不发送，明确选择依据学习笔记单独整理时不冒充原文。模型失败不改变阅读事实；失败与未尝试项单列。参见 ADR 0030。
- **费用与复用**：输入指纹覆盖实际原文、完整性和学习笔记；相同输入复用已有整理，甚至无需初始化付费后端，显式 force 才重做。只给模型当前材料与有界相关上下文，不定期重写整库。沿用 `run.max_cost_usd` 预估/已记录用量限制，不把它描述为服务商账单硬上限。
- **正式与草稿**：日常界面显式整理未读资料可编为 `curated`。旧入口生成的 `draft` 不进入默认正式目录、图谱或相关知识上下文，登记阅读后可提升为 `recorded`。掌握度、复习评分及间隔调度已按 ADR 0029 清退。旧无标记页保留 `legacy` 和个人内容。
- **人工跨域连接**：页面/CLI 支持 pin、block、reset 与原因，保存为 frontmatter `human_relations`，目标采用稳定 vault-relative 路径。固定关联追加可见的人工 wikilink；禁止关联双向过滤图/反向链接并约束后续机器追加。解除约束不恢复历史已抑制内容；个人正文和独立笔记保留。人工操作不调用 LLM。
- **Web 主入口**为阅读列表、回顾、知识库和信源。「添加材料」是独立的全局操作。设置与管理提供任务记录和「推荐与学习偏好」。首页可显式整理尚未阅读的材料，结果标为 `curated` 并进入正式知识库，阅读日期独立登记。SQLite 保存每份材料最近一次实际整理的页级变动与整理历史。
- macOS 菜单栏 App 用 AppKit 启停本机 Web 子进程。健康检查返回本次启动的实例标识，只有标识匹配时才显示运行中。App 使用既有持久工作区和仓库 Python 环境，服务只监听 loopback。
- **跨端限制**：原生 Obsidian 不执行本系统的 draft/block 规则；共享 Markdown 不意味着两个图完全相同。此前 M14 的原生验收缺口保持，不再次启动触发钥匙串提示的实例。

## 来源身份、领域与采集规则（ADR 0023、0025、0026）

- `SourceConfig.name` 是可选显示名称；`id` 仍是材料来源身份。字段级 YAML 更新保留顺序和其他内容，来源编辑锁覆盖 CLI/Web 写入；ID 改名同步实际外键及来源元数据，数据库/文件失败时补偿恢复。采集修复保留人工字段，仅更新已验证适配和缺失名称。
- schema v13 的 `source_analyses` 按来源保存输入指纹、模型分类与证据；旧 `source_catalog_hidden` 为历史表，不再有 Web/CLI 显示偏好入口，不为清退 UI 删除历史数据。已关注来源与既有适配规则保持。
- 既有规则标签、文章历史主题只作有来源的免费提示，不冒充新推断；人工 tags 与 AI 分类独立。显式分类最多10份标题/摘要、24,000字符输入，cheap 输出最多1,024 tokens且不提高配置上限，费用预估覆盖校验重试；未知价格拒绝调用，用量/失败在 SOURCE 阶段记录。相同实际输入和提示词复用，失败保留旧分析，无内容证据拒绝猜测。详细取舍见 ADR 0023。
- ADR 0024 区分人类栏目与传输接口：同站 RSS 仅作候选，以实际 URL 和分类提供有限证据，宽/窄范围均须用户确认。`rss_categories` 执行实际过滤、`scope_note` 保存当时依据；过滤后的来源不按传输URL误并入综合源。候选key服务端重新验证，客户端不能指定任意新采集URL。
- RSS、HTML 列表、sitemap 为通用发现，arXiv/YouTube 保留平台入口；`qwen_research / hf_papers` 的生产枚举、注册和专用解析已清退。存量关注显式迁为既有手动主页表示（rss + needs_scraper=true，地址为人工主页），保留身份、主页、人工属性和历史材料。通用发现仍可处理这些域名，不硬禁站点。ADR 0026更新此前保留专用规则的边界。


## Web 视觉与图谱工作区（2026-11-17）

- 保留 FastAPI/Jinja2/HTMX 与本地静态资源，不引入 React 或 shadcn 运行时。共享 CSS 定义中性色、表面/边框、主次按钮、表单、紧凑列表及焦点状态；导航固定在左侧，窄屏改为带 Escape/焦点管理的抽屉。
- `ui.js` 在样式加载前解析浏览器偏好；`light / dark / system` 存在 `localStorage.secondbrain-theme`，默认 system。解析后的主题写入根元素，并发送 `secondbrain:themechange`，页面局部图（Cytoscape）即时更新样式（全库星图固定为深色夜空），不改应用配置或数据库。
- 导航和页签使用固定字重，通过颜色和底色表达选中状态。周次跳转和任务选中计数预留位置；图谱状态栏限制为固定行数，信源弹窗的顶部与标题操作保持固定，长结果在窗口主体内滚动。
- 添加页和主视图共用内容边距，快速输入保留宽度上限。亮暗主题使用中性灰表面与蓝色强调色，字重、间距和选中状态尺寸一致。
- `sources.js` 仅在来源页加载：最近导入按配置原顺序逆序展示，名称排序使用浏览器 Intl.Collator（中文、大小写不敏感、数字排序），偏好仅写本地浏览器。来源设置/主页识别/选文使用原生模态 dialog，负责焦点与 Escape，长内容独立滚动；每次只开一个，预览能直接切设置。关闭后的响应只更新隐藏窗口，不重新打开；唯一导入状态节点随预览窗口移动，关闭后保留在窗口内，不把长结果塞回列表造成位移。有效推断范围的提示与失败颜色分开。
- 卡片布局规则只作用于来源摘要行的直接子元素，不继承到同条目内的预览/设置窗口。知识库内部导航只保留“知识页面／关系图谱”，阅读列表与材料存档保持各自独立入口。
- 添加材料复用同一模板处理链接、文本、PDF、论文名和补全文。批量链接含仅存引用，以首页折叠表单呈现，沿用只保存的导入处理。旧 `GET /add` 与 `GET /quick-capture` 转向首页，提交接口与历史论文候选保留原有任务语义。
- Web `TaskRegistry` 将任务日志和结果保存在独立的 `data/web_tasks.db`。任务记录按本机日期分组，批量操作在管理视图。运行日志只在独立详情展示，HTMX 轮询保留内嵌与详情各自的呈现。重启将原 running 标中断，旧论文候选从 `brain.db` 的既有检索与导入记录恢复，结束后关闭反馈不会取消任务。
- 材料页支持阅读/完整度/处理状态及默认、隐藏、回收、全部视图，批量动作和全选本页；回收与隐藏全部已读先显示确认范围。三种阅读状态同时用文字与绿色/蓝色/琥珀色标识。阅读清单单个/批量移出不删材料；已结束任务可显式删除，运行/待选择保护，保留业务来源/用量且不在重启时复活已删历史。
- 待读和材料存档共享阅读列表页签。回顾的整理预览用 URL 保留所选周，确认后保持返回路径。知识库管理也可进入同一预览。
- `/wiki/sync`与CLI共享只读预览和apply，token覆盖材料输入、笔记、生命周期及知识文件；来源标记只写元数据，个人内容和人工关系不改。withdrawn/unsupported不进入正式目录、图谱和模型上下文，review可见提示。知识页独立回收不物理删正文，自动整理与同步不得复活或生成替身，含drafts的图也排除回收页。内容更新沿用真实批量增量整理与费用上限。
- 阅读回顾通过独立页签切换本地周的材料和概念视图，选定周和视图随链接保存在 URL。材料视图按已读登记日期呈现，概念视图按实际整理日期呈现。实际写入的整理事件追加保存在 SQLite；材料重新整理会更新最近一次结果，也会保留历史事件。升级时带入各材料已有的最近一次详细记录。概念视图按当前可见主题归组，显示当次记录的正文摘录、整理材料和该主题现有来源中较早读过的材料。
- 两种回顾共享日期列和条目列，窄屏把日期放在当日条目上方。同一主题在不同日期的实际改动分别显示。
- 标题链接按上下文选择可见知识页、原站或本地原件。材料详情保留个人笔记和外部讨论链接，导入和抓取记录、手动整理与补全文分组折叠。保存的正文继续供既有整理流程使用，通过独立阅读视图按需加载。
- 材料详情根据共同来源主题展示相关材料，按共享主题数量优先排序。一条材料推荐由已有 Wiki 来源支持，图谱边仍来自 Markdown 页面链接。
- 相关页召回（ADR 0034）：单篇整理先用 cheap 模型从材料标题与开头生成检索词（含同义与中英文写法），在 SQLite FTS5 库内索引（`wiki/search.py`，数据目录 `wiki_search.db`，派生、可删除重建，按内容哈希增量同步；汉字逐字成词 + 短语查询）中检索，按 rank 排序；字面提及（`Wiki.mentioned_in`）作为一个来源合并，cheap 模型一次判定后纳入，不再沿主题与链接扩展（ADR 0034「修订二」）。总数受 `wiki.related_pages` 约束，未纳入数量会记录下来。`sb wiki search` 是只读检索，会显示主题与链接邻居。仍不引入 embedding 或新检索服务。
- 信源封面只在设置中显式更新；页面读取本地 `data/source-visuals/`，缓存身份绑定规范化主页，名称/ID修改不串图。获取共享现有 Reader，单响应至多1MiB、累计2MiB、6请求，栅格类型/MIME与尺寸检查，拒绝 SVG/HTML；优先分享图、其次站点图标、最后首字母。列表／卡片偏好与排序一样仅保存在浏览器，图片失败不改变采集配置。
- 图谱沿用 Markdown 派生 API，画布为主、右侧节点 inspector；移动端上下排列。借鉴 [Archify](https://github.com/tt-a1i/archify) 的聚焦探索/源依据，以及 [Graphify](https://github.com/Graphify-Labs/graphify) 的搜索筛选/详情交互；没有复制其代码或引入 MCP/托管服务。
- 全库星图（`/wiki/graph`）默认是三维星系（`static/wiki_graph_3d.js` + vendored 3d-force-graph，见 ADR 0033「全库星图的渲染方式」），以视觉为主：缓慢自转、拖拽旋转、滚轮缩放，主题名常驻、按远近淡出，交互与下述二维版一致；`?render=canvas` / `gl` 切回二维，WebGL 不可用时自动回退。二维版（`static/wiki_graph.js`）只承担俯瞰与定位：Canvas 2D 自绘，不依赖 Cytoscape；无论站点亮暗主题，舞台都是深色夜空。节点是无标签的发光点（预渲染径向渐变贴图，`lighter` 叠加），半径按 degree，主题页最大最亮；默认按主题着色（成员取首个主题，超过 8 个主题循环并逐轮提亮），可切换按类别；边极细、主题归属边更淡。布局为自写力导向（d3-force 同款公式；节点超过 500 时斥力改用网格质心近似），初始坐标由页面路径作种子，每次打开形状一致；位置不是语义相似度。收敛后只保留缓慢漂移、呼吸与少量沿边脉冲，`prefers-reduced-motion` 时为静止画面，页面不可见或画布离开视口时停止动画。悬停点亮直接邻居，缩放到一定程度才出现主题名与枢纽页标签。搜索定位、类别筛选、主题高亮、`focus` / `topic` / `color` 参数、`drafts=1` 与 `day` 回顾光环保留。
- 局部图放在每个知识页的「局部图」区块（`#local-graph`，`static/wiki_local_graph.js`，Cytoscape）：数据取 `/wiki/graph.json` 后在前端按 slug 取 1 跳 / 2 跳邻域，超过 60 个节点按跳数与 degree 截断并提示；径向布局（中心固定，1 跳按类别一圈，2 跳在外圈靠近其上级），标签朝外；页面链接、带理由的链接、主题归属分别用实线、强调色线、虚线；悬停或点击连线显示 `reasons`。星图 inspector 的「以此为中心」跳到该页局部图。普通边含义、草稿过滤、人工关联约束不变。
- HTML 使用 `Cache-Control: no-store`；所有模板静态资源通过 `static_asset` 生成内容摘要 query 版本，静态响应（含304）使用 `no-cache`。摘要按文件元数据缓存并在变更后重算，避免无版本资源地址在浏览器/代理中把新 HTML 和旧 CSS/JS 混用；不是依靠前端框架解决资源发布一致性。


## 可管理知识工作区（ADR 0029）

- `material`是后台统一身份，知识目录由语义类别组织，空类不占位；明确书目/来源用于分类，`wiki reindex`可无模型迁移旧机器资料页类别及确切机器块，保留路径与人工内容。正常UI以标题链接，不暴露数据库编号。
- 知识页列表支持搜索、分类、单个/批量回收恢复及反链影响确认；信源明确删除配置并保留材料历史。新重整会话可删除，回退版本可显式清空；生成期间拒绝相应删除，不连带删除当前正文或用量记录。
- 移除概念掌握度、复习模块/CLI/routes、调度预算及其画像/模型上下文影响；兴趣画像与阅读状态保留，旧用户文字不因功能清退而删除。
- 用户显式提供正文/PDF时不再请求所附URL，原URL仅来源引用；失败导入可转补救表单，仍走统一去重/补全。403不推断需要Cookie，不刷请求或加单站绕过规则。
- 视觉继续左导航、紧凑列表和三主题；参考TasteSkill的层级/排版/浏览器评审，不安装全局skill或套用营销页。布局独立于关系边及语义相似性，不引入 embedding 或社区检测。

## M13 实现边界

- `items.id` 保留为材料身份；`source_id` 可空，仅作为可选推荐的主要信源。`item_sources` 记录每个输入的方式、定位、信源、提取方式、完整性和原文件，订阅和主动导入共用 `db.persist_material`。不以标题相似自动合并。
- `reading_state`（`unread / reading / read`）、`processing_status` 与原有推荐 `status` 分开；重复导入默认保留用户阅读状态。ADR 0022 进一步拆出独立稍后清单；显式整理不会生成读后反馈。
- 原 PDF 与提取文本保存到 vault 的 `resources/`，正文保留完整性和截断信息；摘要只标为摘要。wiki 使用实际可用正文，长文逐段提要后整理，不要求 L2，也不静默丢弃尾部。
- 每份材料的知识页保持稳定路径，旧paper页按身份复用、不创建material替身；前台按论文/文章与网页/视频/其他资料归类，人工分类可覆盖自动事实。新概念不再生成掌握度或复习字段，相关知识只是内容参考。
- 自动整理保留可确认的内部归属标记和来源，不重复显示机器免责声明或材料数字。按需会话重整只替换可确认AI整理区，个人正文、独立笔记和人工关系保留，显式采用并保存可回退版本。临时语境不写画像，切页可返回，不自动重放付费生成。原文仍使用完整原文并明确有界上下文/截断，不把处理窗口假称全文。
- `sb add` 和 Web `/add` 接受无 URL 的 PDF/文本；`sb items show / read-state / notes` 与材料详情页支持阅读、状态和笔记；任意材料可用 `sb wiki ingest <id>` 整理为草稿。ADR 0022 将 `--pending` 改为已登记阅读但尚未完成整理的队列，不再以「有收获」作为条件。

## M14 实现边界与验收限制

- 首页以材料与网络为入口，推荐移到 `/recommendations`；ADR 0022 再按信源/阅读列表/知识库整理主导航。无 digest 不阻塞主流程。CLI `wiki show / graph / reindex` 与 Web 读取同一 vault。
- 图谱、反向链接、体检使用相同的 Markdown 解析和名称消歧。唯一文件名保留 ID；文件名碰撞用 vault-relative `.md` 路径。中文、别名、相对路径可解析，代码中的 wikilink 不生成边。缺失和歧义分别提示。
- 根目录及外部知识子目录页面可加入网络；raw、resources、notes、隐藏目录和 index/log 不作为知识节点。外部编辑后重建目录即可，不维护另一份图数据。
- Web 提供全局图、局部中心、直接邻居逐步展开、名称定位、详情与反向链接。普通边只表示链接，机器推断与来源说明仍放在正文。
- Markdown 经严格标签/属性/URL 白名单输出；KaTeX 离线渲染公式且 `trust:false`，不以兼容性为由允许不安全 HTML。

## 主题层与带理由的边（M17 第一块，见 ADR 0033）

- 新页面类型 `topic`，文件在 `pages/topics/<slug>.md`，由人工通过 `sb wiki topic create` 新建；不是可手选的资料类别，也不能被改成其他类别。
- 归属的事实来源是成员页 frontmatter `topics: ["[[slug]]"]`（兼容裸 slug），只认唯一解析到的可见主题页；主题不嵌套。主题页正文 `<!-- topic-members:start/end -->` 之间的成员清单由 `sync_topic_members` 派生（按类别分组、组内按标题排序），标记外文字不变；`set_topics`、`sb wiki reindex` 与 Web 重新索引时重建。
- `/wiki/graph.json` 的边为 `{source, target, kind, reasons}`：`kind` 为 `topic`（成员归属）或 `link`（普通链接）；`reasons` 是从两端正文「关联依据」小节解析的 `{from, text}` 说明文字。节点增加 `topics`。人工 block 的关系与归属都不出边。
- 模型暂不能创建或修改主题页：`WikiPlan` 不接受 `type: topic`，对主题页的 update 被拒绝，单页重整拒绝主题页。
- 可见性或类别变化后由 `topics.rebuild_derived` 同时重建成员清单与 index。
- 全库关联整理（`wiki/organize.py`，CLI `sb wiki organize`，Web `/wiki/organize`）：预览分步调用 strong 模型（主题划分 → 主题内链接 → 代码找正文证据的跨主题候选并判定 → 证据驱动的双主题归属判定 → 重复候选判定，见 ADR 0033「分步关联整理与指标」及其后各节），不预设主题数量与大小等形状；`--samples N` 独立生成 N 份并合并，条目记录支持度；主题划分与主题内链接只发页面目录与人工关系（上限 `wiki.organize_max_chars`），证据、归属与重复判定附去掉个人笔记的正文片段；累计费用受 `run.max_cost_usd` 约束，未完成部分与资源上限的超出部分记入提案。离群“待看”清单见 `sb wiki organize --metrics` / `--show`。指标见 `wiki/organize_metrics.py` 与 `sb wiki organize --metrics`。提案连同 vault 指纹存 `data/wiki_organize/<id>.json`；用户勾选后写入，主题归属只追加，链接写入「机器关联」`- [[目标|标题]]：理由`，疑似重复只展示。vault 变化则拒绝，逐页 hash 冲突跳过并报告。
- 单篇整理与批次维护分层（ADR 0035，取代 ADR 0033「单篇整理的多页共同维护」）：单篇整理只写材料 / 概念页内容、补充已有概念页（相关页由 ADR 0034 的检索 + 模型判定提供）与正文自然 `[[wikilink]]`；不再写主题归属与带理由的边（`set_topics`、`creates[].topics` 被拒绝，`add_links` 的理由丢弃，新正文里的「关联依据 / 机器关联」小节改名为「相关页面」），已有的归属与理由不改动。`graph.relation_reasons` 同时解析「关联依据」与「机器关联」中带理由的条目。
- 待关联状态（`wiki/maintenance.py`）：数据目录 `wiki_maintenance.json` 记录每个可见非主题页“已维护时”的内容哈希（标题、别名、摘要、主题、去掉私人小节的正文）；哈希不符或不在记录中的页面为待关联。批次维护或全库重整的提案写入 / 驳回后，范围内页面与写入改动过的页面记为已维护；文件丢失或损坏时全部视为待关联，批次维护拒绝运行并提示先全库重整或 `--mark-maintained`。批量整理结束时打印“有 N 页待关联”。
- 批次维护（`sb wiki organize --batch`，Web `/wiki/organize` 的“生成批次维护提案”）：只处理待关联页——归入已有主题（发主题标题 / 摘要 / 成员标题与待关联页目录）→ 没有合适主题的页面（含之前遗留的未归属页）建议新主题 → 含这些页面的主题内链接（`focus`）→ 涉及这些页面的跨主题证据（双向字面提及 + 以标题 / 别名检索的命中）判定与双主题归属 → 涉及这些页面的重复判定。提案、勾选、写入、人工 block、只追加、`--samples`（批次维护默认 3 份，ADR 0035）、费用上限与离群提示（只列本批相关）沿用全库重整；`--dismiss` 驳回。
- 自动关联整理（ADR 0037，`sb wiki organize --auto [--batch]`，Web“全库自动重整 / 批次自动维护”）：
  - **写入前的三道核对**，全部通过才写入：
    - 全部样本（默认 3 份）都提出；
    - 独立复核：只给相关页面去掉个人笔记与关系陈述小节的正文和断言，不给生成阶段的理由；
    - 复核给出的依据原文能在正文中逐字找到（规范化空白）。
  - **主题清单与逐页归属**（13c）：全库自动模式的主题划分只调用一次，只取新主题清单，已有主题全部保留；全部非主题页对着固定清单逐页归属 3 次，"全样本一致"指三次都归入同一主题。批次自动维护的新主题步骤同样先取清单再逐页归属。归不进任何主题的页面保持未归入。
  - **新主题**：至少一个成员通过时才创建，不设成员数下限；未创建的候选主题列入变更记录。通过的成员都属于同一个已有主题时视为改名或拆分，不自动处理。
  - **来源记录**：每条写入记入数据目录的 `wiki_ledger.db`，内容包括批次、后端与模型、支持度、依据原文与所在页、内容哈希和写入的确切文本。该文件不是派生数据。没有记录的条目按人写的对待，机器永不撤除。
  - **事后复核**：
    - 批次模式下，依据所在页的内容变化时复核：依据仍在则保留；不在则独立复核，不通过的撤除。
    - 全库自动模式对全部条目复核。
    - 撤除只撤页面上文本与记录一致的条目。
  - **变更记录与撤销**：变更记录可用 `--log` / `--run` 查看，`--undo` 整批撤销，`--block` 屏蔽单条（复用人工禁止关联）。
  - **自动触发**：批量整理材料后在同一把 run_lock 内自动运行批次维护，可用 `wiki.auto_organize_after_ingest` 关闭。
  - **待定**：未通过一致性的条目记入 `wiki_ledger.db` 的 `pending` 表，带相关页面内容哈希；页面照常记为已维护，相关页面变化或全库自动重整时才重新判定。
  - **关系小节不作依据**：「关联依据」「机器关联」「相关页面」「人工关系」「人工关联」小节（`ingest.RELATION_SECTIONS`）不进入复核正文和证据片段。
- 显示（`wiki/atlas.py`，纯函数）：`build_atlas` 生成 `/wiki/map` 的主题区块（概念 / 实体附支持材料数，资料附阅读状态，相邻主题）与未归入主题列表；`topic_matrix` 生成主题页的资料 × 概念矩阵与理由；`grouped_connections` 把知识页的相连页面按对方类别分组并附方向与理由。`topics.unread_related` 对未读且无可见材料页的阅读列表材料做名称字面匹配（不调用模型），供阅读列表与主题页「待读」使用。图谱支持 `topic` / `color=topic` URL 参数。侧栏「知识库」指向地图。
- Obsidian 实际阅读视图已观察到同一页面的公式、表格与代码；完整跨端图谱/资源/编辑联动验收因隔离实例触发钥匙串提示而停止。未重置钥匙串、不要求密码，不把未完成验收标记完成。

## M15 实现边界

- `papers.import_by_name` 和 `choose_candidate` 由 CLI/Web 共用；检索按有界的 Semantic Scholar、Crossref、arXiv、OpenAlex 和 USENIX 公开页面获取元数据，不调用 LLM、不增加依赖。
- 支持完整标题以及名称加作者/年份/会议描述；公开标识一致时可归并作者缩写/连字符等元数据差异，保留各 provider 记录。标题本身不能证明材料身份；不同作者/年份/标识或未能核对的候选必须选择，不因排序擅自导入。
- `paper_searches` 保存不可变候选及检索错误，`paper_import_attempts` 保存选择/导入结果；选择只接收保存的 ID，不接受客户端 URL，也不重跑查询改变候选。
- 正文提取与身份/原件/去重走 M13 的 `ops`/`db.persist_material`；只有摘要的响应作兜底，继续尝试已知正文地址。DOI 仅返回标题或较短摘要时，保留已选候选中更完整的摘要，不将标题当成已有摘要的替代；补用候选摘要在来源中记录 `abstract_source=selected_candidate`，仍标 metadata_only，不冒充全文。来源元数据保存请求/实际地址和版本；优先可明确重放的 arXiv 版本，不能确认的实际版本明确标 unknown。
- 普通URL、DOI、arXiv、订阅及论文候选共享公开正文获取。摘要不提前结束查找，继续尝试已索引开放地址和落地页标准citation PDF；每次共享最多24次请求、累计64MiB预算，并受单响应/PDF上限约束。逐跳公网/DNS预检查、流式限长、拒绝转发元数据服务凭据到异站，不借浏览器Cookie、不重复刷403。DNS预检查不等于绑定连接IP，不宣称抵御DNS rebinding。
- `ManualFetched`、手工/论文结果与来源provenance共享 `acquisition`：requested_url、实际选中内容actual_url、完整度status、提取method、version及去敏attempts。诊断失败不覆盖已有较好正文或摘要来源；CLI、任务结果和材料来源详情展示同一份事实。候选摘要而非实际正文响应补入时，来源不伪造；HTML摘要/访问限制页不冒充完整论文。未接额外跨站搜索API或OCR。
- **书目身份（ADR 0028）**：PDF物理首页布局、可信Info与标准citation元数据提供带证据的题名/作者/出版信息，不把文件创建年当出版年。普通PDF与有论文证据的材料在界面区分。无公共标识时，规范题名+完整作者+年份或出版信息同时一致、有双方证据且本地唯一才允许匹配；明确标识/作者/年份冲突拒绝。标题检索复用已存全文时保留原实际版本与来源，不因provider声明而重贴出版版本。历史重复通过检查点归并，保留旧行、原件、记录、机器正文和人工内容；手动同步不得复活旧页。未知版本、扫描件、错误课程书目仍明确限制，不新增OCR。
- schema v11 增加来源 `metadata_json`、LLM 错误与 `usage_known`。未知用量不是已知零用量，错误仍持久保存；wiki 受现有 `run.max_cost_usd` 的预估和用量限制，失败不删除材料。不绕过付费墙、不执行资料中的本地命令。

## 历史机制（M0–M12，后续调整以上文为准）

下文记录 M0–M12 历史机制，不覆盖上述当前架构。特别是“有收获”队列、L2 输入依赖、旧反馈对 read_at 的清除语义和 digest 首页均已由后续阶段调整，不能作为现行主流程约束。

## 各层职责

| 层 | 职责 | 是否用 LLM |
|---|---|---|
| Sources | 读 `config/sources.yaml`：信源类型（rss / arxiv / hf_papers / youtube / sitemap，sitemap 见 ADR 0012）、地址 / 检索式、trust、role（core / expansion）、标签、时间窗、backfill | 否 |
| Ingest | 抓取（`net.py`：httpx，超时 / 重试 / 礼貌 UA / 按 host 限速；信源间线程池并发）、正文提取（HTML / PDF / 字幕）、URL 规范化 + content hash 去重（`urls.py`），由 `ingest.py` 编排写入 `items`；backfill 信源抓历史归档进补课池（M5）。见 ADR 0005 | 否 |
| L0 规则 | 时间窗、include / exclude 关键词、最短长度、已处理跳过 | 否 |
| L1 粗筛 | cheap 模型批量打分：`relevance / novelty / quality`、`content_type`、`refresher_value`、`topics[]` + 一句理由；结合 profile 掌握度：不扎实领域的好讲解加 refresher_value，扎实领域只推 frontier；分数 × trust 取 top-N | 是（判断） |
| L2 精读 | strong 模型读截断全文，输出中文 `tldr / key_points / why_for_you / scores`，以及 `est_minutes`（读懂并验证的时间）和 `prerequisites[]` | 是（判断 + 总结） |
| Tiering | 以 `daily_budget_minutes` 为主约束、各 lane 条数为上限，分到 `must_read / worth_it / refresher / serendipity / fyi / archived`；标记"深读"并可顺延；积压超期降级；允许为空 | 否 |
| Web UI | 本地 FastAPI + Jinja2 + HTMX：今日 digest（按 lane）、预算进度条、积压数量、est_minutes、前置知识提示、详情、历史、反馈按钮；稍后再看、运维（立即运行、用量、trust 建议）、信源管理、wiki 体检与知识图谱（M7） | 否 |
| Feedback | 文章反馈两组（读之前 / 读完后，ADR 0013），每条目只有一个当前状态；供 few-shot、profile 证据与 wiki 队列；M11 起不调整信源 trust；掌握度只在概念复习中调整 |
| Profile | 用户手写的 `profile.md`，含可解析的领域掌握度表；LLM 只提出修改 diff（含掌握度调整建议），用户确认后才写入 | 提案时用 |
| Wiki | "学了"的条目由 LLM 产出结构化页面操作、代码落盘；概念页记录 mastery 与复习间隔；`index.md` 作为已知知识注入 L1，到期概念进入温故栏 | 是（结构化输出） |

## 掌握度、温故与前置知识（ADR 0003）

- 掌握度四级：`陌生 / 接触过 / 想回炉（熟悉但不扎实）/ 扎实`。"熟悉"不等于"扎实"：只有"扎实"领域才降低入门讲解的权重。
- refresher lane 独立于 must_read，默认 1–2 条 / 天，来源：L1 中 refresher_value 高的 explainer / survey、M6 到期复习的概念（若有讲该概念的好文一起推）、M5 的经典回补池。
- L2 的 `prerequisites[]` 命中用户不扎实的概念时，UI 提示"建议先回炉：[[概念]]"。
- 复习调度（M6）：SM-2 简化版，按钮"还记得 / 模糊 / 忘了"调整 interval 与 mastery。

## 每日时间预算（ADR 0004）

- M8（ADR 0015）：深读条目（est > 预算 × deep_read_ratio）按速读时间 `deep_summary_minutes`（默认 15）占用预算，全文时间照常显示；速读时间也放不下时才顺延。`digests.budget_minutes` 记录占用的分钟数。

- `daily_budget_minutes`（默认 105）为主约束；`lanes` 中的条数为上限。
- 单条 `est_minutes` > 预算 × `deep_read_ratio`（默认 0.6）标"深读"，可顺延到预算有余的日子。
- 未读 must_read 计入积压并在 UI 显示；超过 `backlog_max_days`（默认 3）天降级到 fyi。

## 流水线细节（M2，见 ADR 0006）

**L0**（`pipeline/l0_rules.py`）：只处理 `items.status = new`；排除超出 `filter.l0.max_age_days`、正文短于 `min_content_chars`、标题 / 摘要命中 `exclude_keywords`（或 `include_keywords` 非空却未命中）的条目，排除原因写入 `assessments`（stage = L0）。

**L1 候选**：`sb run --limit N` 限制送入 L1 的条目数。按信源轮询选取（信源按 trust 降序，信源内由新到旧），避免高产信源占满名额。每批 `filter.l1.batch_size` 条，system 前缀为 profile + 规则，固定不变以利用缓存。

**排序分**（参数在 `filter.score`）：

```
score = (w_rel·relevance + w_q·quality + w_v·max(novelty, refresher_value)) / (w_rel + w_q + w_v)
        × (1 + trust_weight·(trust − 3))
```

默认 w_rel = 0.45、w_q = 0.30、w_v = 0.25、trust_weight = 0.1。`max(novelty, refresher_value)` 让条目因"新"或"值得回炉"都能得分。有 L2 结果时用 L2 的 scores，否则用 L1 的。

**L2 选择**（`filter.l1.top_n`，默认 15）：先预留意外栏候选（高质量且低相关，或 role = expansion，按 quality 取 `lanes.serendipity` 条）和温故栏候选（explainer / survey / tutorial 且 refresher_value ≥ 阈值，按 refresher_value 取 `lanes.refresher` 条），其余 core 条目按排序分补满。L2 前按字符数预估费用，若超过 `run.max_cost_usd` 则停止，不调用 L2、不分级。

**L2 输入**：论文（arXiv HTML / PDF）按标题切出 abstract + introduction + conclusion，每节不超过 `filter.l2.section_max_chars`；找不到章节或非论文时取正文开头；总长不超过 `filter.l2.max_input_chars`。

**分级**（`pipeline/tiering.py`，纯函数）：

- 只有经过 L2 的条目能进前排 lane（must_read / refresher / serendipity / worth_it）。
- 资格：refresher 类型（explainer / survey / tutorial、refresher_value ≥ 阈值且 ≥ novelty）只进温故栏，不占必读名额；否则 score ≥ `thresholds.must_read` 且 relevance ≥ `must_read_relevance` 可进必读；quality ≥ `serendipity_quality` 且 relevance ≤ `serendipity_max_relevance` 可进意外；score ≥ `worth_it` 可进值得读。role = expansion 的条目只能进意外栏。
- 预算分配：先放此前顺延的深读条目，再按 must_read → refresher → serendipity → worth_it 的顺序、分数从高到低填充；每条须放得进剩余预算，lane 条数不超过 `lanes`。
- 放不下的深读条目（est_minutes > 预算 × `deep_read_ratio`）记为 `deferred`，下次 run 优先；顺延超过 `backlog_max_days` 天不再顺延，进 fyi。放不下的非深读条目进 fyi。
- 其余条目 score ≥ `thresholds.fyi` 进 fyi，否则 archived。
- 积压：此前各日仍未读（`items.read_at` 为空；M7 起由读完后的四种反馈写入）、且当前状态不是稍后读 / 不感兴趣的 must_read，超过 `backlog_max_days` 天的改为 fyi；未超期的计入积压数。
- 预算预留（ADR 0007）：`lane_budget_reserve`（默认 refresher 15、serendipity 10 分钟）在分配开始时为有合格候选的温故 / 意外栏保留，must_read 与 worth_it 不能占用；该栏分配结束后未用完的额度释放回总预算。
- 同一天多次 `sb run` 共享当日预算：后一次 run 先扣除当天已占用的名额与时间（预期行为，不会每次 run 都重新给满 105 分钟）。digest 日期用本地日期，高峰计价用 UTC。

**未经 L2 的阅读时间估计**：`正文字符数 / estimate.chars_per_minute`，论文 × `paper_multiplier`，限制在 `[min_minutes, max_minutes]`。

**items.status**：`new → l0_rejected | l1 → l2 → tiered | deferred`；回补条目 `new → backfill_l1 → l2 → tiered | deferred`（没排上的回到 `backfill_l1`）。

## Web UI（M3）

- `web/app.py`（FastAPI + Jinja2，服务端渲染）：`/` 当天（或 `?date=`）digest，按 必读 / 温故 / 意外 / 值得读 / 顺延深读 / 速览（折叠）分组，顶部预算进度条（`data-budget="已排/预算"`）与积压数；`/item/{id}` 详情（L1 / L2 评分、key points、反馈历史）；`/history` 日期列表。
- 反馈：HTMX 按钮 `POST /feedback`（item_id、kind、可选 note），返回按钮组片段原地替换；kind 白名单，非法 400，条目不存在 404。M7 起为两组按钮，最新一次点击即当前状态，再点高亮按钮撤销（见下文"文章反馈与运维"）。
- "建议先回炉"：L2 的 `prerequisites` 中出现在用户掌握度为 陌生 / 接触过 / 想回炉 的领域（领域名或说明）里的概念单独提示（`profile/loader.weak_prerequisites`）。
- 前端资源 vendored 在 `web/static/`，不依赖 CDN：
  - HTMX 2.0.4，来源 `https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js`，sha256 `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447`；
  - Cytoscape.js 3.34.4（M7），来源 `https://registry.npmjs.org/cytoscape/-/cytoscape-3.34.4.tgz` 中的 `package/dist/cytoscape.min.js`，sha256 `081591ab735b2b6a3b31a3c60f8f3a3e2fee8c92939e0c7820ad1208571b6cd8`，MIT。
- `sb serve` 默认只监听 127.0.0.1。
- 定时：`sb schedule install` 生成 launchd plist（`uv run sb run`，默认本地 07:00，按 UTC 检查是否高峰）。

## 个性化（M4，见 ADR 0008）

- `profile/feedback.py`：汇总近 `personalize.feedback_window_days` 天各条目的当前反馈（M7：不感兴趣 / 太浅 / 有收获 / 太难 / 没价值；含条目标题、信源、content_type、topics）。
- L1 system prompt = profile + 规则（固定前缀）+ "最近反馈样例"（M7：正例有收获、反例不感兴趣 / 没价值、校准样例太浅 / 太难，各最多 `few_shot_per_polarity` 条，无反馈时省略）；近期"太难"条目的前置知识放在 user 消息开头。
- `sb profile update`（与 Web `/profile` 共用 `profile/rewrite.py`）：strong 模型输出结构化提案（掌握度表的 update / add / remove，段落的 append / remove，每条带反馈 id 证据）→ 代码按规则校验（M7：升级需要太浅，有收获只能用于 陌生 → 接触过，降级需要太难，每次最多一级）→ 生成新文本与 unified diff；`--apply` 前备份到 `data/profile_history/`。反馈不足时不调用 LLM。LLM 用量记为 stage = PROFILE。
- `sb sources tune`（`profile/tune.py`）：M11 起只读，打印反馈分布、近期产出与低产出停用建议。反馈不再用来建议或修改 trust（ADR 0018）。

## 视频、长内容与回补（M5，见 ADR 0009）

- YouTube：频道 RSS → 字幕（youtube-transcript-api，失败退回 yt-dlp，只取字幕）→ 每约 30 秒一段、段首 `[mm:ss]` 的文本存入 `content`；时长取字幕末尾，存 `duration_seconds`。L0 排除 Shorts 与过短视频；无字幕视频只经 L1、不进 L2。视频要点带时间戳，展示时生成 `watch?v=ID&t=秒` 链接。
- 长内容：待读文本 > `filter.l2.mapreduce_threshold_chars` 时分块 → cheap 模型逐块提要（stage L2_MAP，prompt `l2_map_system.md`）→ strong 模型汇总（stage L2）。
- 按需精读：`sb deep` / Web "精读"按钮（`pipeline.run.deep_one`），只写 L2 评估、不改 digest。
- 回补：`backfill: true` 信源在 fetch 时把时间窗外的历史条目存为 `is_backfill = 1`；每次 run 在常规 L2 之后，从回补池（L1 粗筛后状态 `backfill_l1`）按优先级挑 `backfill.daily_limit` 条做 L2，分级时只能进温故栏，没排上的回到池中。

## 知识 wiki 与复习（M6，见 ADR 0010）

- 布局：`data/wiki/index.md`（代码重建）、`log.md`（只追加）、`pages/{concepts,entities,papers}/<slug>.md`（frontmatter + `[[slug]]`），原文在 `data/wiki/raw/<item_id>.md`（M7 起；页面链接 `../../raw/<id>.md`，lint / index / 图谱忽略 raw/）。
- ingest：条目 L2 结果 + 正文（长文只给要点）+ index + 相关页面 → strong 模型输出 `WikiPlan`（create，或 update 的 append_section / replace_section / add_links / add_aliases）→ 代码校验 slug 与路径、落盘、重建 index、追加 log（stage = WIKI）。
- 复习：SM-2 简化版（还记得 / 模糊 / 忘了，见 ADR 0010；M7 增加 需要回炉 / 已扎实），状态写在概念页 frontmatter。新概念页 mastery 从"接触过"起步（M7，不继承 profile）。
- 闭环：
  - 到期概念：作为只进温故栏的候选参与分级（est 5 分钟，`digest_concepts` 表，附近期相关条目）；
  - L1：user 消息开头附与本批相关的"已知知识"（system 前缀不变）；
  - 前置知识：匹配到不扎实的概念页时，"建议先回炉"链接到 wiki。

## 文章反馈与运维（M7，见 ADR 0013）

- 反馈两组：
  - 读之前：`later` 稍后读、`dismiss` 不感兴趣；
  - 读完后：`too_easy` 太浅、`gained` 有收获、`too_hard` 太难、`worthless` 没价值。
- 条目的当前状态 = 最新一条 feedback（`clear` = 撤销）。读完后四种写 `read_at`，其余清空 `read_at`。`/later` 列出当前为稍后读的条目。
- `ops.py`：`run_once`（与 `sb run` 相同，持有 `data/run.lock` 的非阻塞 `fcntl.flock`）、`ingest_items`，由 CLI 与 Web 共用（M11 起不再有 `apply_trust`）。
- `web/tasks.py`：后台线程任务，同类只跑一个；状态片段 `GET /tasks/<kind>` 每 2 秒轮询。
- 页面：
  - `/`："待编进 wiki" 按钮；
  - `/ops`：用量、立即运行、trust 建议；
  - `/sources`：列表、试抓、添加、启停、删除确认；写 `config/sources.yaml`（M11 起按文本块编辑，保留注释，见 ADR 0018）；
  - `/wiki`：体检按钮；
  - `/wiki/graph` 与 `/wiki/graph.json`：节点 = 页面，边 = 已存在页面间的 wikilink。ADR 0033 起边另带 `kind` / `reasons`，并包含主题归属。

## html_index 与论文导入增强（M12，见 ADR 0020）

- `html_index` 信源：
  - 解析列表页链接（`url_pattern` 匹配绝对地址，可选 `max_links`）；
  - 发布时间：列表页结构化日期 > 正文页 meta > 未知；
  - 主页兜底为列表页本身。
- 信源目录每个条目都有明确的 `homepage`。
- 手动导入的正文来源：
  - 网页：`citation_pdf_url` 的 PDF 优先，citation_* 补元数据；
  - DOI：Semantic Scholar → Crossref；
  - arXiv：API（含 `arxiv:doi`）+ arxiv_html / pdf。
- HttpClient 遵守 `Retry-After`（上限 `fetch.retry_after_max_seconds`），可附加请求头；可选的 `S2_API_KEY` 作为 `x-api-key` 发送。
- 跨标识去重：`items.doi` / `items.arxiv_id`（schema v9），查重顺序为规范 URL → DOI → arXiv id。
- "正文不完整"判定见 `db.INCOMPLETE_SQL`。

## 信源手动维护与手动添加文章（M11，见 ADR 0018）

- 反馈只影响 AI 判断：画像、few-shot、画像修改提案。trust 由用户手动设置；`/sources` 显示各信源的反馈分布，只供参考。低产出停用建议保留，它只看产出。
- `sources_file.py`：按条目文本块追加 / 删除 / 改 `enabled`，保留注释，写入前重新解析校验，原子写。支持 `sources: []`。
- 信源目录：example 中不在当前配置里的条目，可以预览（只解析、不写库）或原样追加（含注释）。
- 没有启用的信源时，`sb fetch` / `sb run` / 首页只给出提示，不抓取、不调用 LLM。
- 手动添加（`sb add`、`/add`，`ops.add_manual`）：
  - 条目归到虚拟信源 `manual`（DB 有 sources 行，enabled = 0，不在 sources.yaml 中），状态为 `manual`，不进 L1 / L2 / 分级 / 预算；
  - 已存在的条目只更新状态与反馈；
  - 准备读 = `later` 反馈，已读 = 读后反馈，已读但未评价时只设置 `read_at`；
  - 含 DOI 的链接先查 Semantic Scholar（有 arXiv 时走 arXiv，有开放获取 PDF 时用 PDF，否则只导入标题 + 摘要）；抓取失败时给出具体原因，可以用粘贴的正文或上传的 PDF 兜底（ADR 0019）。
- RSS 信源主页：配置 > 已记录的 channel link > feed URL 的站点根（托管域名除外）。

## 筛选、信源主页与运维设置（M10，见 ADR 0017）

- 首页与 `/history` 的 `?form=&ctype=` 筛选：
  - 形式由 `web/filters.item_form` 推导（paper / video / blog），类型取 L1 的 content_type；
  - 只影响显示，不改预算与 digest。
- 信源主页：
  - 配置的 `homepage` 优先，否则按类型推导；rss 的 channel `<link>` 在抓取时存入 `sources.homepage`（schema v8）；
  - 只输出 http(s) 链接。
- 配置读取：`settings.yaml` 深合并覆盖在 example 之上；`SB_CONFIG_DIR` / `SB_ENV_FILE` 可覆盖路径。
- `/ops` 设置区：
  - API key：只显示状态与来源；写入 `.env` 时原子写、chmod 600，并更新 `os.environ`；
  - 测试连接：stage PING；
  - 模型 / 后端：只把与 example 不同的键写入 settings.yaml。
- 安全 middleware：Host 白名单（本机地址 + `serve --host`）；修改类请求要求 Origin / Referer 同源（两者都没有时放行）。

## 手动运行与信源产出率（M9，见 ADR 0016）

- 运行方式：LaunchAgent 已安装 = 每日自动，否则手动。
  - `schedule.status / install / uninstall` 由 CLI 与 `/ops` 共用；`SB_LAUNCH_AGENTS_DIR` 可覆盖目录。
  - 有运行在进行时（run.lock 被占用）拒绝改为手动。
- 首页按"今天是否已有 digest"决定状态：
  - 没有：显示"开始今日过滤"（后台任务，完成后 `HX-Refresh`）；
  - 锁被占用：显示"正在运行"；
  - 已有：显示"再运行一次"入口。
- 不限时间窗（`--all-time`）：`ingest.collect` 不截断（仍每源 fetch_limit 条），`run_pipeline(all_time=True)` 让 L0 对新条目 ignore_age。
- 首页的速览与归档折叠为 `<details>`。
- 信源产出率：`db.source_yield` 与 `profile/tune.source_yields`，统计窗口 `personalize.yield_window_days`。
  - 低产出 = 启用、历史覆盖整个窗口、窗口内入库 ≥ `low_yield_min_items`、前排为 0。

## 深度速读与补前置（M8，见 ADR 0015）

- `pipeline/summary.py`：按需的深度速读。
  - 读全文（论文也不截取章节，上限 `summary.max_total_chars`）；超过 `summary.single_max_chars` 时 cheap 分块提要（SUMMARY_MAP）→ strong 汇总（SUMMARY）。
  - 输出 `DeepSummary`：问题与动机、核心方法、关键结果、局限、与已有知识的关系（输入为 profile + `known_knowledge`）、值得精读的章节、前置知识。
  - 缓存在 `item_ai`（kind = summary），不影响分级。
- 补前置：有深度速读时只用速读的前置知识，否则用 L2 的；名字按小写、去首尾空白、去末尾复数 s 去重。
  - wiki 已有的给出链接与掌握度；
  - 没有的用一次 strong 调用（PREREQ）批量生成讲解，缓存为 kind = prereq；
  - 列出库中讲解类条目；
  - "存为概念页"不调用 LLM。
- 入口：
  - CLI：`sb summary` / `sb prereq`；
  - Web：item 页与深读卡片上的"深度速读"按钮（后台任务）、item 页的"补前置"按钮（同步）。
- 编排都在 `ops.py`，CLI 与 Web 共用。按钮旁的费用由 `web/app.CostHints` 按当前模型价格估算。

## 数据模型草案

存储：SQLite 单文件 `data/brain.db`；wiki 为 `data/wiki/` 下的 Markdown。字段为草案，以实现时的 `db.py` 为准（M1 实现 `sources`、`items`，M2 实现 `assessments`、`digests`、`llm_calls`，M3 实现 `feedback` 与 `items.read_at`；schema 版本记录在 `PRAGMA user_version`）。

| 表 | 主要字段 | 引入 |
|---|---|---|
| `sources` | `id`, `type`, `url` / `query`, `trust`, `role`（core / expansion）, `tags`, `max_age_days`, `enabled`, `backfill`；`last_fetch_at / status / added / message`（最近一次抓取，M7）；`homepage`（feed 中读到的主页，M10） | M1（`last_fetch_*` M7 v6，`homepage` M10 v8） |
| `items`（M11：`status = manual` 为手动添加，不进流水线） | `id`, `source_id`, `url`, `url_canonical`（唯一）, `content_hash`, `title`, `author`, `summary`, `content`, `extract_method`（feed / html / arxiv_html / pdf / summary / none / transcript / transcript_ytdlp / no_transcript）, `published_at`, `fetched_at`, `status`, `read_at`, `is_backfill`, `duration_seconds`, `doi`, `arxiv_id` | M1（`read_at` M3，`is_backfill` / `duration_seconds` M5，`doi` / `arxiv_id` M12 v9） |
| `assessments` | `id`, `item_id`, `stage`（L0 / L1 / L2）, `model`, `data`（JSON：L0 `reason`；L1 `relevance / novelty / quality / content_type / refresher_value / topics / one_line_reason`；L2 `tldr / key_points / why_for_you / est_minutes / prerequisites / scores`）, `score`（排序分）, `created_at` | M2 |
| `digests` | `date`（本地日期）, `item_id`, `lane`（must_read / worth_it / refresher / serendipity / fyi / archived / deferred）, `rank`, `est_minutes`（全文）, `budget_minutes`（占用预算，M8）, `is_deep_read`, `deferred_from`（首次顺延日期）, `created_at`；`(date, item_id)` 唯一 | M2（`budget_minutes` M8，schema v7） |
| `item_ai` | `item_id`, `kind`（summary / prereq）, `data`（JSON）, `model`, `created_at`；`(item_id, kind)` 唯一 | M8 |
| `feedback` | `id`, `item_id`, `kind`（M7：later / dismiss / too_easy / gained / too_hard / worthless / clear）, `note`, `ts`；每个条目最新一条为当前状态；读完后四种写 `items.read_at` | M3（kind 取值 M7 修订） |
| `wiki_ingests` | `item_id`（主键）, `ts`, `pages`（JSON：新建 / 更新的 slug） | M6 |
| `digest_concepts` | `date`, `slug`, `title`, `mastery`, `est_minutes`, `related_item_id`, `created_at`；`(date, slug)` 唯一 | M6 |
| `llm_calls` | `id`, `ts`, `backend`, `stage`（L1 / L2 / L2_MAP / PROFILE / WIKI / SUMMARY / SUMMARY_MAP / PREREQ / PING）, `model`, `prompt_tokens`, `cache_hit_tokens`, `cache_miss_tokens`, `completion_tokens`, `cost_usd`（按 config 价格估算，非高峰 × `off_peak_multiplier`）, `is_peak` | M2 |

Wiki 概念页 frontmatter（M6）：`mastery`、`last_reviewed`、`interval_days`、`ease`（SM-2 简化版）、`sources`（来源条目）。

## LLM 后端

本机 Web 可以在设置中选择 ChatGPT 套餐后端，通过官方 Sign in with ChatGPT 保持独立的账号连接。选择与确认绑定账号、模型及后端。接入与存储边界见 ADR 0032。

`llm.backend`（`deepseek` / `chatgpt` / `fake`）是唯一开关，`SB_LLM_BACKEND` 优先，旧键 `wiki_backend: chatgpt` 是兼容别名（ADR 0038）。所有 LLM 路径（每日 `sb run`、材料整理、知识同步、关联整理、深度摘要、前置知识、lint、rewrite、画像更新、来源分析、连接测试）都经 `ops.select_backend` 取同一个后端；失败直接报错，不降级。套餐下 cheap 与 strong 用同一个选定模型，`--model` 可按次指定（ADR 0036）；费用显示「套餐内」，同时给出调用数与 token。资源上限：关联整理预览用 `wiki.plan_max_calls`，`sb run` 用 `run.plan_max_calls`。提案可以用 `--json` 导出，再用 `--compare` 离线对照。

`sb run`（手动、Web 或定时）因 LLM 原因未完成时，数据目录写 `run-alert.json`，Web 每页顶部显示提醒条（原因、未完成阶段、重跑、关闭）；完整成功后清除。见 ADR 0038。

统一接口（M2）：`complete_json(messages, schema, tier="cheap"|"strong") -> (obj, usage)`，以及 `ping()`（M10，测试连接）。默认 DeepSeek（OpenAI 兼容），`fake` 后端用于离线测试。模型名、价格、预算与配额都写在 settings 中（`config/settings.yaml` 深合并覆盖在 example 之上，M10），便于更换。见 ADR 0002。

- 模型分工：cheap 用于 L1 粗筛与长内容分块提要（L2_MAP）；strong 用于 L2 精读、按需精读、wiki ingest、profile 修改提案。两级机制保留，默认两级都用 `deepseek-flash`（ADR 0014）；在 `llm.models.strong` 中可改回 `deepseek-v4-pro`。

- DeepSeek（`llm/deepseek.py`）：openai SDK，`response_format={"type": "json_object"}`，prompt 中含 json 示例；网络错误 / 429 / 5xx 由 SDK 指数退避重试（`llm.max_retries`）；输出用 pydantic 校验，失败重试一次；错误信息中的密钥被替换为 `***`。
- fake（`llm/fake.py`）：按标题关键词（内置 AI infra 关键词 ∪ profile 中的英文词）与标题哈希确定性打分，离线全链路可产出各 lane。
- 输出健壮性（ADR 0011）：推理模型（如 deepseek-v4-pro）的推理 token 计入 `max_tokens`（strong 默认 8192，对 flash 同样适用）；校验失败时重试一次，截断（finish_reason = length）时 `max_tokens` 翻倍（上限 `max_tokens_cap`），并把字段路径级的错误反馈给模型；WikiPlan 宽容解析，单个非法操作只丢弃该操作。
- prompts 在 `src/secondbrain/llm/prompts/*.md`，`{profile}` 与 `{mastery}` 在运行时替换；掌握度表解析失败时提示模型直接参考画像全文。

## 借鉴的原则

- **确定性预过滤**：能用规则解决的（时间窗、关键词、长度、去重）不花 token。
- **LLM 只做判断**：抓取、去重、排序、分级、落盘都是确定性代码；LLM 只输出结构化的打分、理由、估时和总结。
- **推荐必带理由**：每条推荐都有 `one_line_reason` / `why_for_you`，可解释、可反馈。
- **允许空**：某天没有值得推荐的内容就不推，配额与预算是上限而不是目标。
- **意外名额**：保留少量"高质量但低相关"的名额（`lanes.serendipity`，候选含 `role: expansion` 信源），防止信息茧房。
- **熟悉 ≠ 掌握**：不扎实的基础知识值得回炉，用独立的温故栏承载，不与新进展抢名额。
