# Roadmap

每个 milestone：分支 `mN-<name>` → 实现 → 跑通验收命令 → PR → 审阅后 merge。完成后在此勾选并更新 `docs/progress.md`。偏离本计划的取舍写 ADR（`docs/decisions/`）。掌握度 / 温故栏 / 前置知识见 ADR 0003，每日时间预算见 ADR 0004。

## 下一轮：已读快捷捕获、时间回顾与多端准备（ADR 0031）

- [x] 「我读完了」支持链接、论文名、PDF 与正文。作者/版本有歧义时确认，来源取不到保存引用，整理失败不撤销导入或已读。
- [x] 时间回顾按已读登记分组，可回看原材料及已有摘要，并在当日图谱高亮材料与有直接来源依据的知识页。
- [x] 周回顾按实际整理日期显示主题变更、整理材料及旧读；材料详情按共享 Wiki 主题展示相关材料。
- [x] 阅读列表独立进入侧栏，回顾切换概念和材料视图，知识库使用知识页面和关系图谱两个页签。
- [x] 两种回顾统一日期布局，材料标题直达知识页或原文，笔记、导入与维护通过材料详情访问。
- [x] 旧添加页合并到全局入口，批量链接与补正文沿用同一界面。材料存档、同步预览和任务记录各有明确的访问位置。
- [ ] 跨端初期验证移动 Web 与系统分享入口，使用单一权威工作区；身份、API、离线变更和冲突策略独立安排，不同步活 SQLite 文件。

## M17 — 知识组织：主题层与关联整理（ADR 0033）

- [x] 第一块：`topic` 页面类型、成员页 frontmatter 归属与派生成员清单、`sb wiki topic` 命令、体检提示；图谱边带 `kind` 与「关联依据」理由，节点带 `topics`。
- [x] 全库关联整理：模型基于目录（不含正文和个人笔记）提出主题归属、带理由的链接与疑似重复，用户勾选确认后追加写入；单篇整理可共同维护多个已有页面并归入已有主题。
- [x] 知识地图：按主题浏览的显示方式（地图为知识库默认入口、主题页为 hub，图谱为辅助视图）。
- [x] 库内检索与相关性判定：单篇整理的相关页由全文检索召回、cheap 模型逐页判定（ADR 0034）。
- [x] 单篇整理与批次关联维护分层：单篇整理只写内容，主题归属与带理由的关联由“待关联”页的批次维护提案处理（ADR 0035，取代上面“单篇整理可共同维护多个已有页面并归入已有主题”）；自动触发未做。
- [x] 自动关联整理：多样本一致、独立复核、依据原文核对都通过的条目直接写入，每条写入有来源记录，页面改动后复核并可自动撤除；变更记录、整批撤销、单条屏蔽；批量整理材料后自动触发批次维护（ADR 0037）。手动提案流程保留。
- [x] 所有 LLM 路径统一后端（`llm.backend` 单一开关，`wiki_backend` 兼容），`sb run` 失败提醒与重跑，套餐调用上限 `run.plan_max_calls`（ADR 0038）。

## M16 — 学习工作区：阅读登记与数据恢复（ADR 0030）

- [x] 外部导入与已读可以不写笔记、不调用模型；独立可选记录及并发写保护。
- [x] 已读待整理显式选择并按批提交；公开模型输入边界、复用结果、显示失败。
- [x] 完整工作区离线备份与校验恢复；升级中断恢复演练；定时配置固定工作区路径。

Web 图谱独立工作，原生 Obsidian 历史验收缺口保留为可选兼容性验证，不阻塞 Web 发布。

## 当前方向与下一阶段（2026-11-16，ADR 0021）

M0–M12 是已完成的订阅过滤与 wiki 基础。M13–M15 建立统一材料与知识网络；2026-11-17 按 ADR 0022 进一步落为“维护信源 → 主动加入稍后清单 → 外部阅读 → 登记并增量整理知识”。推荐保留为辅助入口。M13、M15 已通过隔离验收；M14 实现与 Web 验收完成，但原生 Obsidian 跨端验收仍有缺口，不能视为整体完成。

只固定架构边界和可观察结果；具体函数签名、表结构、Agent 检索策略、prompt、模型和思考强度由各 milestone 实施时依据现有能力确定，不在本轮提前锁死。

### M13 — 统一材料入口与独立知识整理

- [x] 将 PDF / URL / 文本和订阅结果归入统一材料服务；论文名入口接入同一服务（检索在 M15）。本地 PDF 可独立导入，不再要求先提供一个 URL 作为兜底载体。
- [x] 分离材料身份、导入来源、阅读状态、处理状态与推荐状态；同一材料可有多种来源，不要求真实信源配置或 `manual` 虚拟信源才能存在。
- [x] 复用现有正文提取、DOI/arXiv 去重与补全能力，所有入口共享；保留原文、原文件与可追溯的完整性信息，不把摘要当全文。
- [x] 任意材料可显式编入 wiki，不依赖“有收获”、digest、推荐评分或 L2；已有“有收获”入口可作为快捷操作，但不再是唯一队列。
- [x] 区分原文、机器整理与用户笔记；重复处理不重复创建材料/知识页、不覆盖用户内容，不把已导入/已编入等同于已读/已掌握。
- [x] 迁移已有 items、反馈、wiki 页面与来源引用，保留身份及链接；同步 CLI/Web 调用方并移除被替代的强制耦合，不维持两条独立导入主线。

**关注模块**：`ingest.py`、`ops.py`、`db.py`、`models.py`、`cli.py`、`wiki/`、`pipeline/`、`web/`。以实际依赖调查为准，不预设必须新建模块。

**验收场景**：
- 临时空信源配置、fake LLM：分别独立导入本地 PDF、博客 URL 与粘贴文本；不运行推荐、不提交读后反馈也能完成阅读与 wiki 整理。
- 同一论文用 PDF 与 DOI/arXiv 再次导入，能够确认身份时合并来源、只用更完整正文补全；身份不明时明确提示，不靠标题猜测强合并。
- 未读材料生成知识页后仍未读，概念掌握度不被自动提升；个人笔记在再次处理后保留。
- 在旧库副本上实际迁移：材料、反馈、原文和 wiki 引用仍可打开；订阅采集和可选推荐仍可运行。

### M14 — Wiki 知识网络与浏览主入口

- [x] 将材料库、知识网络与导入提升为主要导航和首页入口；每日推荐作为独立辅助视图保留，无 digest 时也能完整使用。
- [x] 明确材料页、概念页及其稳定身份/链接规则；博客与论文均可关联共同概念，不为每篇博客强造“论文页”。沿用现有实体页，节点类型不随意膨胀。
- [x] Markdown wiki 作为知识内容与链接的事实来源；图谱、反向链接与检索索引可重建，不形成另一份独立编辑的知识库。
- [x] 支持全局概览、以当前节点为中心的局部图、直接邻居的逐步展开，以及名称查找/定位；过滤后保留可理解的空状态。
- [x] 从图节点进入完整页面，从页面查看相关节点、反向链接和材料来源，能够返回或重新定位到图谱；不要求特定面板或点击手势。
- [x] 节点代表可打开的知识/材料页面；普通边仅表示链接。关系说明与来源放在页面中，机器推断与材料陈述可区分；有类型/方向边不作为本轮必需。
- [x] Web 与 Obsidian 使用同一个 vault；外部修改页面内容和链接后可重新索引，图谱与反向链接随之更新。
- [ ] 校验并修复 wikilink、别名、中文标题、相对资源、表格、代码块与论文公式在两端的显示；缺失目标有清楚提示，Web 不能因兼容而放开不安全 HTML。

**关注模块**：`wiki/store.py`、`wiki/ingest.py`、`wiki/graph.py`、`web/` 与现有 wiki prompts。

**验收场景**：
- 用共享概念连接至少一篇论文与一篇博客；实际操作全局图 → 定位节点 → 局部展开 → 页面详情 → 来源/反向链接 → 返回图谱。
- 新增链接、删除链接、重复标题、中文标题/别名、孤立页和空库均有可观察的正确行为；刷新后不丢失持久内容。
- 浏览器在桌面与窄屏实际验证节点、边、长标题、页面正文及公式；不是只检查 JSON 或 HTML 响应。
- 用 Obsidian 打开测试 vault，检查页面跳转、局部/全局图和资源，编辑链接后让 Web 重新索引并核对一致性。若运行环境无法打开 Obsidian，明确记录未完成的验收，不声称完成跨端验证。

**本轮状态**：实现、CLI 与 Web 桌面/窄屏验收已完成；Obsidian 阅读视图仅完成部分验证。发现并修复材料页与独立笔记同名导致的跳转错误后，隔离实例触发钥匙串提示，已停止该实例；修复后 Obsidian 跳转重验、局部/全局图、资源和原生编辑→Web 联动仍未完成。M14 整体保持未完成，不为继续 M15 而虚假勾选跨端验收。

### M15 — 论文名智能导入

- [x] 用户输入完整论文名或“名称 + 作者/年份/会议”等描述即可发起检索，不必先找站点 URL；CLI 与 Web 共用能力，结果走 M13 的材料服务。
- [x] 复用可用学术元数据与公开网页能力，核对候选身份、发现可访问正文，保留论文标识、实际版本、原始地址和获取来源；不要求特定搜索商或 Agent 框架。
- [x] 候选明确时自动导入；歧义时只询问候选选择，找不到或仅有摘要时明确说明，不伪造全文或静默选择错误论文。
- [x] 导入后可直接进入 M14 的材料页与知识整理流程；重试/重复提交不产生重复材料。
- [x] LLM 检索与知识整理保留用量和错误记录、受应用费用限制；不绕过付费墙，不让网页内容授权执行本地命令。

**验收场景**：
- 离线可控候选覆盖准确匹配、同名歧义、无结果、只有摘要、版本不同和已有材料；验证实际导入身份及后续 wiki 链接。
- 在临时目录真实检索并导入一篇 USENIX 论文和一篇 arXiv/ACM 对应论文，记录实际来源与完整性；至少一例从论文名开始走到知识页/图谱。网络、模型或费用条件不足时列明未验证项。
- 扩展课程20篇验收（ADR 0028）：分别记录论文名与主要URL入口、歧义选择、书目/全文/同ID结果；缓存未覆盖的请求不当作公网失败，人工核对不当作自动识别。逐篇结果见 `docs/progress.md`，不因原M15代表性场景通过而宣称20篇均可自动获取。

### 后续收敛 — 可管理知识工作区（ADR 0029）

- [x] 知识资料按论文、文章与网页、视频、其他资料组织，保留统一身份和旧路径，允许人工分类；正常页面隐藏内部数字和重复机器声明。
- [x] 退役掌握度、间隔复习与相关推荐/上下文作用，兴趣画像和阅读状态保留。
- [x] 单页临时语境会话：生成、继续、切页/重启恢复、显式采用、历史回退；保护个人文字和人工关系，真实用量与预算可追溯。
- [x] 阅读、材料、任务、知识页、信源都有对应管理动作；运行/待选任务保护，知识回收可恢复且不被自动整理复活，新会话与版本列表可清理。
- [x] 受限站点失败可补正文/PDF，保留原链接；显式提供内容时不再请求原站，不假称解决403或启用Cookie。
- [x] CLI/Web消费者、实际桌面/390px浏览器与一次隔离真实模型生成/采用/回退已验证，具体命令、失败修复与费用见progress。

可管理知识工作区不增加 embedding。随后图谱仅调整全局 CoSE 和局部跳数分层；页面链接及关系语义不变。M14 原生 Obsidian 未完成验收的状态不变。

### Goal 执行约定

M13 → M14 → M15 按依赖顺序实施；图谱布局、候选检索算法、prompt 和思考强度不是预先指定的方案。实现时优先复用现有能力，保守选择局部细节并记录；改变上述架构边界或扩大任务范围时才回到讨论。

- 在独立 worktree/分支执行，每个完成的 milestone 形成独立提交；本轮不自动推送、创建 PR 或 merge，历史 milestone 的发布流程不构成本次外部发布授权。
- 开发验收使用临时 data/config/.env/LaunchAgents 路径；不修改真实 `data/`、个人信源、密钥或 launchd。live 验收使用已有凭据但不回显，不允许无界付费运行。
- 每阶段更新本文件勾选、`docs/progress.md` 与相关设计/ADR；记录实际命令、结果及未验证部分。不能以静态检查代替 UI 和 Obsidian 验收。
- OMP 的自动审批、时间/费用上限是运行配置，不是应用架构，也不是模型安全审查；启动 Goal 前独立配置，不由任务偷偷放宽权限。

可作为后续 Goal 的任务正文（本次仅记录，不启动）：

```text
按 docs/design.md、ADR 0021 和 docs/roadmap.md 的 M13–M15 顺序实施，
将 Second Brain 主线改为主动导入、阅读整理和 Obsidian 兼容的个人知识网络。
遵守 Goal 执行约定；不要停在后台接口或图谱 JSON，完成 CLI/Web 端到端场景。
复用现有能力，自行确定局部实现、prompt 和模型参数，不扩展未要求的功能。
保护真实数据与个人配置，每阶段验证、更新文档并本地提交；不 push、不创建 PR。
缺少真实网络、LLM 或 Obsidian 条件时完成其余可达工作，明确报告未验证项，
不要把未通过验收的 milestone 标记完成。全部验收完成或仅剩不可达条件后停止。
```

### 阅读流程语义调整（2026-11-17，ADR 0022）

- [x] 信源主页先识别和预览，确认后关注；无可靠订阅时明确为手动浏览。缺少正式配置时默认空关注；ADR 0025 清退临时参考目录，只保留用户主动输入，既有适配规则及已关注来源保持。
- [x] 统一添加 URL / 网站引用 / PDF / 文本 / 论文；主动选文章进入独立稍后清单，记录来源，不自动推荐或批量注入。
- [x] CLI/Web 登记外部阅读、学习笔记和讨论引用，移出清单并自动整理知识；不抓取私密讨论，不要求提交评价。
- [x] 区分未读机器草稿、已登记知识与既有 legacy 页面；正式图谱、复习和已知知识信号默认排除草稿，不自动提升掌握度。
- [x] 输入未变时复用整理，保留预估上限、用量、错误和失败重试；人工固定/禁止/解除关联及原因持久化，后续 AI 遵守约束，个人内容不被覆盖。
- [x] 临时数据完成主页关注→选文→外部阅读登记→网页知识图谱，CLI 无密钥缓存复用；真实模型一次增量整理与人工约束保留验证。
- [x] 旧 schema v11 副本迁移到 v12，材料/反馈/分析/推荐/wiki 记录和 Markdown 原字节保持，最新 later 意图进入独立清单。
- [x] 后续视觉改版：用户确认后按 shadcn/ui 风格统一左侧导航、紧凑列表与表单；支持亮色/暗色/跟随系统，改进网页知识图谱及节点详情。已有流程不变，保留 Jinja2/HTMX/Cytoscape，不接入外部图谱服务。
- [x] 后续来源统一与领域补齐（ADR 0023）：复用已有适配、有界 sitemap index、原位修复/编辑、显示名称、内容领域建议与证据、人工标签保护、紧凑展开列表和参考目录移除/清空。CLI/Web 与隔离验收通过，已关注列表不重建；真实模型分类由用户显式触发，不自动批量计费。
- [x] 后续发现预算与栏目证据（ADR 0024）：独立单响应/总下载预算、超限阶段诊断、RSS分类实际过滤与用户范围确认、Qwen公开Research入口及选文导入；独立数据和浏览器验证，13个用户来源及资料保持，不自动采用更广/更窄来源。
- [x] 主动输入收敛与任务可找回（ADR 0025）：清退临时参考目录、停止新增单站适配、材料状态与学习记录对称、持久任务及论文候选入口、检查修复弹窗、信源列表／封面卡片。隔离副本回归与桌面/390px浏览器验收通过；真实模型未新增调用，M14原生缺口不变。
- [x] 持久工作区与通用公开全文（ADR 0026）：整体迁移真实记录并校验，清退Qwen/HF专用采集，统一全文尝试和实际来源诊断；隔离CLI/Web及窄屏验收通过，不重导用户材料或触发模型费用。
- [x] 材料管理与预览同步（ADR 0027）：可恢复隐藏/回收/恢复、状态筛选和颜色、索引例外标记、知识变更预览/应用及批量已结束历史清理；隔离CLI/Web和桌面/390px验收通过，升级前备份、旧表及知识正文保持，不自动清理用户现有记录。

ADR 0026已按用户授权迁移个人运行位置并调整两项退役配置；ADR 0027部署只新增生命周期表和派生目录更新，实际清理由用户显式触发。没有启动Obsidian、改动原项目.env或launchd，没有推送或创建PR。M14原生验收的未完成状态不变，具体验证见 `docs/progress.md`。


---

## M0 — 仓库与骨架

- [x] `git init`（main）、remote、`.gitignore`
- [x] `pyproject.toml`（uv，src 布局；typer、httpx、pyyaml、pydantic；dev：pytest、ruff）+ `uv.lock`
- [x] 包骨架 + `sb --help`、`sb doctor`（Python 版本、config 文件、data 目录可写、LLM key 只报已设置 / 未设置）
- [x] 文档：`CLAUDE.md`、`README.md`、`docs/design.md`、`docs/roadmap.md`、`docs/progress.md`、ADR 0001 / 0002
- [x] `.env.example`、`config/*.example.*`
- [x] 首个提交推送到 `origin/main`

**模块**：根目录配置、`src/secondbrain/cli.py`、`config.py`、`docs/`

**验收**
```bash
uv sync
uv run sb --help
uv run sb doctor
uv run pytest -q
uv run ruff check .
git log --oneline -1 && git remote -v && git status --short   # 干净、remote 正确
git ls-remote origin main                                       # 已推送
```

## M1 — 采集层（博客 RSS/Atom、arXiv、HF Daily Papers）

- [x] `config/sources.yaml` schema：`id, type(rss|arxiv|hf_papers|youtube), url/query, trust(1–5), role(core|expansion), tags, max_age_days, enabled, backfill(默认 false), needs_scraper(默认 false)`
  - `role: expansion` 的信源只进入"意外"栏（serendipity）候选池
  - `backfill`：经典回补开关，M1 只解析字段，M5 实现（ADR 0004）
  - 无 RSS 的站点标注 `needs_scraper`，M1 记录为待支持，不阻塞
- [x] 种子信源清单（`config/sources.example.yaml`，URL 标 `# TODO verify` 的由 M1 实测确认）；trust 建议：个人一线博客与 infra 博客 5，实验室官方与论文 4，newsletter 3，expansion 3
  - core / 推理 infra：vLLM blog、LMSYS / SGLang blog、PyTorch blog、Horace He、Tri Dao、Hazy Research、Tim Dettmers、Chips and Cheese
  - core / 分布式系统：Marc Brooker、Murat Demirbas（metadata blog）、Aphyr / Jepsen、Martin Kleppmann
  - core / LLM 与研究：Karpathy（karpathy.github.io 与 karpathy.bearblog.dev）、Lilian Weng、Sebastian Raschka（Ahead of AI）、Chip Huyen、colah、Nathan Lambert（Interconnects）、HF Blog
  - core / harness：Anthropic Engineering blog、Simon Willison、Hamel Husain、Eugene Yan
  - core / 实验室官方：OpenAI、Anthropic、Google DeepMind、Meta AI、Qwen、DeepSeek（无 RSS 的标 `needs_scraper`）
  - core / 论文：HF Daily Papers、arXiv cs.CL / cs.LG / cs.DC（关键词：inference, serving, kv cache, speculative decoding, quantization, parallelism, attention, agent）
  - core / newsletter：Import AI、Latent Space
  - expansion / 工程哲学与理性思考：LessWrong（curated）、Alignment Forum、Gwern、Dan Luu、Hillel Wayne
  - 视频（M5 才启用，`enabled: false`）：Karpathy YouTube、Stanford CS25 / CS336 等课程、GPU MODE 讲座、Dwarkesh Podcast；expansion：音乐理论频道（如 Adam Neely）
- [x] `db.py`：建表 `sources, items`（`url_canonical` 唯一、`content_hash`、`published_at`、`fetched_at`、`title/author/summary/content`、`status`）；简单 schema 版本号迁移
- [x] `sources/*`：feedparser（新增依赖）解析 RSS/Atom；arXiv 官方 API（Atom）；HF Daily Papers 公开 API / 页面
- [x] `extract/html.py`：trafilatura（新增依赖）正文提取；`extract/pdf.py`：优先 arXiv HTML 版，退回 PDF 文本（pypdf）
- [x] 去重：URL 规范化 + content hash；httpx 超时、重试、礼貌 UA（通用客户端名，不含个人邮箱）
- [x] CLI：`sb sources list`、`sb fetch [--source ID] [--limit N]`、`sb items list [--since 2d] [--source ID]`

**模块**：`sources/`、`extract/`、`db.py`、`models.py`、`cli.py`

**验收**
```bash
uv run pytest -q tests/test_sources.py tests/test_extract.py tests/test_dedupe.py   # 基于 fixtures 离线
uv run sb sources list                          # 列出示例信源
uv run sb fetch --limit 20                      # 真实网络：新增 >0 条，逐源打印成功/失败
                                                # 每个启用信源 fetch 成功或给出明确失败原因
                                                # （无 RSS 的站点记录为待 M5/抓取支持，不阻塞）
uv run sb fetch --limit 20                      # 再跑一次：新增 0 条（去重生效）
uv run sb items list --since 7d | head
```

## M2 — LLM 后端 + 分层过滤流水线 + 分级

- [x] `llm/base.py`：`complete_json(messages, schema, tier="cheap"|"strong") -> (obj, usage)`
- [x] `llm/deepseek.py`：openai SDK、JSON 模式、重试、schema 校验失败重试一次
- [x] `llm/fake.py`：按 fixture / 规则返回确定性结果
- [x] `llm/usage.py`：`llm_calls` 表记录模型、tokens（含 cache hit）、按 config 价格估算 $
- [x] `profile.md`：首次运行从 `config/profile.example.md` 复制到 `data/profile.md`
- [x] L0 规则（零 token）：时间窗、include / exclude 关键词、最短长度、已处理跳过
- [x] 读取 profile 中的领域掌握度表（`陌生 / 接触过 / 想回炉 / 扎实`，ADR 0003）
- [x] L1 粗筛（cheap 模型，批量 ~10 条 / 调用，profile 放 system 前缀以吃缓存）：输出 `relevance, novelty, quality (0–10), content_type(frontier|explainer|survey|tutorial|opinion), refresher_value (0–10), topics[], one_line_reason`；"接触过 / 想回炉"领域的好 explainer / survey 加分，"扎实"领域只推 frontier；分数 × 信源 trust 取 top-N 进 L2
- [x] L2 精读（strong 模型）：全文截断（论文取 abstract + intro + conclusion，上限可配，默认 ~24k token），输出中文 `tldr, key_points[], why_for_you(两句), est_minutes, prerequisites[], scores`
- [x] `tiering.py`（纯代码）：以每日时间预算为主约束（`daily_budget_minutes`，默认 105，ADR 0004），条数配额为上限；lanes：`must_read / worth_it / refresher(温故) / serendipity / fyi / archived`；refresher 默认 1–2 条且不占 must_read 名额；serendipity 只从高质量低相关或 `role: expansion` 候选中选；允许为空
- [x] 深读标记：`est_minutes` > 预算 × `deep_read_ratio`（默认 0.6）的条目标"深读"，可顺延到预算有余的日子
- [x] 积压：未读 must_read 计入积压，超过 `backlog_max_days`（默认 3）天降级到 fyi
- [x] 表：`assessments`、`digests`
- [x] CLI：`sb run [--limit N] [--no-fetch]`、`sb digest show [--date]`、`sb usage [--since 7d]`
- [x] prompts 放 `llm/prompts/*.md`

**模块**：`llm/`、`pipeline/`、`db.py`、`cli.py`、`config/settings.example.yaml`

**验收**
```bash
uv run pytest -q tests/test_tiering.py tests/test_pipeline_fake.py tests/test_llm_deepseek_parse.py  # 离线
# test_tiering 至少覆盖：总 est_minutes ≤ 预算；想回炉领域的 explainer 进入 refresher 栏；
#                        超过预算 60% 的条目被标"深读"；积压超期降级到 fyi
SB_LLM_BACKEND=fake uv run sb run --limit 30 && uv run sb digest show           # 离线全链路
uv run sb run --limit 30          # 真实 DeepSeek（需 .env 中 DEEPSEEK_API_KEY）
uv run sb digest show             # 中文分级输出，每条带理由与 est_minutes；must_read ≤3；总耗时 ≤ 预算
uv run sb usage --since 1d        # 本次 token 与估算费用
```

## M3 — 本地 Web UI + 反馈采集 + 定时运行

- [x] `web/app.py`（FastAPI + Jinja2 + uvicorn，新增依赖；HTMX 固定版本 vendored 到 static）
- [x] `/` 今日 digest（按 lane 分组：TL;DR、理由、信源、原文链接、est_minutes、"深读"标记）
- [x] 页面显示今日预算进度条（已选条目总 est_minutes / `daily_budget_minutes`）与积压数量
- [x] 前置知识提示：L2 `prerequisites[]` 命中用户不扎实的领域 / 概念时显示"建议先回炉：[[概念]]"
- [x] `/item/{id}` 详情（key points、L1 / L2 评分、prerequisites、原文）
- [x] `/history` 按日期浏览
- [x] HTMX 反馈按钮：👍 / 👎 / 已读 / 稍后读 / 学了 / 需要回炉 / 已扎实 → `POST /feedback`，写 `feedback` 表（item_id, kind, ts, note）
- [x] `sb serve [--port 8000]`
- [x] `sb schedule install`（macOS launchd plist，每日跑 `sb run`，默认 DeepSeek 非高峰时段）/ `sb schedule uninstall`；文档说明 cron 替代方案

**模块**：`web/`、`db.py`（feedback 表）、`cli.py`

**验收**
```bash
uv run pytest -q tests/test_web.py        # TestClient：首页 200、含条目；POST /feedback 写入成功
uv run sb serve --port 8000 &
curl -s localhost:8000/ | grep -c 'data-item-id'     # > 0
curl -s localhost:8000/ | grep -c 'data-budget'      # > 0（预算进度条存在）
curl -s -X POST localhost:8000/feedback -d 'item_id=1&kind=up' -o /dev/null -w '%{http_code}'   # 200
uv run sb schedule install --dry-run      # 打印将写入的 plist
```
（另用浏览器实际点按钮验证一遍。）

## M4 — 个性化与记忆

- [x] profile 结构化：Markdown 掌握度表格（领域 | 掌握度 | 优先级 | 说明）由代码解析，格式错误时给出明确提示
- [x] `profile/feedback.py`：汇总近期反馈（喜欢 / 不喜欢 / 学了 / 需要回炉 / 已扎实的标题、标签、信源）
- [x] L1 prompt 注入：profile.md + 最近 N 条正 / 负反馈样例（few-shot）
- [x] `profile/rewrite.py`：`sb profile update` 用 strong 模型提出 profile.md 修改（含依据"需要回炉 / 已扎实"等反馈调整掌握度的建议），输出 diff，`--apply` 才写入，旧版本存 `data/profile_history/`
- [x] 信源信任建议：按 👍 / 👎 比例建议 trust 调整（`sb sources tune --apply` 才改）
- [x] Web：`/profile` 查看 / 编辑 profile.md，查看并应用 LLM 修改提案

**模块**：`profile/`、`pipeline/l1_screen.py`、`web/`、`cli.py`

**验收**
```bash
uv run pytest -q tests/test_profile.py    # 掌握度表解析；fake 反馈 → 生成 diff（含掌握度调整）；L1 prompt 含反馈样例
uv run sb profile update --dry-run        # 打印 profile diff，不写文件
uv run sb profile update --apply && ls data/profile_history/
uv run sb sources tune                    # 打印信任度调整建议
```

## M5 — 视频讲座与长内容

- [x] 新信源类型 `youtube`（频道 RSS：`https://www.youtube.com/feeds/videos.xml?channel_id=...`）
- [x] `extract/transcript.py`：优先 youtube-transcript-api，退回 yt-dlp 字幕（新增依赖，说明理由）；保留时间戳
- [x] 长内容 L2 分块 map-reduce 总结（块大小可配），视频 key points 带时间戳链接
- [x] UI：未进入 L2 的条目提供"按需精读"按钮（触发单条 L2）
- [x] 经典回补：`backfill: true` 的信源抓取历史归档中的经典文章，进入"温故 / 补课"池，按每日限额慢速释放（ADR 0004）

**模块**：`sources/youtube.py`、`extract/transcript.py`、`pipeline/l2_deep.py`、`web/`

**验收**
```bash
uv run pytest -q tests/test_youtube.py tests/test_longform.py   # fixture 字幕 + fake LLM
uv run sb fetch --source <示例 youtube 源 id> --limit 2         # 真实拉取并有 transcript
uv run sb deep <item_id>                                        # 单条精读，输出带时间戳要点
uv run pytest -q tests/test_backfill.py                         # fixture 归档：回补条目按每日限额进入补课池
```

## M6 — 知识 Wiki（LLM-Wiki 闭环）

> 历史阶段记录：其中掌握度、到期复习及相应CLI/推荐作用已按ADR 0029清退，以下旧验收命令不代表当前支持接口。

- [x] `data/wiki/`：`index.md`（目录 + 一行摘要）、`log.md`（只追加，`## [date] ingest | Title`）、`pages/{concepts,entities,papers}/*.md`，`[[wikilink]]`，YAML frontmatter；原文存 `data/raw/` 并链接回去
- [x] `wiki/ingest.py`：`sb wiki ingest <item_id>` / `--pending`；LLM 读条目 + index.md + 相关页面，输出结构化"页面新建 / 更新"操作，由代码落盘（LLM 不直接写文件）
- [x] `wiki/lint.py`：`sb wiki lint`：孤立页、断链、缺失概念页、可能矛盾（LLM 辅助）
- [x] 闭环：L1 prompt 注入 index.md 相关条目及其 mastery 作为"已知知识"→ 扎实的概念降低入门讲解的 novelty，不扎实的概念提高讲解类内容的 refresher_value，与已知概念相关的新进展加分（ADR 0003）
- [x] 复习调度：概念页 frontmatter 记录 `mastery`、`last_reviewed`、`interval`（SM-2 简化版）；`sb wiki due` 列出到期概念；到期概念进入温故栏，若近期采集到讲该概念的好文则一起推
- [x] 复习按钮："还记得 / 模糊 / 忘了"调整 interval 与 mastery
- [x] L2 `prerequisites[]` 与 wiki 概念页匹配，用于前置知识提示
- [x] Web：`/wiki` 浏览页面与 index（关系图未做，见 Backlog "wiki 图谱可视化增强"）

**模块**：`wiki/`、`pipeline/l1_screen.py`、`web/`、`cli.py`

**验收**
```bash
uv run pytest -q tests/test_wiki.py       # fake LLM：ingest 生成页面 + 更新 index/log；lint 能发现断链；复习按钮正确调整 interval
uv run sb wiki due                        # 列出到期复习的概念
uv run sb wiki ingest --pending           # 真实：把"学了"的条目编译进 wiki
cat data/wiki/index.md && tail -5 data/wiki/log.md
uv run sb wiki lint
```

## M7 — 反馈语义与 Web 运维（ADR 0013）

- [x] 文章反馈改为两组：读之前（稍后读 / 不感兴趣）、读完后（太浅 / 有收获 / 太难 / 没价值）；当前状态 = 最新一次点击，再点高亮按钮 = 撤销（记录 `clear`）；按钮高亮当前状态并有 title 说明
- [x] 稍后读进入 `/later`（首页显示"稍后再看：N 条"），不计入积压、不降级；不感兴趣移出积压；读完后四种设置 `read_at`
- [x] L1：正例有收获、反例不感兴趣 / 没价值、校准样例太浅 / 太难；近期"太难"条目的前置知识注入 L1 user 消息（`personalize.too_hard_prereq_max_chars`）
- [x] profile 证据规则：升级需要太浅；有收获只能用于 陌生 → 接触过；降级需要太难；每次最多一级
- [x] sources tune：有收获为正，不感兴趣 / 没价值为负
- [x] wiki：`--pending` = 当前状态为有收获；新概念页从"接触过"起步、首次复习间隔 `wiki.first_review_days`；复习新增"需要回炉 / 已扎实"（`wiki.mastered_interval_days`）
- [x] 后台任务（线程注册表 + HTMX 2 秒轮询）；`sb run` 与 Web"立即运行"共用 `data/run.lock`（fcntl.flock）
- [x] 首页"待编进 wiki：N 条" + 后台 ingest；`/wiki` 体检按钮、到期复习、图谱入口
- [x] `/ops`：今天 / 近 7 天用量，立即运行（高峰提示与费用倍率），信源 trust 建议与应用，画像入口
- [x] `/sources`：列表（最近抓取结果、入库数、正 / 负反馈数；schema v6），试抓预览后添加，启用 / 停用，删除二次确认；写入 `config/sources.yaml`（原子写，注释不保留）
- [x] `/wiki/graph` + `/wiki/graph.json`（Cytoscape.js 3.34.4 vendored）：颜色 = 掌握度，到期高亮，大小 ~ 度数，类型 / 掌握度筛选
- [x] 原文目录移到 `data/wiki/raw`，页面链接 `../../raw/<id>.md`；lint / index / 图谱忽略 raw/；README 增加 Obsidian 说明

**模块**：`db.py`、`profile/`、`wiki/`（`graph.py`）、`ops.py`、`web/`（`tasks.py`）、`cli.py`

**验收**（临时目录，fake LLM，端口 8765，不碰默认 data/）
```bash
uv run pytest -q tests/test_feedback.py tests/test_ops.py tests/test_sources_web.py tests/test_graph.py
export SB_DATA_DIR=$(mktemp -d) SB_LLM_BACKEND=fake
uv run sb fetch --source lmsys-sglang-blog --limit 5 && uv run sb run --no-fetch
uv run sb serve --port 8765 &
sleep 3
curl -s 127.0.0.1:8765/ | grep -c '读完后'                       # 首页每条都有两组反馈按钮
ITEM=$(sqlite3 "$SB_DATA_DIR/brain.db" "SELECT item_id FROM digests LIMIT 1")
curl -s -X POST 127.0.0.1:8765/feedback -d item_id=$ITEM -d kind=gained | grep -o '已记录：有收获'
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT read_at FROM items WHERE id = $ITEM"   # 已设置
curl -s 127.0.0.1:8765/ | grep -o '稍后再看：[0-9]* 条'
curl -s 127.0.0.1:8765/later | grep -o '<h1>稍后再看'
curl -s 127.0.0.1:8765/ops | grep -o '立即运行' | head -1
curl -s 127.0.0.1:8765/sources | grep -o 'data-source="lmsys-sglang-blog"'
curl -s -X POST 127.0.0.1:8765/tasks/wiki_ingest > /dev/null; sleep 3
curl -s 127.0.0.1:8765/tasks/wiki_ingest | grep -o 'data-task-status="done"'
curl -s 127.0.0.1:8765/wiki/graph.json | python3 -c "import json, sys; g = json.load(sys.stdin); print(len(g['nodes']), 'nodes', len(g['edges']), 'edges')"
uv run python -c "import time; from secondbrain import ops; lock = ops.run_lock(); lock.__enter__(); time.sleep(15)" &
sleep 3; uv run sb run --no-fetch; echo "exit=$?"                # 锁冲突：被拒绝，exit=1
kill %1 %2 2> /dev/null                                           # 停掉 8765 的服务与持锁进程
```

## M8 — 深度速读与前置知识（ADR 0015）

- [x] 深读条目按速读时间计入预算：`deep_summary_minutes`（默认 15）；`digests.budget_minutes`（schema v7，旧行取 est_minutes）；"今日已排"、同日多次 run、`sb digest show` 都按占用预算算；卡片显示"速读约 15 分钟 · 全文约 90 分钟"；速读时间也放不下才顺延
- [x] 深度速读：读全文（上限 `summary.max_total_chars`），长内容 cheap 分块提要（SUMMARY_MAP）→ strong 汇总（SUMMARY）；输出问题与动机、核心方法、关键结果、局限、与已有知识的关系、值得精读的章节、前置知识；视频保留时间戳；结果缓存在 `item_ai`，重新生成需确认
- [x] 入口：`sb summary <id> [--force]`；item 详情页与深读卡片上的"深度速读"按钮（后台任务 + 轮询），按钮旁显示耗时与费用区间
- [x] 补前置：有速读时只用速读的前置知识，否则用 L2 的（名字轻量归一后去重）；wiki 已有 → 链接 + 掌握度；没有 → 一次 strong 调用批量生成简短讲解（PREREQ，缓存）；列出库中最多 3 条 explainer / survey / tutorial；"存为概念页"不调用 LLM（mastery 陌生，首次复习间隔 `wiki.first_review_days`）；`sb prereq <id> [--force]`
- [x] 按钮旁的费用提示改为按当前模型价格估算（非高峰 – 高峰区间）

**模块**：`pipeline/summary.py`、`pipeline/tiering.py`、`ops.py`、`db.py`、`web/`、`cli.py`

**验收**（临时目录，fake LLM，端口 8765，不碰默认 data/）
```bash
uv run pytest -q tests/test_summary.py tests/test_budget.py tests/test_tiering.py
export SB_DATA_DIR=$(mktemp -d) SB_LLM_BACKEND=fake
uv run sb fetch --source lmsys-sglang-blog --limit 5 && uv run sb run --no-fetch
# 预算：3 篇 90 分钟的深读都放进必读，各占 15 分钟
uv run python -c "from datetime import date; from secondbrain.models import FilterSettings; from secondbrain.pipeline.tiering import Candidate, tier; print([(p.lane, p.est_minutes, p.budget) for p in tier([Candidate(i, 9, 8, 8, 7, 2, 'frontier', 'core', 90, True) for i in (1, 2, 3)], FilterSettings(), date.today())])"
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT SUM(budget_minutes) FROM digests WHERE lane IN ('must_read', 'worth_it', 'refresher', 'serendipity')"   # 与 sb run 输出的"今日已排"一致
ITEM=$(sqlite3 "$SB_DATA_DIR/brain.db" "SELECT item_id FROM digests WHERE lane = 'must_read' LIMIT 1")
uv run sb summary $ITEM | head -12
uv run sb summary $ITEM | tail -1                                  # 第二次读缓存
uv run sb prereq $ITEM
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT stage, COUNT(*) FROM llm_calls WHERE stage IN ('SUMMARY', 'SUMMARY_MAP', 'PREREQ') GROUP BY stage"
uv run sb serve --port 8765 &
sleep 3
curl -s 127.0.0.1:8765/item/$ITEM | grep -o '<h2>深度速读</h2>\|<h2>补前置</h2>\|（非高峰）' | sort | uniq -c
curl -s -X POST 127.0.0.1:8765/summary/$ITEM > /dev/null; sleep 2
curl -s 127.0.0.1:8765/tasks/summary-$ITEM | grep -o 'data-task-status="done"'
curl -s -X POST 127.0.0.1:8765/prereq/$ITEM | grep -o 'AI 生成\|wiki 已有' | sort | uniq -c
NAME=$(sqlite3 "$SB_DATA_DIR/brain.db" "SELECT key FROM item_ai, json_each(item_ai.data, '$.explanations') WHERE item_id = $ITEM AND kind = 'prereq' LIMIT 1")
curl -s -X POST 127.0.0.1:8765/prereq/$ITEM/save --data-urlencode "name=$NAME" | grep -o '已存为概念页'
curl -s 127.0.0.1:8765/ops | grep -o 'SUMMARY' | head -1
kill %1
```

## M9 — 手动运行与信源产出率（ADR 0016）

- [x] 运行方式开关：定时任务装了 = 每天 HH:MM 自动，没装 = 手动；`/ops` 显示模式与 LaunchAgent 是否已加载，"改为手动 / 开启每日自动"按钮需确认并提示高峰；有运行在进行时拒绝改为手动；`SB_LAUNCH_AGENTS_DIR` 可覆盖目录（测试用临时目录）
- [x] 首页"开始今日过滤"：今天还没有 digest 时显示按钮与耗时 / 费用说明；后台运行并轮询，完成后整页刷新；锁被占用（含定时任务）时显示"正在运行"；今天已运行过时只留"再运行一次"入口
- [x] 不限时间窗：`sb run --all-time`、首页与 `/ops` 勾选项；collect 不按 max_age_days 截断（仍每源最新 fetch_limit 条再去重），L0 对新条目 ignore_age；预算、lane、`run.max_cost_usd` 不变
- [x] 速览与归档默认折叠为 `<details>`（"速览（N 条）"），折叠区域内反馈按钮可用
- [x] 信源产出率：`/sources` 显示近 30 天入库 / 精读 / 前排 / 正 / 负；入库 ≥ 5 但前排为 0（且历史覆盖整个窗口）标记"低产出，建议停用"并给停用按钮；`sb sources tune` 只读列出

**模块**：`ingest.py`、`pipeline/run.py`、`ops.py`、`schedule.py`、`profile/tune.py`、`db.py`、`web/`、`cli.py`

**验收**（临时目录，fake LLM，端口 8765，临时 LaunchAgents 目录，不碰默认 data/ 与真实 launchctl）
```bash
uv run pytest -q tests/test_manual_run.py
export SB_DATA_DIR=$(mktemp -d) SB_LLM_BACKEND=fake SB_LAUNCH_AGENTS_DIR=$(mktemp -d)
uv run sb fetch --source lmsys-sglang-blog --limit 5
uv run sb serve --port 8765 &
sleep 3
curl -s 127.0.0.1:8765/ | grep -o 'data-run-state="[a-z]*"\|开始今日过滤\|不限时间窗（只去重）' | sort | uniq -c
uv run python -c "import time; from secondbrain import ops; lock = ops.run_lock(); lock.__enter__(); time.sleep(12)" &
sleep 3
curl -s 127.0.0.1:8765/ | grep -o 'data-run-state="[a-z]*"'                 # running
curl -s -X POST 127.0.0.1:8765/tasks/run | grep -o '已有 sb run 在运行'
uv run sb run --no-fetch; echo "exit=$?"                                      # 锁冲突：exit=1
wait %2
# 不限时间窗：把 1 条改成 2024 年发布，先按时间窗跑，再重置为 new 用 --all-time 跑
sqlite3 "$SB_DATA_DIR/brain.db" "UPDATE items SET published_at = '2024-01-01T00:00:00Z' WHERE id = 1"
uv run sb run --no-fetch | grep 'L0：'
sqlite3 "$SB_DATA_DIR/brain.db" "UPDATE items SET status = 'new' WHERE id = 1"
uv run sb run --no-fetch --all-time | grep '不限时间窗\|L0：\|L1：'
curl -s 127.0.0.1:8765/ | grep -o 'data-run-state="[a-z]*"\|再运行一次\|<summary><h2>[^<]*</h2></summary>'
curl -s 127.0.0.1:8765/ops | grep -o 'data-mode="[a-z]*"\|当前：<b>[^<]*</b>\|name="all_time"'
curl -s 127.0.0.1:8765/sources | grep -o 'data-source="lmsys-sglang-blog"\|近 30 天产出\|data-yield="[0-9/]*"' | head -4
uv run sb sources tune | grep '低产出'
kill %1
```

## M10 — 筛选、信源主页与运维设置（ADR 0017）

- [x] 首页与 `/history` 按形式（论文 / 博客 / 视频，代码推导）与类型（L1 content_type）筛选：`?form=&ctype=` chip 链接，不用 JS；只影响显示，lane 计数按筛选结果，被筛空显示空状态
- [x] 信源主页：配置 `homepage` 优先，否则按类型推导（rss 的 channel `<link>` 存入 `sources.homepage`，schema v8）；只输出 http(s)，`rel="noopener noreferrer"`；"进入前排"改为"进入推荐"并加 tooltip
- [x] settings 深合并：`config/settings.yaml` 覆盖在 example 之上；`SB_CONFIG_DIR` / `SB_ENV_FILE` 可覆盖路径
- [x] `/ops` 设置：API key 状态与来源（不回显）、写入 / 清除 `.env`（原子写、chmod 600、立即生效；环境变量优先时提示）、测试连接（PING）、cheap / strong / backend 选择（只写改动的键，可恢复默认）
- [x] CSRF / Host middleware：Host 白名单；修改类请求的 Origin / Referer 必须同源，两者都没有时放行

**模块**：`config.py`、`web/filters.py`、`sources/homepage.py`、`ops.py`、`llm/`、`web/`

**验收**（临时目录：data、config、.env、LaunchAgents 都不碰真实路径；fake LLM；端口 8765）
```bash
uv run pytest -q tests/test_m10.py
T=$(mktemp -d); mkdir -p "$T/config" "$T/data"; cp config/*.example.* "$T/config/"
export SB_CONFIG_DIR="$T/config" SB_ENV_FILE="$T/.env" SB_DATA_DIR="$T/data" SB_LLM_BACKEND=fake SB_LAUNCH_AGENTS_DIR="$T/agents"
uv run sb fetch --source lmsys-sglang-blog --limit 3 && uv run sb run --no-fetch | tail -2
uv run sb serve --port 8765 &
sleep 3
curl -s '127.0.0.1:8765/?form=blog' | grep -o 'class="chip on" href="[^"]*"'
curl -s '127.0.0.1:8765/?form=blog' | grep -c 'class="entry lane-'           # 博客条目都在
curl -s '127.0.0.1:8765/?form=paper' | grep -c 'class="entry lane-'          # 0：被筛空
curl -s '127.0.0.1:8765/history?ctype=explainer' | grep -o 'chip on" href="/history?ctype=explainer"'
curl -s 127.0.0.1:8765/sources | grep -o '<a href="https://lmsys.org/" target="_blank" rel="noopener noreferrer"\|>进入推荐' | sort | uniq -c
curl -s -X POST 127.0.0.1:8765/ops/settings/key --data-urlencode 'value=sk-demo-not-real' | grep -o '已设置\|sk-demo'
stat -f '%Lp' "$T/.env"                                                     # 600
curl -s 127.0.0.1:8765/ops | grep -o '来源：.env\|sk-demo'
curl -s -X POST 127.0.0.1:8765/ops/settings/ping | grep -o '连接正常[^<]*'
curl -s -X POST 127.0.0.1:8765/ops/settings/models -d cheap=deepseek-flash -d strong=deepseek-v4-pro -d backend=deepseek | grep -o '已保存\|SB_LLM_BACKEND 已设置'
cat "$T/config/settings.yaml"                                               # 只有改动的键
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: http://evil.example' 127.0.0.1:8765/ops/settings/ping     # 403
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Origin: http://127.0.0.1:8765' 127.0.0.1:8765/ops/settings/ping  # 200
curl -s -o /dev/null -w '%{http_code}\n' -X POST 127.0.0.1:8765/ops/settings/ping                                      # 200：无头放行
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: evil.example' 127.0.0.1:8765/                                      # 403
kill %1
```

## M11 — 信源手动维护与手动添加文章（ADR 0018）

- [x] 反馈与 trust 解耦：删除 trust 建议与写入（`sb sources tune --apply`、`/ops` 应用按钮与路由、`tune_*` 设置）；`sb sources tune` 改为只读统计；`/sources` 显示各信源反馈分布（纯参考）
- [x] `config/sources.yaml` 按条目文本块追加 / 删除 / 改 enabled，保留注释与格式；支持 `sources: []`
- [x] 信源目录：列出 example 中未添加的信源（主页、论文类标记），可预览（最新约 10 条，不写库、不调用 LLM）、原样追加；已配置的信源也可预览
- [x] 空信源：`sb fetch` / `sb run` / 首页给出"去 /sources 添加"的提示，不报错、不调用 LLM；首页、/sources、/ops 正常渲染
- [x] 手动添加文章：`sb add` 与 `/add`（批量、后台逐个处理、结果为新增 / 已存在 / 失败）；虚拟信源 `manual`、状态 `manual`，不进 L1 / L2 / 分级 / 预算；准备读 = later，已读 = 读后反馈或"已读、无评价"（只设 read_at）；可选正文粘贴；"已读 + 有收获"可直接编入 wiki

**模块**：`profile/tune.py`、`sources_file.py`、`ops.py`、`db.py`、`config.py`、`web/`、`cli.py`

**验收**（临时目录：data、config、.env、LaunchAgents 都不碰真实路径；fake LLM；端口 8765；`sb add` 与预览需要网络）
```bash
uv run pytest -q tests/test_sources_catalog.py tests/test_manual_add.py
T=$(mktemp -d); mkdir -p "$T/config" "$T/data"; cp config/*.example.* "$T/config/"
export SB_CONFIG_DIR="$T/config" SB_ENV_FILE="$T/.env" SB_DATA_DIR="$T/data" SB_LLM_BACKEND=fake SB_LAUNCH_AGENTS_DIR="$T/agents"
printf '# 我的信源\nsources: []\n' > "$T/config/sources.yaml"
uv run sb fetch; uv run sb run | tail -1                                       # 空信源：友好提示
uv run sb sources tune
uv run sb serve --port 8765 &
sleep 3
curl -s 127.0.0.1:8765/ | grep -o '还没有启用的信源'
curl -s 127.0.0.1:8765/sources | grep -c 'data-catalog='                        # 目录中全部 example 信源
curl -s -X POST 127.0.0.1:8765/sources/lmsys-sglang-blog/peek | grep -o '解析到 [0-9]* 条'
curl -s -o /dev/null -w '%{http_code}\n' -X POST 127.0.0.1:8765/sources/catalog/lmsys-sglang-blog/add   # 303
cat "$T/config/sources.yaml"                                                    # 头部注释保留，条目原样追加
curl -s -o /dev/null -X POST 127.0.0.1:8765/sources/lmsys-sglang-blog/toggle; grep 'enabled' "$T/config/sources.yaml"
curl -s 127.0.0.1:8765/ops | grep -c '/ops/tune'                                # 0：trust 建议已删除
uv run sb add https://www.lmsys.org/blog/2026-11-02-hicache-distributed-serving --read --feedback gained
uv run sb add https://www.lmsys.org/blog/2026-11-02-hicache-distributed-serving --read --feedback gained | tail -1   # 已存在：只更新状态
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT id, source_id, status, read_at IS NOT NULL FROM items"
curl -s -X POST 127.0.0.1:8765/add --data-urlencode "urls=https://www.lmsys.org/blog/2026-10-26-cf-security
https://nonexistent.invalid/x" -d state=later > /dev/null; sleep 6
curl -s 127.0.0.1:8765/tasks/manual_add | grep -o 'data-add-status="[^"]*"'
curl -s 127.0.0.1:8765/later | grep -c 'data-item-id='
curl -s 127.0.0.1:8765/ | grep -o 'data-to-ingest="[0-9]*"'                     # 有收获的手动条目待编入
kill %1
```

## M12 — html_index 信源与论文导入增强（ADR 0020）

- [x] 信源目录每个条目写明确的 `homepage`（博客列表页 / 频道页，逐个实测）
- [x] 新信源类型 `html_index`：解析列表页 `<a href>`，绝对化后按 `url_pattern` 过滤、去重、保持顺序，可选 `max_links`；列表页结构化日期优先，其次正文页 meta；预览、主页兜底、产出率都支持；目录新增 `sglang-blog`
- [x] 手动导入：`citation_pdf_url` 优先下载 PDF，citation_* meta 补元数据；DOI 查询 S2 后用 Crossref 兜底（JATS 摘要、PDF 链接）；Retry-After（上限 10 秒）与可选 `S2_API_KEY`（`/ops` 可设置 / 清除）
- [x] 跨标识去重（schema v9：`items.doi` / `items.arxiv_id`）：按规范 URL → DOI → arXiv id 查重，更完整的正文补全"已存在"条目；同名手动条目只提示
- [x] 已存在条目重新抓取：不完整的条目再次导入同一链接时自动重抓，仅在更完整时替换（否则提示"重新抓取未获得更完整正文"）；manual 条目详情页"重新抓取"按钮；`sb add <url> --refetch` 强制重抓
- [x] "正文不完整"标记：详情页 / 稍后读徽标，详情页粘贴正文或上传 PDF 补全；`sb items incomplete`

**模块**：`sources/html_index.py`、`sources/crossref.py`、`sources/semantic_scholar.py`、`extract/html.py`、`net.py`、`ops.py`、`db.py`、`web/`、`cli.py`

**验收**（临时目录：data、config、.env、LaunchAgents 都不碰真实路径；fake LLM；端口 8765；需要网络）
```bash
uv run pytest -q tests/test_html_index.py tests/test_paper_import.py
T=$(mktemp -d); mkdir -p "$T/config"; cp config/*.example.* "$T/config/"
export SB_CONFIG_DIR="$T/config" SB_ENV_FILE="$T/.env" SB_DATA_DIR="$T/data" SB_LLM_BACKEND=fake SB_LAUNCH_AGENTS_DIR="$T/agents"
uv run sb fetch --source sglang-blog --limit 3
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT substr(title, 1, 50), published_at FROM items"
uv run sb add https://www.usenix.org/conference/osdi20/presentation/tang                 # citation_pdf_url → 全文 PDF
uv run sb add https://arxiv.org/abs/2309.06180
uv run sb add https://dl.acm.org/doi/10.1145/3600006.3613165 | tail -2                   # 同一篇：已存在
uv run sb add https://dl.acm.org/doi/10.1145/1323293.1294281                             # 只有摘要
uv run sb items incomplete
uv run sb add https://dl.acm.org/doi/10.1145/1323293.1294281 | tail -2                   # 不完整 → 自动重抓
uv run sb add https://www.usenix.org/conference/osdi20/presentation/tang --refetch | tail -2  # 强制重抓
sqlite3 "$SB_DATA_DIR/brain.db" "SELECT id, extract_method, length(content), doi, arxiv_id FROM items WHERE source_id = 'manual'"
sqlite3 "$SB_DATA_DIR/brain.db" "PRAGMA user_version"                                   # 9
uv run sb serve --port 8765 &
sleep 3
curl -s -X POST 127.0.0.1:8765/sources/sglang-blog/peek | grep -o '解析到 [0-9]* 条'
curl -s 127.0.0.1:8765/sources | grep -o 'href="https://www.sglang.io/blog" target="_blank"' | head -1
ID=$(sqlite3 "$SB_DATA_DIR/brain.db" "SELECT id FROM items WHERE extract_method = 'abstract_only' LIMIT 1")
curl -s 127.0.0.1:8765/item/$ID | grep -o 'data-incomplete\|action="/item/[0-9]*/complete"' | sort -u
curl -s -X POST 127.0.0.1:8765/ops/settings/key -d name=S2_API_KEY -d value=demo-not-real | grep -o '已设置\|demo-not'
curl -s 127.0.0.1:8765/ops | grep -o 'S2_API_KEY：<b>[^<]*</b>'
kill %1
```

## Backlog（不在本轮）

- [ ] X / Twitter 信源
- [ ] IM 推送（Telegram / 邮件）
- [ ] embedding 语义去重 + 同一事件多信源聚合（sqlite-vec）
- [ ] Anthropic / `claude -p` 后端
- [ ] wiki 图谱可视化增强（M7 已有基础图谱 `/wiki/graph`；更多布局、聚类等仍待）
- [ ] `needs_scraper` 信源的页面抓取支持（LMSYS、Hazy Research、Anthropic engineering / news、Meta AI、DeepSeek）
  - [x] sitemap 部分（`type: sitemap`，ADR 0012）：LMSYS、Anthropic news、Anthropic engineering（改为 `anthropic-research`，经 `/research/` 接入，混入研究文章由 L1 过滤）已接入
  - [ ] 其余仍待：Hazy Research、Meta AI（均无 sitemap）、DeepSeek
